"""Deterministic checks on type-specific fields.

The LLM (or the offline extractor) only pulls values out of the document;
every pass/warn/fail decision here is plain Python, so it is testable and
repeatable. The values themselves still come from the document: a file that
tries to instruct the AI gets an extra warning (`integrity_check`).
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta

from typing import TYPE_CHECKING

from pydantic import BaseModel

from .schemas import Check, ContractFields, InvoiceFields, MeetingFields

if TYPE_CHECKING:
    from .llm import AIRouter

TOLERANCE = 0.01
_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y")


def parse_date(text: str) -> date | None:
    """Parse the common written date forms; anything else is None."""
    cleaned = " ".join((text or "").replace(",", ", ").split()).replace(" ,", ",")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def fmt_date(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def money(value: float, currency: str) -> str:
    code = (currency or "").strip().upper()
    symbol = {"": "$", "USD": "$", "$": "$", "EUR": "€", "€": "€", "GBP": "£", "£": "£"}.get(code, f"{code} ")
    return f"{symbol}{value:,.2f}"


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE


def check_invoice(f: InvoiceFields, today: date) -> list[Check]:
    m = lambda v: money(v, f.currency)  # noqa: E731
    checks: list[Check] = []

    # line_math: quantity x unit price = line total, for lines that state all three
    full = [li for li in f.line_items if None not in (li.quantity, li.unit_price, li.line_total)]
    bad = [li for li in full if not _close(li.quantity * li.unit_price, li.line_total)]
    if bad:
        li = bad[0]
        checks.append(Check(id="line_math", label="Line item maths", status="fail",
                            detail=f"{li.description or 'A line'}: {li.quantity:g} × {m(li.unit_price)} "
                                   f"is {m(li.quantity * li.unit_price)}, but the line says {m(li.line_total)}."))
    elif full:
        checks.append(Check(id="line_math", label="Line item maths", status="pass",
                            detail=f"All {len(full)} line totals match quantity × unit price."))
    elif f.line_items:
        checks.append(Check(id="line_math", label="Line item maths", status="pass", detail="No quantities to check."))
    else:
        checks.append(Check(id="line_math", label="Line item maths", status="warn", detail="No line items found."))

    # lines_sum: line totals add up to the subtotal (or the total when there is no subtotal and no tax)
    totals = [li.line_total for li in f.line_items if li.line_total is not None]
    target, name = f.subtotal, "subtotal"
    if target is None and not f.tax_amount and not f.other_charges:
        target, name = f.total, "total"
    if not totals or target is None:
        checks.append(Check(id="lines_sum", label="Line items add up", status="warn",
                            detail="Line totals or subtotal missing, so the sum was not checked."))
    elif _close(sum(totals), target):
        checks.append(Check(id="lines_sum", label="Line items add up", status="pass",
                            detail=f"Line items sum to {m(sum(totals))}, matching the {name}."))
    else:
        checks.append(Check(id="lines_sum", label="Line items add up", status="fail",
                            detail=f"Line items sum to {m(sum(totals))}, but the {name} says {m(target)}."))

    # tax_math: subtotal x rate = tax amount; a rate above 1 is a percent
    if None in (f.subtotal, f.tax_rate, f.tax_amount):
        checks.append(Check(id="tax_math", label="Tax", status="warn",
                            detail="Subtotal, tax rate or tax amount missing, so tax was not checked."))
    else:
        rate = f.tax_rate / 100 if f.tax_rate > 1 else f.tax_rate
        expected = f.subtotal * rate
        if _close(expected, f.tax_amount):
            checks.append(Check(id="tax_math", label="Tax", status="pass",
                                detail=f"{rate * 100:g}% of {m(f.subtotal)} is {m(f.tax_amount)}."))
        else:
            checks.append(Check(id="tax_math", label="Tax", status="fail",
                                detail=f"{rate * 100:g}% of {m(f.subtotal)} is {m(expected)}, "
                                       f"but the tax says {m(f.tax_amount)}."))

    # total_math: subtotal + other charges (shipping, fees; discounts negative) + tax = total
    parts = "Subtotal plus other charges and tax" if f.other_charges else "Subtotal plus tax"
    if f.subtotal is None or f.total is None:
        checks.append(Check(id="total_math", label="Total", status="warn",
                            detail="Subtotal or total missing, so the total was not checked."))
    else:
        expected = f.subtotal + (f.other_charges or 0) + (f.tax_amount or 0)
        if _close(expected, f.total):
            checks.append(Check(id="total_math", label="Total", status="pass",
                                detail=f"{parts} is {m(f.total)}, matching the total."))
        else:
            checks.append(Check(id="total_math", label="Total", status="fail",
                                detail=f"{parts} is {m(expected)}, but the total says {m(f.total)}."))

    # due_date: present, readable, not in the past
    due = parse_date(f.due_date)
    if due is None:
        checks.append(Check(id="due_date", label="Due date", status="warn",
                            detail="No readable due date found." if not f.due_date
                            else f"Could not read the due date \"{f.due_date}\"."))
    elif due < today:
        checks.append(Check(id="due_date", label="Due date", status="warn",
                            detail=f"Due date {fmt_date(due)} has passed."))
    else:
        checks.append(Check(id="due_date", label="Due date", status="pass",
                            detail=f"Due {fmt_date(due)} ({(due - today).days} days after {fmt_date(today)})."))
    return checks


def add_months(d: date, months: int) -> date:
    """d plus whole months, day clamped to the target month's length."""
    index = d.month - 1 + months
    year, month = d.year + index // 12, index % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def contract_end(f: ContractFields) -> date | None:
    end = parse_date(f.end_date)
    if end is None and f.term_months:
        start = parse_date(f.start_date)
        if start is not None:
            try:
                end = add_months(start, f.term_months)
            except (ValueError, OverflowError):  # a term that runs past year 9999 is not a real date
                return None
    return end


