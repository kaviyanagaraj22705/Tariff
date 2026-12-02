"""Human review actions: APPROVE / EDIT / REJECT. Enforced here (backend), not in the UI."""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import (Claim, ContractClause, HumanReview, Invoice, InvoiceItem, RecoveryCalculation,
                                RefundMatch, RefundNotification, Supplier)
from backend.app.services import pipeline
from backend.app.services.feedback.service import add_feedback
from backend.app.services.recovery_calculation.engine import CALCULATED_STATUSES, PENDING
from backend.app.services.recovery_tracking.ledger import WorkflowError, ensure_ledger, set_status
from backend.app.utils.audit import audit


def _claim(db: Session, claim_id: str) -> Claim:
    c = db.get(Claim, claim_id)
    if c is None:
        raise WorkflowError("Unknown claim")
    return c


def _need(text: str | None, what: str) -> str:
    if not text or not text.strip():
        raise WorkflowError(f"{what} is required")
    return text.strip()


def draft_supplier_email(db: Session, claim: Claim) -> str:
    calc = db.get(RecoveryCalculation, claim.calc_id)
    match = db.get(RefundMatch, claim.match_id)
    notice = db.get(RefundNotification, match.notice_id)
    sup = db.get(Supplier, claim.supplier_id)
    clause = db.get(ContractClause, calc.clause_pk) if calc.clause_pk else None
    quote = f'"{clause.quote}"' if clause and clause.quote else "(see contract)"
    return (f"[SIMULATED - NOT SENT]\nTo: accounts receivable, {sup.name}\n"
            f"Subject: Request for credit note - duty refund share - {notice.refund_reference or notice.notice_id} "
            f"- {claim.claim_id}\n\nDear {sup.name} team,\n\n"
            f"We refer to your notification {notice.refund_reference or notice.notice_id} regarding a customs duty refund. "
            f"It relates to invoice {claim.invoice_no} (PO {claim.po_number}).\n\n"
            f"Under {clause.contract_id if clause else 'the supply agreement'} (section {clause.section_ref if clause else '-'}):\n"
            f"{quote}\n\n"
            f"Refund reported: INR {calc.supplier_refund_amount:,.2f}. Our entitlement per the clause: "
            f"INR {calc.entitlement_amount:,.2f}. Credits already received: INR {calc.previous_credit:,.2f}.\n"
            f"We therefore request a credit note of INR {claim.approved_amount:,.2f}. "
            f"Please confirm or share any supporting documents within 30 days.\n\nRegards,\nProcurement / Accounts Payable\n"
            f"Meridian Industrial Components Pvt Ltd\n")


def approve(db: Session, claim_id: str, reviewer: str, approved_amount: Decimal | None = None,
            acknowledge_assumptions: bool = False, notes: str | None = None) -> Claim:
    reviewer = _need(reviewer, "Reviewer")
    claim = _claim(db, claim_id)
    if claim.status != "Pending Review":
        raise WorkflowError(f"Only a claim in 'Pending Review' can be approved (current: {claim.status})")
    calc = db.get(RecoveryCalculation, claim.calc_id)
    if calc.status not in CALCULATED_STATUSES or not calc.potential_recovery or calc.potential_recovery <= 0:
        raise WorkflowError("No calculated recovery amount: this claim cannot be approved")
    if calc.status == PENDING and not acknowledge_assumptions:
        raise WorkflowError("Calculation rests on unresolved assumptions/conditions; reviewer must acknowledge them")
    amount = Decimal(str(approved_amount)) if approved_amount is not None else claim.estimated_amount
    if amount <= 0 or amount > claim.estimated_amount:
        raise WorkflowError(f"Approved amount must be > 0 and <= the calculated {claim.estimated_amount}")
    db.add(HumanReview(claim_id=claim_id, decision="APPROVE", reviewer=reviewer, reason=notes,
                       changes=dict(approved_amount=str(amount), estimated=str(claim.estimated_amount),
                                    acknowledged_assumptions=acknowledge_assumptions)))
    db.flush()
    claim.approved_amount = amount
    set_status(db, claim, "Approved", reviewer, notes)
    claim.supplier_email_draft = draft_supplier_email(db, claim)
    set_status(db, claim, "Ready to Send", reviewer, "supplier communication draft generated")
    audit(db, "CLAIM_APPROVED", "Claim", claim_id, dict(amount=str(amount)), reviewer)
    return claim


