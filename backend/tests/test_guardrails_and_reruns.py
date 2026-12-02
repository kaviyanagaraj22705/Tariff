"""Claude-mode guardrails (LLM stubbed), OCR-less scanned PDFs, FK enforcement and single-stage reruns."""
import shutil
from decimal import Decimal as D

import pymupdf
import pytest
from sqlalchemy import func, select, text

from backend.app.models import Claim, ClaimEvidence, RecoveryCalculation, RefundMatch
from backend.app.services import pipeline
from backend.app.services.contract_analysis import analyzer
from backend.app.services.document_extraction import notice_parser as np_
from backend.app.services.document_extraction.invoice_parser import parse_invoice_pdf

SUPPLIERS = [dict(supplier_id="SUP-1001", name="Shenzhen Brightway Electronics Co., Ltd", aliases=[])]


class FakeLLM:
    available = True
    mode = "claude"

    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, *a, **k):
        return self.payload


# ----------------------------------------------------------------- notice grounding
def test_llm_substring_po_and_swapped_fields_are_rejected(dataset, monkeypatch):
    bad = {"items": [{"invoice_no": None, "po_number": "4500001",       # substring of 4500001004
                      "material_id": "MAT-1101", "quantity": "2000",     # an amount, not a quantity
                      "refund_amount": "100"}]}                         # a quantity, not an amount
    monkeypatch.setattr(np_, "llm", FakeLLM(bad))
    out = np_.parse_notice(dataset / "refund_notifications" / "RN-SZB-001.eml", SUPPLIERS)
    assert any("discarded" in n and "po_number=4500001" in n and "quantity=2000" in n and "refund_amount=100" in n
               for n in out.ambiguity_notes)


def test_rule_parse_wins_over_llm_when_table_parsed(dataset, monkeypatch):
    lie = {"items": [{"invoice_no": "INV SZB 2025 0004", "po_number": "4500001004", "material_id": "MAT-1101",
                      "quantity": "100", "refund_amount": "1,999"}]}
    monkeypatch.setattr(np_, "llm", FakeLLM(lie))
    out = np_.parse_notice(dataset / "refund_notifications" / "RN-SZB-001.eml", SUPPLIERS)
    assert out.items[0].refund_amount == D("2000.00")
    assert any("rule-based values kept" in n or "discarded" in n for n in out.ambiguity_notes)


def test_grounding_is_token_and_role_aware():
    t = "PO 4500001004 | Material MAT-1101 | Qty 100 | Refund INR 2,000.00"
    assert np_._grounded("po_number", "4500001004", t) and not np_._grounded("po_number", "4500001", t)
    assert np_._grounded("refund_amount", "2000", t) and not np_._grounded("refund_amount", "100", t)
    assert np_._grounded("quantity", "100", t) and not np_._grounded("quantity", "2000", t)
    assert np_._grounded("invoice_no", "INV-SZB-2025-0004", "Invoice INV SZB 2025 0004 |")
    assert not np_._grounded("invoice_no", "INV-SZB-2025-000", "Invoice INV SZB 2025 0004 |")


# ----------------------------------------------------------------- contract grounding
def test_llm_cannot_invent_quote_or_percentage_and_ddp_survives(dataset, monkeypatch):
    sup = dict(contract_id="CT-PRP-2024")
    monkeypatch.setattr(analyzer, "llm", FakeLLM([dict(section="9.9", quote="Supplier shall refund 90% of all duties.",
                                                        category="EXPLICIT_REFUND_SHARING", conditions=[], interpretation="x")]))
    res = analyzer.analyze_contract(dataset / "contracts" / "CT-PRP-2024.pdf", sup["contract_id"], "SUP-1003", "X")
    assert all(r.refund_pct is None for r in res) and "DDP_TERMS" in {r.category for r in res}
    assert "NO_REFUND_SHARING_FOUND" in {r.category for r in res}