def _notice_deadline(end: date, days: int) -> date | None:
    try:
        return end - timedelta(days=days)
    except (ValueError, OverflowError):
        return None


def check_contract(f: ContractFields, today: date) -> list[Check]:
    checks: list[Check] = []
    start, end = parse_date(f.start_date), contract_end(f)

    if end is None:
        checks.append(Check(id="term", label="Term", status="warn",
                            detail="Could not work out when the contract ends."))
    elif end < today:
        checks.append(Check(id="term", label="Term", status="warn", detail=f"The term ended on {fmt_date(end)}."))
    else:
        span = f"{fmt_date(start)} to {fmt_date(end)}" if start else f"until {fmt_date(end)}"
        checks.append(Check(id="term", label="Term", status="pass", detail=f"Runs {span}."))

    if f.auto_renews is False:
        checks.append(Check(id="renewal", label="Renewal", status="pass", detail="Does not renew automatically."))
    elif f.auto_renews is None:
        checks.append(Check(id="renewal", label="Renewal", status="warn", detail="No renewal terms found."))
    elif end is None:
        checks.append(Check(id="renewal", label="Renewal", status="warn",
                            detail="Renews automatically, but the end date is unclear."))
    else:
        detail = f"Auto-renews on {fmt_date(end)}"
        deadline = _notice_deadline(end, f.notice_period_days) if f.notice_period_days else None
        if deadline:
            detail += f"; give notice by {fmt_date(deadline)}"
        checks.append(Check(id="renewal", label="Renewal", status="warn", detail=detail + "."))

    if f.termination_fee:
        checks.append(Check(id="termination_fee", label="Termination fee", status="warn",
                            detail=f"Ending early costs {f.termination_fee}."))
    else:
        checks.append(Check(id="termination_fee", label="Termination fee", status="pass",
                            detail="No termination fee found."))

    if f.governing_law:
        checks.append(Check(id="governing_law", label="Governing law", status="pass", detail=f.governing_law))
    else:
        checks.append(Check(id="governing_law", label="Governing law", status="warn",
                            detail="No governing law clause found."))

    if len(f.signatories) >= 2:
        checks.append(Check(id="signatories", label="Signatories", status="pass", detail=", ".join(f.signatories)))
    else:
        checks.append(Check(id="signatories", label="Signatories", status="warn",
                            detail="Fewer than two signatories found." if f.signatories else "No signatories found."))
    return checks


