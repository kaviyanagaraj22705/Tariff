"""Phase 2: approval gate, edit/reject, simulated follow-up, ledger reconciliation, protected reprocessing."""
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.app.database import scratch
from backend.app.database import session as dbs
from backend.app.models import (Claim, CreditNote, HumanReview, RecoveryLedger, ReviewerFeedback)
from backend.app.services import pipeline
from backend.app.services.approval import service as ap
from backend.app.services.evaluation.evaluator import evaluate
from backend.app.services.recovery_tracking import ledger as lg
from backend.app.services.recovery_tracking.ledger import WorkflowError

DEMO = "CLM-SZB-001-1"


@pytest.fixture()
def w(dataset, tmp_path):
    url = scratch.new_database("tariff_test")
    dbs.init_engine(url, force=True)
    with dbs.session_scope() as s:
        pipeline.run_full_pipeline(s, data_dir=dataset)
        yield s


def sent_demo(w):
    ap.approve(w, DEMO, "alice")
    lg.simulate_send(w, DEMO, "alice")
    return w.get(Claim, DEMO)


# ---------------------------------------------------------------- approval gate (backend)
def test_stable_claim_ids_and_ledger_rows_exist(w):
    assert w.get(Claim, DEMO).estimated_amount == D("1400")
    assert w.scalar(select(func.count()).select_from(RecoveryLedger)) == 9


def test_nothing_can_be_sent_or_unlocked_without_approval(w):
    claim = w.get(Claim, DEMO)
    with pytest.raises(WorkflowError):
        lg.simulate_send(w, DEMO, "mallory")          # no draft exists
    with pytest.raises(WorkflowError):
        lg.set_status(w, claim, "Approved", "mallory")  # forged transition: no APPROVE review row
    claim.supplier_email_draft = "forged draft"
    with pytest.raises(WorkflowError):
        lg.simulate_send(w, DEMO, "mallory")          # illegal transition from Pending Review
    assert w.get(Claim, DEMO).status == "Pending Review"
    assert evaluate(w)["unapproved_supplier_communications_sent"]["value"] == 0


def test_email_endpoint_is_403_before_approval(w):
    from backend.app.main import app
    from backend.app.database.session import get_db

    def override():
        yield w
    app.dependency_overrides[get_db] = override
    try:
        c = TestClient(app)
        assert c.get(f"/api/claims/{DEMO}/email").status_code == 403
        assert c.post(f"/api/claims/{DEMO}/send", json={"actor": "x"}).status_code == 409
        assert c.post(f"/api/claims/{DEMO}/approve", json={"reviewer": ""}).status_code == 409
        r = c.post(f"/api/claims/{DEMO}/approve", json={"reviewer": "alice"})
        assert r.status_code == 200 and r.json()["status"] == "Ready to Send"
        assert "SIMULATED" in c.get(f"/api/claims/{DEMO}/email").json()["draft"]
    finally:
        app.dependency_overrides.clear()


def test_approve_records_reviewer_and_unlocks_draft(w):
    ap.approve(w, DEMO, "alice")
    c = w.get(Claim, DEMO)
    rv = w.scalar(select(HumanReview).where(HumanReview.claim_id == DEMO))
    assert (c.status, c.approved_amount, rv.decision, rv.reviewer) == ("Ready to Send", D("1400"), "APPROVE", "alice")
    assert rv.decided_at is not None and "eighty percent (80%)" in c.supplier_email_draft and "1,400.00" in c.supplier_email_draft


def test_blocked_draft_claims_cannot_be_approved(w):
    for cid in ("CLM-PRP-001-1", "CLM-RHM-001-1", "CLM-LTI-001-1"):
        assert w.get(Claim, cid).status == "Draft"
        with pytest.raises(WorkflowError):
            ap.approve(w, cid, "alice")


def test_assumption_acknowledgement_required(w):
    cid = "CLM-NSW-001-1"  # tariff pass-through unconfirmed -> pending review
    with pytest.raises(WorkflowError, match="acknowledge"):
        ap.approve(w, cid, "alice")
    assert ap.approve(w, cid, "alice", acknowledge_assumptions=True).status == "Ready to Send"