def reject(db: Session, claim_id: str, reviewer: str, reason: str) -> Claim:
    reviewer, reason = _need(reviewer, "Reviewer"), _need(reason, "Rejection reason")
    claim = _claim(db, claim_id)
    if claim.status not in ("Pending Review", "Draft"):
        raise WorkflowError(f"Cannot reject a claim in status {claim.status}")
    db.add(HumanReview(claim_id=claim_id, decision="REJECT", reviewer=reviewer, reason=reason))
    db.flush()
    claim.supplier_email_draft = None
    set_status(db, claim, "Rejected", reviewer, reason)
    add_feedback(db, "REJECTED_CLAIM", dict(status=claim.status, estimated=str(claim.estimated_amount)), None, "REJECT",
                 reason, claim.invoice_no, reviewer, claim_id)
    audit(db, "CLAIM_REJECTED", "Claim", claim_id, dict(reason=reason), reviewer)
    return claim


def edit(db: Session, claim_id: str, reviewer: str, edit_type: str, payload: dict, reason: str) -> Claim:
    """edit_type: match {invoice_no,line_no} | calculation {offsets?,refund_amount?} | clause {refund_pct} |
    feedback {category, original, corrected} (records a correction that changes no number)."""
    reviewer, reason = _need(reviewer, "Reviewer"), _need(reason, "Justification")
    claim = _claim(db, claim_id)
    if claim.status not in ("Draft", "Pending Review"):
        raise WorkflowError("Only unapproved claims can be edited")
    match = db.get(RefundMatch, claim.match_id)
    calc = db.get(RecoveryCalculation, claim.calc_id)
    prev_over = dict((calc.inputs or {}).get("reviewer_overrides") or {})
    original, corrected, category = {}, {}, ""
    if edit_type == "match":
        inv = db.get(Invoice, payload.get("invoice_no"))
        line = db.scalar(select(InvoiceItem).where(InvoiceItem.invoice_no == payload.get("invoice_no"),
                                                   InvoiceItem.line_no == payload.get("line_no"),
                                                   InvoiceItem.line_type == "MATERIAL")) if inv else None
        if inv is None or line is None or inv.supplier_id != match.supplier_id:
            raise WorkflowError("Corrected invoice/line must be a material line of the same supplier")
        original = dict(invoice_no=match.invoice_no, line_no=match.line_no, status=match.status)
        corrected = dict(invoice_no=inv.invoice_no, line_no=line.line_no)
        match.invoice_no, match.line_no, match.po_number = inv.invoice_no, line.line_no, inv.po_number
        match.material_id, match.reviewer_corrected = line.material_id, True
        match.rationale = list(match.rationale) + [f"Reviewer {reviewer} corrected match: {reason}"]
        category = "WRONG_MATCH"
    elif edit_type == "calculation":
        allowed = {k: payload[k] for k in ("offsets", "refund_amount") if k in payload}
        if not allowed or any(Decimal(str(v)) < 0 for v in allowed.values()):
            raise WorkflowError("Provide non-negative offsets and/or refund_amount")
        original = {k: str(prev_over.get(k, getattr(calc, "offsets") if k == "offsets" else calc.supplier_refund_amount))
                    for k in allowed}
        corrected = {k: str(v) for k, v in allowed.items()}
        prev_over.update(corrected)
        category = "INCORRECT_EXTRACTED_AMOUNT" if "refund_amount" in allowed else "INCORRECT_CALCULATION_INPUT"
    elif edit_type == "clause":
        pct = Decimal(str(payload.get("refund_pct", "")))
        if not (0 < pct <= 100):
            raise WorkflowError("refund_pct must be between 0 and 100")
        cl = db.get(ContractClause, calc.clause_pk) if calc.clause_pk else None
        if cl is None:
            raise WorkflowError("No clause to correct")
        original = dict(category=cl.category, refund_pct=str(cl.refund_pct) if cl.refund_pct is not None else None)
        corrected = dict(refund_pct=str(pct))
        cl.review_status = "REVIEWER_CORRECTED"
        prev_over["refund_pct"] = str(pct)
        category = "INCORRECT_CLAUSE_INTERPRETATION"
    elif edit_type == "feedback":
        category = payload.get("category", "")
        original, corrected = payload.get("original") or {}, payload.get("corrected") or {}
    else:
        raise WorkflowError("Unknown edit type")
    db.add(HumanReview(claim_id=claim_id, decision="EDIT", reviewer=reviewer, reason=reason,
                       changes=dict(type=edit_type, original=original, corrected=corrected)))
    db.flush()
    add_feedback(db, category, original, corrected, "EDIT", reason, claim.invoice_no, reviewer, claim_id)
    if edit_type != "feedback":
        pipeline.recalculate_match(db, match, prev_over)
        claim = db.get(Claim, claim_id)
    audit(db, "CLAIM_EDITED", "Claim", claim_id, dict(type=edit_type, original=original, corrected=corrected), reviewer)
    return claim
