"""Parse supplier invoice PDFs into structured, validated data with line-level source references."""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from backend.app.schemas.extraction import InvoiceExtraction, InvoiceLineX
from backend.app.services.document_extraction.pdf_reader import read_pdf
from backend.app.utils.normalize import parse_amount, parse_date

_HDR = {
    "supplier_name": r"^Supplier:\s*(.+)$", "supplier_id": r"^Supplier ID:\s*(\S+)",
    "invoice_no": r"^Invoice No:\s*(\S+)", "invoice_date": r"^Invoice Date:\s*(\S+)",
    "po_number": r"^PO Number:\s*(\d+)", "incoterm": r"^Incoterm:\s*(\w+)", "currency": r"^Currency:\s*([A-Z]{3})",
}
_LINE = re.compile(r"^(\d+) \| (\S+) \| (.+) \| ([\d.]+) \| ([\d,]+\.\d{2}) \| ([\d,]+\.\d{2})$")


def parse_invoice_pdf(path: str | Path) -> InvoiceExtraction:
    pdf = read_pdf(path)
    ext = InvoiceExtraction(path=str(path), method=pdf.method, page_count=len(pdf.pages), issues=list(pdf.warnings))
    name = Path(path).name
    for pno, text in enumerate(pdf.pages, start=1):
        for lno, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            for key, rx in _HDR.items():
                m = re.match(rx, line)
                if m:
                    val = m.group(1).strip()
                    setattr(ext, key, parse_date(val) if key == "invoice_date" else val)
            m = _LINE.match(line)
            if m:
                ext.lines.append(InvoiceLineX(
                    line_no=int(m.group(1)), material_id=None if m.group(2) == "-" else m.group(2),
                    description=m.group(3), quantity=Decimal(m.group(4)), unit_price=parse_amount(m.group(5)),
                    amount=parse_amount(m.group(6)), source=f"{name}:p{pno}:l{lno}"))
            m = re.match(r"^TOTAL:\s*([A-Z]{3})\s*([\d,]+\.\d{2})", line)
            if m:
                ext.total = parse_amount(m.group(2))
    # validation: uncertain/missing fields are flagged, never invented
    for key in ("invoice_no", "invoice_date", "po_number", "supplier_name"):
        if getattr(ext, key) is None:
            ext.issues.append(f"missing field: {key}")
    if not ext.lines:
        ext.issues.append("no line items parsed")
    for l in ext.lines:
        if abs(l.quantity * l.unit_price - l.amount) > Decimal("0.5"):
            ext.issues.append(f"line {l.line_no}: qty x price != amount")
    if ext.total is not None and ext.lines and abs(sum(l.amount for l in ext.lines) - ext.total) > Decimal("0.5"):
        ext.issues.append("sum of lines != invoice total")
    return ext
