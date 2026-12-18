"""Type-specific fields and deterministic checks."""

from datetime import date

from app.checks import check_contract, check_invoice, check_meeting, parse_date
from app.schemas import ContractFields, InvoiceFields, LineItem, MeetingAction, MeetingFields


def _status(checks, check_id):
    return next(c for c in checks if c.id == check_id)


def test_parse_date():
    assert parse_date("31 December 2026") == date(2026, 12, 31)
    assert parse_date("2026-12-31") == date(2026, 12, 31)
    assert parse_date("December 31, 2026") == date(2026, 12, 31)
    assert parse_date("01 Dec 2026") == date(2026, 12, 1)
    assert parse_date("end of Q1") is None


def _northwind(**overrides):
    data = dict(
        line_items=[LineItem(line_total=4800), LineItem(line_total=1200), LineItem(line_total=950)],
        subtotal=6950, tax_rate=0.08, tax_amount=556, total=7506, due_date="31 December 2026",
    )
    data.update(overrides)
    return InvoiceFields(**data)


def test_northwind_invoice_passes():
    checks = check_invoice(_northwind(), date(2026, 12, 18))
    assert [c.id for c in checks] == ["line_math", "lines_sum", "tax_math", "total_math", "due_date"]
    assert all(c.status == "pass" for c in checks), checks


def test_lines_sum_mismatch_fails():
    f = InvoiceFields(
        line_items=[LineItem(line_total=6000), LineItem(line_total=4200), LineItem(line_total=2200)],
        subtotal=12500,
    )
    c = _status(check_invoice(f, date(2026, 12, 18)), "lines_sum")
    assert c.status == "fail"
    assert c.detail == "Line items sum to $12,400.00, but the subtotal says $12,500.00."


def test_line_math_fails():
    f = InvoiceFields(line_items=[LineItem(quantity=2, unit_price=100, line_total=250)])
    assert _status(check_invoice(f, date(2026, 12, 18)), "line_math").status == "fail"


def test_tax_rate_as_percent():
    assert _status(check_invoice(_northwind(tax_rate=8), date(2026, 12, 18)), "tax_math").status == "pass"


def test_invoice_missing_values_warn():
    checks = check_invoice(InvoiceFields(), date(2026, 12, 18))
    assert all(c.status == "warn" for c in checks), checks


def test_due_date_past_warns():
    c = _status(check_invoice(_northwind(), date(2027, 1, 5)), "due_date")
    assert c.status == "warn"
    assert "has passed" in c.detail


TODAY = date(2026, 12, 18)


def test_contract_renewal_deadline():
    f = ContractFields(start_date="5 November 2026", term_months=12, auto_renews=True, notice_period_days=60)
    c = _status(check_contract(f, TODAY), "renewal")
    assert c.status == "warn"
    assert c.detail == "Auto-renews on 5 Nov 2027; give notice by 6 Sep 2027."


def test_contract_no_law_warns():
    checks = check_contract(ContractFields(), TODAY)
    assert [c.id for c in checks] == ["term", "renewal", "termination_fee", "governing_law", "signatories"]
    for cid in ("term", "governing_law", "signatories"):
        assert _status(checks, cid).status == "warn"


def test_contract_termination_fee_warns():
    assert _status(check_contract(ContractFields(termination_fee="$5,000"), TODAY), "termination_fee").status == "warn"
    assert _status(check_contract(ContractFields(), TODAY), "termination_fee").status == "pass"


def test_meeting_missing_owners():
    actions = [MeetingAction(task=f"t{i}", owner="Sam" if i < 2 else "") for i in range(5)]
    c = _status(check_meeting(MeetingFields(action_items=actions)), "owners")
    assert c.status == "warn"
    assert c.detail == "3 of 5 action items have no owner."


def test_meeting_all_complete_passes():
    actions = [MeetingAction(task="a", owner="Sam", due_date="1 Jan 2027"),
               MeetingAction(task="b", owner="Ali", due_date="2 Jan 2027")]
    checks = check_meeting(MeetingFields(action_items=actions))
    assert [c.status for c in checks] == ["pass", "pass"]


