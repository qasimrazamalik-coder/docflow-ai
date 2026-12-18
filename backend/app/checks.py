"""Deterministic checks on type-specific fields.

The LLM (or the offline extractor) only pulls values out of the document;
every pass/warn/fail decision here is plain Python, so it is testable and
cannot be talked into a different answer by the document text.
"""

from __future__ import annotations

from datetime import date, datetime

from .schemas import Check, InvoiceFields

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
    if target is None and not f.tax_amount:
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

    # total_math: subtotal + tax = total
    if f.subtotal is None or f.total is None:
        checks.append(Check(id="total_math", label="Total", status="warn",
                            detail="Subtotal or total missing, so the total was not checked."))
    else:
        expected = f.subtotal + (f.tax_amount or 0)
        if _close(expected, f.total):
            checks.append(Check(id="total_math", label="Total", status="pass",
                                detail=f"Subtotal plus tax is {m(f.total)}, matching the total."))
        else:
            checks.append(Check(id="total_math", label="Total", status="fail",
                                detail=f"Subtotal plus tax is {m(expected)}, but the total says {m(f.total)}."))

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
                            detail=f"Due {fmt_date(due)}, {(due - today).days} days from today."))
    return checks