def test_approved_amount_cannot_exceed_calculation(w):
    with pytest.raises(WorkflowError):
        ap.approve(w, DEMO, "alice", approved_amount=D("1400.01"))


def test_reject_requires_reason_blocks_communication_and_stores_feedback(w):
    with pytest.raises(WorkflowError):
        ap.reject(w, DEMO, "alice", "  ")
    ap.reject(w, DEMO, "alice", "Contract under dispute")
    c = w.get(Claim, DEMO)
    assert c.status == "Rejected" and c.supplier_email_draft is None
    with pytest.raises(WorkflowError):
        lg.simulate_send(w, DEMO, "alice")
    with pytest.raises(WorkflowError):
        ap.approve(w, DEMO, "alice")
    fb = w.scalar(select(ReviewerFeedback).where(ReviewerFeedback.claim_id == DEMO))
    assert fb.category == "REJECTED_CLAIM" and fb.reason == "Contract under dispute"


# ---------------------------------------------------------------- edit + feedback
def test_edit_clause_percentage_recalculates_and_records_original_and_corrected(w):
    cid = "CLM-RHM-001-1"  # price-adjustment clause -> entitlement unknown -> Draft
    with pytest.raises(WorkflowError):
        ap.edit(w, cid, "bob", "clause", dict(refund_pct=30), "")   # justification mandatory
    c = ap.edit(w, cid, "bob", "clause", dict(refund_pct=30), "Side letter confirms 30% share")
    assert c.status == "Pending Review" and c.estimated_amount is not None and c.estimated_amount > 0
    fb = w.scalar(select(ReviewerFeedback).where(ReviewerFeedback.claim_id == cid))
    assert fb.category == "INCORRECT_CLAUSE_INTERPRETATION" and fb.corrected_value == {"refund_pct": "30"}
    assert fb.original_value["category"] == "PRICE_ADJUSTMENT" and fb.reviewer == "bob"
    rv = w.scalar(select(HumanReview).where(HumanReview.claim_id == cid))
    assert rv.decision == "EDIT" and rv.changes["original"] and rv.changes["corrected"]


def test_edit_offsets_changes_calculation_deterministically(w):
    c = ap.edit(w, DEMO, "bob", "calculation", dict(offsets="100"), "Agreed freight offset")
    assert c.estimated_amount == D("1300.00")


def test_manual_match_correction_is_stored(w):
    cid = "CLM-RHM-002-1"
    m_before = w.get(Claim, cid).match_id
    ap.edit(w, cid, "bob", "match", dict(invoice_no="RHM/RE/2025/005", line_no=10), "Period list shows May shipment")
    from backend.app.models import RefundMatch
    m = w.get(RefundMatch, m_before)
    assert m.invoice_no == "RHM/RE/2025/005" and m.reviewer_corrected
    fb = w.scalar(select(ReviewerFeedback).where(ReviewerFeedback.claim_id == cid))
    assert fb.category == "WRONG_MATCH" and fb.original_value["status"] == "AMBIGUOUS"
    with pytest.raises(WorkflowError):  # other supplier's invoice
        ap.edit(w, cid, "bob", "match", dict(invoice_no="INV-SZB-2025-0004", line_no=10), "x")


def test_approved_claims_cannot_be_edited(w):
    ap.approve(w, DEMO, "alice")
    with pytest.raises(WorkflowError):
        ap.edit(w, DEMO, "bob", "calculation", dict(offsets="1"), "late change")


