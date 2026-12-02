"""Contract clause extraction + end-to-end pipeline checks on the synthetic dataset."""
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select

from backend.app.models import (Claim, ClaimEvidence, ContractClause, CreditNote, RecoveryCalculation, RefundMatch,
                                RefundNotification, SourceDocument)
from backend.app.services.contract_analysis.analyzer import analyze_contract, classify_section
from backend.app.services.document_extraction.pdf_reader import read_pdf
from backend.app.services.evaluation.evaluator import evaluate
from backend.app.utils.normalize import canon_ref, extract_pct, normalize_name, resolve_supplier
from backend.app.utils.normalize import squash


def clauses(dataset, cid, sid="SUP-1001"):
    return analyze_contract(dataset / "contracts" / f"{cid}.pdf", cid, sid, "X")


# ----------------------------------------------------------------- clause extraction
def test_explicit_80pct_clause_extracted_with_verbatim_quote_and_page(dataset):
    (c,) = [c for c in clauses(dataset, "CT-SZB-2024") if c.category == "EXPLICIT_REFUND_SHARING"]
    assert c.refund_pct == D("80") and c.section_ref == "9.3" and c.page_number == 3
    corpus = squash(" ".join(read_pdf(dataset / "contracts" / "CT-SZB-2024.pdf").pages))
    assert c.quote in corpus  # exact original wording, not paraphrased


def test_no_refund_sharing_clause_found_is_not_an_entitlement(dataset):
    cs = clauses(dataset, "CT-PRP-2024", "SUP-1003")
    cat = {c.category for c in cs}
    assert "NO_REFUND_SHARING_FOUND" in cat and "DDP_TERMS" in cat
    nf = next(c for c in cs if c.category == "NO_REFUND_SHARING_FOUND")
    assert nf.refund_pct is None and nf.quote == "" and "NOT an entitlement" in nf.interpretation


def test_price_adjustment_and_ambiguous_clauses_have_no_percentage_and_need_review(dataset):
    pa = next(c for c in clauses(dataset, "CT-RHM-2023", "SUP-1002") if c.category == "PRICE_ADJUSTMENT")
    am = next(c for c in clauses(dataset, "CT-LTI-2024", "SUP-1005") if c.category == "AMBIGUOUS")
    for c in (pa, am):
        assert c.refund_pct is None and c.review_recommendation == "HUMAN_REVIEW_REQUIRED"


def test_amendment_conditional_clause(dataset):
    c = next(c for c in clauses(dataset, "CT-NSW-2023-A1", "SUP-1004") if c.category == "CONDITIONAL_REFUND_SHARING")
    assert c.refund_pct == D("50") and str(c.effective_from) == "2025-04-01"
    assert any("paid the related invoice" in x for x in c.conditions) and any("spare parts" in x for x in c.exclusions)


def test_percentage_is_never_invented():
    assert extract_pct("Supplier will consider in good faith an appropriate share for Buyer.") is None
    cls = classify_section("Where Supplier obtains any benefit from a refund of import duties, Supplier will "
                           "consider an appropriate share.")
    assert cls[0] == "AMBIGUOUS" and cls[2] is None


# ----------------------------------------------------------------- normalisation
def test_reference_and_name_normalisation():
    assert canon_ref("Inv. SZB/2025/0004") == canon_ref("INV-SZB-2025-0004")
    assert normalize_name("Shenzhen Brightway Electronics Co., Ltd") == "shenzhen brightway electronics"
    sup = [dict(supplier_id="SUP-1005", name="Lakshmi Textile Imports Pvt Ltd", aliases=["Lakshmi Textiles Imports"])]
    assert resolve_supplier("LAKSHMI TEXTILE IMPORTS PVT LTD", sup)[0] == "SUP-1005"
    assert resolve_supplier("Totally Different Corp", sup)[0] is None


# ----------------------------------------------------------------- pipeline integration
def test_dataset_shape(db):
    from backend.app.models import Invoice, InvoiceItem, PurchaseOrder, Supplier
    n = lambda m: db.scalar(select(func.count()).select_from(m))  # noqa: E731
    assert (n(Supplier), n(PurchaseOrder), n(Invoice)) == (5, 50, 50)
    assert 90 <= n(InvoiceItem) <= 120


