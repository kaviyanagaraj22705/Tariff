"""Synthetic PDF generation (contracts, amendments, invoices) using ReportLab."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

BUYER = "Meridian Industrial Components Pvt Ltd"

# Exact clause wording. The extractor must reproduce these verbatim from the PDF.
CLAUSES = {
    "SUP-1001": ("9.3", "Tariff Refund Sharing",
                 "In the event that Supplier receives a refund, rebate or reimbursement of customs duties or "
                 "import tariffs previously paid on Goods supplied to Buyer under this Agreement, Supplier shall "
                 "pay or credit to Buyer eighty percent (80%) of such refund within sixty (60) days of receipt."),
    "SUP-1002": ("7.2", "Price Adjustment",
                 "If any duties, tariffs or similar import levies applicable to the Goods are changed, the "
                 "Parties shall adjust the prices of the Goods accordingly in good faith."),
    "SUP-1003": None,  # no refund-sharing clause at all
    "SUP-1004": ("11.2", "Duty Refunds",
                 "Supplier shall pass on to Buyer forty percent (40%) of any customs duty refund received in "
                 "respect of Goods invoiced to Buyer."),
    "SUP-1005": ("8.4", "Duty Benefits",
                 "Where Supplier obtains any benefit from a reduction or refund of import duties, Supplier will "
                 "consider in good faith an appropriate share for Buyer."),
}
AMENDMENT_NSW = ("1.1", "Duty Refunds (replacement)",
                 "Clause 11.2 of the Agreement is deleted and replaced with the following: Supplier shall pass on "
                 "to Buyer fifty percent (50%) of any customs duty refund received in respect of Goods shipped on "
                 "or after 1 April 2025, provided that Buyer has paid the related invoice in full. Refunds "
                 "relating to spare parts are excluded.")

DDP_CLAUSE = ("4.1", "Delivery Terms",
              "All Goods are supplied Delivered Duty Paid (DDP) to Buyer's premises (Incoterms 2020). Supplier "
              "bears and includes all import duties and clearance costs in the Goods price.")

CLAUSE_TRUTH = {
    "CT-SZB-2024": dict(category="EXPLICIT_REFUND_SHARING", pct="80", section="9.3", page=3),
    "CT-RHM-2023": dict(category="PRICE_ADJUSTMENT", pct=None, section="7.2", page=2),
    "CT-PRP-2024": dict(category="NO_REFUND_SHARING_FOUND", pct=None, section=None, page=None),
    "CT-NSW-2023": dict(category="EXPLICIT_REFUND_SHARING", pct="40", section="11.2", page=3),
    "CT-NSW-2023-A1": dict(category="CONDITIONAL_REFUND_SHARING", pct="50", section="1.1", page=1),
    "CT-LTI-2024": dict(category="AMBIGUOUS", pct=None, section="8.4", page=2),
}

_ss = getSampleStyleSheet()
H = ParagraphStyle("h", parent=_ss["Title"], fontSize=15, spaceAfter=8)
SEC = ParagraphStyle("sec", parent=_ss["BodyText"], fontSize=10, leading=14, spaceAfter=7)


def _para(num: str, title: str, text: str) -> Paragraph:
    return Paragraph(f"<b>{num} {title}.</b> {text}", SEC)


def _boiler(sup: dict) -> list[list[tuple[str, str, str]]]:
    """Three pages of sections; relevant clause is injected on its page."""
    p1 = [("1.1", "Definitions", "'Goods' means the products listed in the Price Schedule. 'Buyer' means "
           f"{BUYER}. 'Supplier' means {sup['name']}."),
          ("2.1", "Term", "This Agreement commences on the Effective Date and continues for thirty-six (36) months."),
          ("3.1", "Prices", "Prices are stated in INR and are fixed for the Term except as expressly adjusted "
           "under this Agreement."),
          ("4.1", "Delivery Terms", f"Goods are supplied on {sup['incoterm']} terms (Incoterms 2020) to the "
           "Buyer's designated plant."),
          ("5.1", "Payment", f"Buyer shall pay undisputed invoices on {sup['terms']} terms from invoice date.")]
    if sup["id"] == "SUP-1003":
        p1[3] = DDP_CLAUSE
    p2 = [("6.1", "Quality", "Goods shall conform to the agreed specification. Defective Goods may be rejected "
           "within thirty (30) days of receipt."),
          ("6.2", "Warranty", "Supplier warrants the Goods against defects for twelve (12) months.")]
    p3 = [("9.1", "Confidentiality", "Each party shall keep the terms of this Agreement confidential."),
          ("9.2", "Customs Documentation", "Supplier shall provide commercial invoices and certificates of "
           "origin required for customs clearance."),
          ("10.1", "Governing Law", "This Agreement is governed by the laws of India."),
          ("10.2", "Notices", "Notices shall be in writing and delivered to the addresses stated above.")]
    clause = CLAUSES[sup["id"]]
    if clause:
        num, title, text = clause
        target = p3 if float(num.split(".")[0]) >= 9 else p2
        target.append((num, title, text))
        target.sort(key=lambda s: [int(x) for x in s[0].split(".")])
    return [p1, p2, p3]


def make_contract_pdfs(out_dir: Path, suppliers: list[dict]) -> list[dict]:
    index = []
    for sup in suppliers:
        cid = sup["contract"]
        path = out_dir / f"{cid}.pdf"
        doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm,
                                topMargin=22 * mm, bottomMargin=20 * mm, title=cid)
        story = [Paragraph(f"SUPPLY AGREEMENT {cid}", H),
                 Paragraph(f"between <b>{BUYER}</b> (Buyer) and <b>{sup['name']}</b> (Supplier)", SEC),
                 Paragraph("Effective Date: 1 January 2024", SEC), Spacer(1, 6)]
        pages = _boiler(sup)
        for pi, secs in enumerate(pages):
            for s in secs:
                story.append(_para(*s))
            if pi < len(pages) - 1:
                story.append(PageBreak())
        story.append(Spacer(1, 14))
        story.append(Paragraph("Signed for Buyer and Supplier by their authorised representatives.", SEC))
        doc.build(story)
        index.append(dict(contract_id=cid, supplier_id=sup["id"], title=f"Supply Agreement {sup['name']}",
                          effective_date="2024-01-01", file=f"contracts/{cid}.pdf", is_amendment=False,
                          parent_contract_id=None))
        if sup["id"] == "SUP-1004":
            aid = f"{cid}-A1"
            apath = out_dir / f"{aid}.pdf"
            adoc = SimpleDocTemplate(str(apath), pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm,
                                     topMargin=22 * mm, bottomMargin=20 * mm, title=aid)
            adoc.build([Paragraph(f"AMENDMENT NO. 1 TO SUPPLY AGREEMENT {cid}", H),
                        Paragraph(f"Between <b>{BUYER}</b> and <b>{sup['name']}</b>. "
                                  "This Amendment is effective 1 April 2025.", SEC),
                        _para(*AMENDMENT_NSW),
                        _para("1.2", "Other Terms", "All other terms of the Agreement remain unchanged.")])
            index.append(dict(contract_id=aid, supplier_id=sup["id"], title="Amendment No. 1 - Duty Refunds",
                              effective_date="2025-04-01", file=f"contracts/{aid}.pdf", is_amendment=True,
                              parent_contract_id=cid))
    return index


def make_invoice_pdf(path: Path, inv: dict, sup: dict) -> None:
    """One text row per line item, pipe-delimited so text extraction is reliable."""
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    y = h - 25 * mm

    def txt(s: str, size=10, bold=False, x=18 * mm):
        nonlocal y
        c.setFont("Helvetica-Bold" if bold else "Courier", size)
        c.drawString(x, y, s)
        y -= 6 * mm

    txt("TAX INVOICE", 16, True)
    y -= 2 * mm
    txt(f"Supplier: {sup['name']}", 10, True)
    txt(f"Supplier ID: {sup['id']}")
    txt(f"Invoice No: {inv['invoice_no']}")
    txt(f"Invoice Date: {inv['invoice_date']}")
    txt(f"PO Number: {inv['po_number']}")
    txt(f"Bill To: {BUYER}")
    txt(f"Incoterm: {inv['incoterm']}")
    txt(f"Payment Terms: {inv['payment_terms']}")
    txt(f"Currency: {inv['currency']}")
    y -= 4 * mm
    txt("LINE | MATERIAL | DESCRIPTION | QTY | UNIT PRICE | AMOUNT", 9, True)
    for l in inv["lines"]:
        mat = l["material_id"] if l["line_type"] == "MATERIAL" else "-"
        txt(f"{l['line_no']} | {mat} | {l['description']} | {l['quantity']} | "
            f"{Decimal(l['unit_price']):,.2f} | {Decimal(l['line_amount']):,.2f}", 8)
    y -= 4 * mm
    txt(f"TOTAL: {inv['currency']} {Decimal(inv['total_amount']):,.2f}", 11, True)
    c.save()