# ---------------------------------------------------------------- follow-up + ledger reconciliation
def test_credit_reconciliation_partial_then_full(w):
    sent_demo(w)
    lg.record_response(w, DEMO, "ACKNOWLEDGED", "We will credit in two parts", "alice")
    assert w.get(Claim, DEMO).status == "Supplier Responded"
    lg.reconcile_credit(w, DEMO, "cn-szb-0100", D("1000"), None, "alice")
    L = w.get(RecoveryLedger, DEMO)
    assert (L.estimated_amount, L.approved_amount, L.amount_credited, L.outstanding_amount, L.status) == \
        (D("1400"), D("1400"), D("1000"), D("400"), "Partially Credited")
    with pytest.raises(WorkflowError, match="Duplicate"):
        lg.reconcile_credit(w, DEMO, "CN-SZB-0100", D("400"), None, "alice")
    with pytest.raises(WorkflowError, match="exceeds"):
        lg.reconcile_credit(w, DEMO, "CN-SZB-0101", D("400.01"), None, "alice")
    lg.reconcile_credit(w, DEMO, "CN-SZB-0101", D("400"), None, "alice")
    L = w.get(RecoveryLedger, DEMO)
    assert (L.amount_credited, L.outstanding_amount, L.status) == (D("1400"), D("0"), "Fully Credited")
    assert w.get(Claim, DEMO).status == "Fully Credited"
    lg.close(w, DEMO, "alice")
    assert w.get(Claim, DEMO).status == "Closed"


def test_previous_credit_cannot_be_counted_twice(w):
    sent_demo(w)
    with pytest.raises(WorkflowError, match="already deducted"):
        lg.reconcile_credit(w, DEMO, "CN-SZB-0007", None, None, "alice")


def test_same_credit_note_cannot_hit_two_claims(w):
    sent_demo(w)
    ap.approve(w, "CLM-SZB-002-1", "alice")
    lg.simulate_send(w, "CLM-SZB-002-1", "alice")
    lg.reconcile_credit(w, DEMO, "CN-SZB-0200", D("100"), None, "alice")
    with pytest.raises(WorkflowError, match="Duplicate"):
        lg.reconcile_credit(w, "CLM-SZB-002-1", "CN-SZB-0200", D("100"), None, "alice")
    assert w.scalar(select(func.count()).select_from(CreditNote).where(CreditNote.credit_note_no == "CN-SZB-0200")) == 1


def test_no_credit_or_response_before_send_and_close_only_when_settled(w):
    with pytest.raises(WorkflowError):
        lg.reconcile_credit(w, DEMO, "CN-X", D("10"), None, "a")
    with pytest.raises(WorkflowError):
        lg.record_response(w, DEMO, "ACCEPTED", "", "a")
    ap.approve(w, DEMO, "alice")
    with pytest.raises(WorkflowError):
        lg.close(w, DEMO, "a")


def test_dispute_flow(w):
    sent_demo(w)
    with pytest.raises(WorkflowError):
        lg.dispute(w, DEMO, " ", "a")
    lg.dispute(w, DEMO, "Supplier denies liability", "a")
    assert w.get(RecoveryLedger, DEMO).status == "Disputed"


# ---------------------------------------------------------------- reprocessing keeps human history
def test_reprocess_preserves_reviewed_claims_and_history(w):
    sent_demo(w)
    lg.reconcile_credit(w, DEMO, "CN-SZB-0100", D("1000"), None, "alice")
    ap.edit(w, "CLM-RHM-001-1", "bob", "clause", dict(refund_pct=30), "Side letter")
    reviews, fbs = (w.scalar(select(func.count()).select_from(t)) for t in (HumanReview, ReviewerFeedback))
    out = pipeline.reprocess(w)
    assert DEMO in out["protected_claims"] and "CLM-RHM-001-1" in out["protected_claims"]
    assert w.scalar(select(func.count()).select_from(Claim)) == 9
    L = w.get(RecoveryLedger, DEMO)
    assert (L.amount_credited, L.outstanding_amount, L.status) == (D("1000"), D("400"), "Partially Credited")
    assert w.get(Claim, "CLM-RHM-001-1").estimated_amount > 0
    assert (w.scalar(select(func.count()).select_from(HumanReview)), w.scalar(select(func.count()).select_from(ReviewerFeedback))) == (reviews, fbs)
    assert w.scalar(select(func.count()).select_from(RecoveryLedger)) == 9
    assert evaluate(w)["unapproved_supplier_communications_sent"]["value"] == 0