def check_meeting(f: MeetingFields) -> list[Check]:
    items = f.action_items
    if not items:
        return [Check(id="owners", label="Owners", status="warn", detail="No action items found."),
                Check(id="due_dates", label="Due dates", status="warn", detail="No action items found.")]
    n = len(items)
    no_owner = sum(1 for a in items if not a.owner.strip())
    no_due = sum(1 for a in items if not a.due_date.strip())
    noun = "action item has" if n == 1 else "action items have"
    return [
        Check(id="owners", label="Owners", status="warn" if no_owner else "pass",
              detail=f"{no_owner} of {n} {noun} no owner." if no_owner else f"All {n} action items have an owner."),
        Check(id="due_dates", label="Due dates", status="warn" if no_due else "pass",
              detail=f"{no_due} of {n} {noun} no due date." if no_due else f"All {n} action items have a due date."),
    ]


_PROMPT = (
    "Extract these fields from the {kind} below and fill every field of the schema. Give numbers as plain "
    "numbers with no currency symbols or thousands separators (e.g. 12500.00), a tax rate as a fraction (8% is "
    "0.08), and dates exactly as written. Use an empty string for missing text and null for missing numbers; "
    "never work a value out yourself. Put shipping, delivery or fees charged after the subtotal in other_charges "
    "(a discount after the subtotal is negative).\n\n<document>\n{text}\n</document>"
)


def run_type_checks(document_type: str, text: str, router: AIRouter, owner: str, job_id: str,
                    today: date) -> tuple[dict, list[Check]]:
    """Extract the type's fields (AI with offline fallback), then check them in Python.
    Types without checks return ({}, []) and make no AI call."""
    from . import local_ai
    from .llm import fence

    spec: dict[str, tuple[type[BaseModel], object, object, str]] = {
        "invoice": (InvoiceFields, local_ai.invoice_fields, lambda f: check_invoice(f, today), "invoice"),
        "contract": (ContractFields, local_ai.contract_fields, lambda f: check_contract(f, today), "contract"),
        "meeting_notes": (MeetingFields, local_ai.meeting_fields, check_meeting, "meeting notes"),
    }
    if document_type not in spec:
        return {}, []
    schema, extractor, check, kind = spec[document_type]
    fields, _usage = router.run(
        task="extract",
        owner=owner,
        job_id=job_id,
        schema=schema,
        prompt=_PROMPT.format(kind=kind, text=fence(text)),
        local_fn=lambda: extractor(text),
    )
    return fields.model_dump(), check(fields)


def integrity_check(flagged: bool) -> Check | None:
    """A warning when the document contains text aimed at an AI model: the extracted values may be manipulated."""
    if not flagged:
        return None
    return Check(id="integrity", label="Document integrity", status="warn",
                 detail="The document contains instructions aimed at the AI, so the values checked here may be "
                        "manipulated. Compare them with the original.")


def summarize_checks(document_type: str, checks: list[Check]) -> str:
    if not checks:
        return "no checks for this document type"
    counts = {s: sum(1 for c in checks if c.status == s) for s in ("pass", "warn", "fail")}
    parts = []
    if counts["pass"]:
        parts.append(f"{counts['pass']} passed")
    if counts["warn"]:
        parts.append(f"{counts['warn']} warning" + ("s" if counts["warn"] != 1 else ""))
    if counts["fail"]:
        parts.append(f"{counts['fail']} failed")
    return f"{document_type}: " + ", ".join(parts)
