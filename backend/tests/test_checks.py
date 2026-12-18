"""Type-specific fields and deterministic checks."""

from datetime import date

from app.checks import check_invoice, parse_date
from app.schemas import InvoiceFields, LineItem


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