def test_meeting_no_actions_warns():
    checks = check_meeting(MeetingFields())
    assert [c.id for c in checks] == ["owners", "due_dates"]
    assert all(c.status == "warn" for c in checks)


# --- offline extractors on the bundled samples ---

from pathlib import Path  # noqa: E402

from app import local_ai  # noqa: E402
from app.ingestion import extract_text  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


def _sample_text(name: str) -> str:
    return extract_text(name.rsplit(".", 1)[1], (SAMPLES / name).read_bytes()).full_text


def test_local_invoice_fields_northwind():
    f = local_ai.invoice_fields(_sample_text("northwind-invoice.pdf"))
    assert [li.line_total for li in f.line_items] == [4800, 1200, 950]
    assert (f.subtotal, f.tax_rate, f.tax_amount, f.total) == (6950, 0.08, 556, 7506)
    assert f.due_date == "31 December 2026"
    assert f.invoice_number == "INV-2026-0412"


def test_local_contract_fields_msa():
    f = local_ai.contract_fields(_sample_text("master-services-agreement.docx"))
    assert "5 November 2026" in f.start_date
    assert f.term_months == 12
    assert f.auto_renews is True
    assert f.notice_period_days == 60
    assert "England and Wales" in f.governing_law


def test_local_meeting_fields_notes():
    f = local_ai.meeting_fields(_sample_text("q4-marketing-review-notes.txt"))
    assert len(f.action_items) == 3
    assert [a.owner for a in f.action_items] == ["Daniel", "Priya", "Sara"]
    assert f.action_items[0].due_date == "20 December 2026"


def test_summarize_checks():
    from app.checks import summarize_checks
    from app.schemas import Check

    checks = [Check(id=i, label=i, status=st, detail="") for i, st in (("a", "pass"), ("b", "pass"), ("c", "fail"))]
    assert summarize_checks("invoice", checks) == "invoice: 2 passed, 1 failed"
    assert summarize_checks("report", []) == "no checks for this document type"


def test_job_from_before_run_checks_gets_the_step():
    from app.pipeline import STEPS, JobTracker

    old = [{"name": n, "status": "completed", "started_at": None, "finished_at": None, "detail": ""}
           for n in STEPS if n != "run_checks"]
    tracker = JobTracker({"id": "j", "steps": old, "state": {}})
    assert [s["name"] for s in tracker.steps] == STEPS
    assert not tracker.done("run_checks")


# --- checks in the rendered reports ---

from datetime import datetime, timezone  # noqa: E402

from app.report import render_docx, render_markdown, render_pdf  # noqa: E402
from app.schemas import Check, ExtractedInfo, Insights  # noqa: E402

_FAIL = Check(id="lines_sum", label="Line items add up", status="fail",
              detail="Line items sum to $12,400.00, but the subtotal says $12,500.00.")
_ARGS = ("acme.pdf", ExtractedInfo(document_type="invoice"), "summary", Insights(), datetime(2026, 12, 18, tzinfo=timezone.utc))


def test_markdown_has_checks():
    md = render_markdown(*_ARGS, checks=[_FAIL])
    section = md.split("## Checks", 1)[1].split("## Executive summary", 1)[0]
    assert "❌ Fail" in section and _FAIL.detail in section


def test_markdown_no_checks_section():
    assert "## Checks" not in render_markdown(*_ARGS)


def test_pdf_without_checks():
    assert render_pdf(*_ARGS).startswith(b"%PDF")


def test_pdf_with_checks():
    assert render_pdf(*_ARGS, checks=[_FAIL]).startswith(b"%PDF")


def test_docx_with_checks():
    from io import BytesIO

    from docx import Document

    text = "\n".join(c.text for t in Document(BytesIO(render_docx(*_ARGS, checks=[_FAIL]))).tables
                     for row in t.rows for c in row.cells)
    assert "Fail" in text and _FAIL.detail in text