def test_duplicate_credit_note_row_loaded_once(db):
    assert db.scalar(select(func.count()).select_from(CreditNote).where(CreditNote.credit_note_no == "CN-NSW-0021")) == 1


def test_all_invoice_pdfs_extract_and_reconcile_with_sap(db):
    docs = db.scalars(select(SourceDocument).where(SourceDocument.doc_type == "INVOICE_PDF")).all()
    assert len(docs) == 50 and all(d.extraction_status == "OK" for d in docs)


def test_ambiguous_notices_flagged_for_review(db):
    flagged = {n.notice_id for n in db.scalars(select(RefundNotification)) if n.missing_fields or n.ambiguity_notes}
    assert flagged == {"RN-RHM-002", "RN-LTI-001"}


def test_final_demo_scenario_end_to_end(db, truth):
    d = truth["demo"]
    claim = db.scalar(select(Claim).where(Claim.invoice_no == d["invoice_no"]))
    calc = db.get(RecoveryCalculation, claim.calc_id)
    m = db.get(RefundMatch, claim.match_id)
    assert m.status == "EXACT" and m.po_number == d["po_number"]
    assert (calc.original_tariff_amount, calc.supplier_refund_amount, calc.eligible_pct, calc.entitlement_amount,
            calc.previous_credit, calc.potential_recovery) == (D("2500"), D("2000"), D("80"), D("1600"), D("200"), D("1400"))
    assert calc.credit_note_nos == ["CN-SZB-0007"]
    assert claim.status == "Pending Review" and claim.estimated_amount == D("1400")
    assert claim.approved_amount is None


def test_no_amount_for_unknown_entitlement_or_unresolved_matches(db):
    bad = {"ENTITLEMENT_UNKNOWN", "NO_ENTITLEMENT_FOUND", "MATCH_UNRESOLVED", "CONDITION_NOT_MET", "NOT_ELIGIBLE_EXCLUDED"}
    for c in db.scalars(select(RecoveryCalculation).where(RecoveryCalculation.status.in_(bad))):
        assert c.potential_recovery is None and c.entitlement_amount is None
        cl = db.scalar(select(Claim).where(Claim.calc_id == c.calc_id))
        assert cl.status == "Draft" and cl.estimated_amount is None and cl.blocking_reasons


def test_non_tariff_credit_notes_not_counted(db):
    claim = db.scalar(select(Claim).where(Claim.invoice_no == "INV-SZB-2025-0002"))
    assert claim is None  # no refund notice for that invoice, and its QUALITY credit is irrelevant
    calc = db.scalar(select(RecoveryCalculation).where(RecoveryCalculation.credit_note_nos.is_not(None)))
    assert calc is not None
    for c in db.scalars(select(RecoveryCalculation)):
        assert all(n in ("CN-SZB-0007", "CN-NSW-0021") for n in c.credit_note_nos)


def test_every_confirmed_fact_has_a_source(db):
    assert db.scalar(select(func.count()).select_from(ClaimEvidence).where(
        ClaimEvidence.fact_class == "CONFIRMED_FACT", ClaimEvidence.source_doc.is_(None))) == 0


def test_unconfirmed_items_are_not_presented_as_facts(db):
    claim = db.scalar(select(Claim).where(Claim.invoice_no == "NSW-INV-25-0005"))  # price-anomaly only, no explicit tariff
    ev = db.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim.claim_id)).all()
    assert any(e.fact_class == "ASSUMPTION" and "NOT confirmed" in e.value for e in ev)
    assert any(e.fact_class == "AI_DETECTED" and "PRICE_ANOMALY" in e.label for e in ev)
    assert not any(e.fact_class == "CONFIRMED_FACT" and e.label.startswith("Original tariff") for e in ev)


def test_measured_metrics_meet_targets_on_synthetic_data(db, truth):
    res = evaluate(db, truth)
    failed = {k: v for k, v in res.items() if "met" in v and not v["met"]}
    assert not failed, failed
    assert res["explicit_false_positives"]["value"] == 0 and res["hidden_false_positives"]["value"] == 0