def test_llm_pct_comes_from_quote_and_omitted_rule_clauses_are_kept(dataset, monkeypatch):
    quote = ("In the event that Supplier receives a refund, rebate or reimbursement of customs duties or import tariffs "
             "previously paid on Goods supplied to Buyer under this Agreement, Supplier shall pay or credit to Buyer "
             "eighty percent (80%) of such refund within sixty (60) days of receipt.")
    monkeypatch.setattr(analyzer, "llm", FakeLLM([dict(section="9.3", quote=quote, category="EXPLICIT_REFUND_SHARING",
                                                        conditions=[], interpretation="Buyer gets 99%")]))
    res = analyzer.analyze_contract(dataset / "contracts" / "CT-SZB-2024.pdf", "CT-SZB-2024", "SUP-1001", "X")
    cs = [r for r in res if r.category == "EXPLICIT_REFUND_SHARING"]
    # the rule parse already covers this text: the LLM clause is not added as a duplicate, the percentage stays 80
    assert len(cs) == 1 and cs[0].refund_pct == D("80") and cs[0].extraction_method == "rules"


# ----------------------------------------------------------------- scanned PDFs / OCR unavailable
def test_image_only_pdf_is_flagged_for_review_not_silently_empty(tmp_path):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (600, 400), "white")
    ImageDraw.Draw(img).text((20, 20), "TAX INVOICE scanned", fill="black")
    png = tmp_path / "s.png"
    img.save(png)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, filename=str(png))
    pdf = tmp_path / "scan.pdf"
    doc.save(pdf)
    ext = parse_invoice_pdf(pdf)
    assert ext.invoice_no is None and "no line items parsed" in ext.issues
    if not shutil.which("tesseract"):
        assert any("OCR unavailable" in i for i in ext.issues)


# ----------------------------------------------------------------- FK enforcement + stage reruns
def test_foreign_keys_are_enforced(db):
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.execute(text("INSERT INTO claim_evidence (claim_id, fact_class, label, value) "
                            "VALUES ('NO-SUCH-CLAIM', 'CONFIRMED_FACT', 'x', 'y')"))


def test_single_stage_reruns_are_safe_and_idempotent(db):
    before = db.scalar(select(func.count()).select_from(Claim))
    pipeline.run_matching(db)
    pipeline.run_calculations(db)
    pipeline.run_claims(db)
    db.flush()
    assert db.scalar(select(func.count()).select_from(Claim)) == before == 9
    assert db.scalar(select(func.count()).select_from(RefundMatch)) == 9
    assert db.scalar(select(func.count()).select_from(RecoveryCalculation)) == 9
    assert db.scalar(select(func.count()).select_from(ClaimEvidence).where(ClaimEvidence.claim_id.is_(None))) == 0
    demo = db.scalar(select(Claim).where(Claim.invoice_no == "INV-SZB-2025-0004"))
    assert demo.estimated_amount == D("1400")


def test_scanned_invoice_is_read_by_ocr_when_tesseract_is_installed(dataset, tmp_path):
    from backend.app.services.document_extraction import pdf_reader
    if not pdf_reader._tesseract_cmd():
        pytest.skip("Tesseract not installed")
    src = sorted((dataset / "invoices" / "pdf").glob("*.pdf"))[3]
    orig = parse_invoice_pdf(src)
    out = pymupdf.open()
    for pg in pymupdf.open(src):
        np_ = out.new_page(width=pg.rect.width, height=pg.rect.height)
        np_.insert_image(np_.rect, stream=pg.get_pixmap(dpi=200).tobytes("png"))
    scan = tmp_path / "scan.pdf"
    out.save(scan)
    ext = parse_invoice_pdf(scan)
    assert ext.method == "ocr"
    assert (ext.invoice_no, ext.po_number, ext.total, len(ext.lines)) == (orig.invoice_no, orig.po_number, orig.total, len(orig.lines))
