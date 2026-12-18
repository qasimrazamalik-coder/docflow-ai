"""Generate the fictional sample documents in samples/ (PDF invoices, DOCX contract, TXT meeting notes).

All companies, people and figures are invented for the demo.
Usage: python scripts/make_samples.py
"""

from pathlib import Path

from docx import Document
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

OUT = Path(__file__).resolve().parent.parent / "samples"


def invoice_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    lines = [
        "INVOICE",
        "Invoice Number: INV-2026-0412",
        "Issued by: Northwind Analytics LLC, 220 Harbor Road, Austin, TX",
        "Bill to: Bluepeak Retail Ltd, 14 King Street, Manchester",
        "Invoice date: 01 December 2026",
        "Payment due: 31 December 2026",
        "",
        "Description of services:",
        "Marketing analytics dashboard setup - $4,800.00",
        "Monthly data pipeline maintenance (November) - $1,200.00",
        "AI campaign performance report - $950.00",
        "Subtotal: $6,950.00",
        "Tax (8%): $556.00",
        "Total amount due: $7,506.00",
        "",
        "Payment terms: Net 30. A late fee of 1.5% per month applies to overdue balances.",
        "Please reference the invoice number when paying by bank transfer.",
        "Questions about this invoice should be sent to billing@northwind-analytics.example.",
    ]
    y = 800
    for line in lines:
        c.setFont("Helvetica-Bold" if line == "INVOICE" else "Helvetica", 16 if line == "INVOICE" else 11)
        c.drawString(60, y, line)
        y -= 22
    c.showPage()
    c.setFont("Helvetica", 11)
    c.drawString(60, 800, "Page 2 - Notes")
    c.drawString(60, 778, "The dashboard licence renews on 15 January 2027 at $3,600.00 per year.")
    c.drawString(60, 756, "Failure to renew before the renewal date will pause data refreshes.")
    c.save()


def invoice_error_pdf(path: Path) -> None:
    """An invoice whose line items do not add up to the subtotal, for the automatic-checks demo."""
    c = canvas.Canvas(str(path), pagesize=A4)
    lines = [
        "INVOICE",
        "Invoice Number: INV-2026-0977",
        "Issued by: Acme Print Supplies Ltd, 8 Mill Lane, Leeds",
        "Bill to: Bluepeak Retail Ltd, 14 King Street, Manchester",
        "Invoice date: 16 December 2026",
        "Payment due: 15 January 2027",
        "",
        "Description of goods:",
        "Printed in-store campaign posters (2,000 units) - $6,000.00",
        "Shelf-edge promotional labels - $4,200.00",
        "Window vinyl installation - $2,200.00",
        "Subtotal: $12,500.00",
        "Tax (8%): $1,000.00",
        "Total amount due: $13,500.00",
        "",
        "Payment terms: Net 30.",
    ]
    y = 800
    for line in lines:
        c.setFont("Helvetica-Bold" if line == "INVOICE" else "Helvetica", 16 if line == "INVOICE" else 11)
        c.drawString(60, y, line)
        y -= 22
    c.save()


def contract_docx(path: Path) -> None:
    d = Document()
    d.add_heading("Master Services Agreement", 0)
    d.add_paragraph(
        "This Master Services Agreement is made on 5 November 2026 between Bluepeak Retail Ltd (the Client) and "
        "Northwind Analytics LLC (the Provider)."
    )
    d.add_heading("1. Services", 1)
    d.add_paragraph(
        "The Provider shall deliver marketing analytics, data pipeline maintenance and monthly AI performance "
        "reports as described in each Statement of Work."
    )
    d.add_heading("2. Fees and payment", 1)
    d.add_paragraph(
        "The Client will pay a monthly retainer of $1,200.00 plus project fees agreed in each Statement of Work. "
        "Invoices are payable within 30 days. Late payments incur a penalty of 1.5% per month."
    )
    d.add_heading("3. Term and termination", 1)
    d.add_paragraph(
        "The agreement runs for twelve months from 5 November 2026 and renews automatically unless either party "
        "gives 60 days written notice. Either party may terminate for material breach that is not cured within "
        "15 days of notice."
    )
    d.add_heading("4. Liability", 1)
    d.add_paragraph(
        "The Provider's total liability is limited to the fees paid in the previous three months. Neither party is "
        "liable for indirect or consequential losses."
    )
    d.add_heading("5. Data protection", 1)
    d.add_paragraph(
        "The Provider must process customer data only on documented instructions and must notify the Client of any "
        "data breach within 72 hours."
    )
    table = d.add_table(rows=3, cols=2)
    for row, (k, v) in zip(
        table.rows,
        [
            ("Client contact", "Sara Ahmed"),
            ("Provider contact", "Daniel Ortiz"),
            ("Governing law", "England and Wales"),
        ],
    ):
        row.cells[0].text, row.cells[1].text = k, v
    d.save(str(path))


def meeting_txt(path: Path) -> None:
    path.write_text(
        """Q4 Marketing Review - Meeting Notes
Date: 10 December 2026
Attendees: Sara Ahmed (Bluepeak Retail), Daniel Ortiz (Northwind Analytics), Priya Nair (Paid Media)

Agenda: Q4 campaign results, budget for Q1 2027, reporting automation.

Q4 results: Paid social revenue grew 18% quarter on quarter, but email revenue declined 6% because the
newsletter list shrank after the data clean-up. Cost per acquisition rose to $42 from $35, which is above
the $38 target.

Budget: The team agreed to propose a Q1 2027 paid media budget of $45,000, subject to finance approval.

Risks: The delay in the product feed update could hurt Google Shopping performance in January. There is
also a risk that the Black Friday attribution data is incomplete.

Action items:
- Daniel will automate the weekly performance report by 20 December 2026.
- Priya must send the revised Q1 media plan to finance by 18 December 2026.
- Sara should confirm the newsletter re-engagement campaign owner.

Next meeting: 7 January 2027.
""",
        encoding="utf-8",
    )


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    invoice_pdf(OUT / "northwind-invoice.pdf")
    invoice_error_pdf(OUT / "acme-invoice-error.pdf")
    contract_docx(OUT / "master-services-agreement.docx")
    meeting_txt(OUT / "q4-marketing-review-notes.txt")
    print("samples written to", OUT)
