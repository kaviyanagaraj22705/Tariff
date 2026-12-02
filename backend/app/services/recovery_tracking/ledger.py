"""Recovery ledger, claim state machine, simulated follow-up and credit reconciliation.

BACKEND GATE: any transition into Ready to Send / Sent / post-send states requires an APPROVE row in
`human_reviews` for the claim. The UI cannot bypass it. Nothing here ever contacts a supplier (simulation only).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Claim, CreditNote, HumanReview, RecoveryCalculation, RecoveryLedger, SupplierResponse
from backend.app.utils.audit import audit

D = Decimal
TARIFF_CREDIT_REASON = "TARIFF_REFUND_SHARE"


class WorkflowError(Exception):
    """A business-rule violation (HTTP 409/422 at the API layer)."""


ALLOWED: dict[str, set[str]] = {
    "Draft": {"Pending Review", "Rejected"},
    "Pending Review": {"Approved", "Rejected", "Draft"},
    "Approved": {"Ready to Send"},
    "Ready to Send": {"Sent (Simulated)"},
    "Sent (Simulated)": {"Supplier Responded", "Partially Credited", "Fully Credited", "Disputed"},
    "Supplier Responded": {"Supplier Responded", "Partially Credited", "Fully Credited", "Disputed"},
    "Partially Credited": {"Partially Credited", "Fully Credited", "Disputed", "Supplier Responded"},
    "Disputed": {"Supplier Responded", "Partially Credited", "Fully Credited", "Closed"},
    "Fully Credited": {"Closed"},
    "Rejected": {"Closed"},
    "Closed": set(),
}
NEEDS_APPROVAL = {"Approved", "Ready to Send", "Sent (Simulated)", "Supplier Responded", "Partially Credited",
                  "Fully Credited", "Disputed"}
POST_SEND = {"Sent (Simulated)", "Supplier Responded", "Partially Credited", "Disputed"}


def has_approval(db: Session, claim_id: str) -> bool:
    return db.scalar(select(HumanReview.review_id).where(HumanReview.claim_id == claim_id,
                                                         HumanReview.decision == "APPROVE")) is not None


def set_status(db: Session, claim: Claim, new: str, actor: str = "system", note: str | None = None) -> None:
    if new not in ALLOWED.get(claim.status, set()):
        raise WorkflowError(f"Illegal transition {claim.status!r} -> {new!r}")
    if new in NEEDS_APPROVAL and not has_approval(db, claim.claim_id):
        raise WorkflowError(f"Claim {claim.claim_id} has no human approval; cannot move to {new!r}")
    old = claim.status
    claim.status = new
    audit(db, "STATUS_CHANGE", "Claim", claim.claim_id, dict(old=old, new=new, note=note), actor)
    ensure_ledger(db, claim)


def ensure_ledger(db: Session, claim: Claim) -> RecoveryLedger:
    led = db.get(RecoveryLedger, claim.claim_id)
    if led is None:
        led = RecoveryLedger(claim_id=claim.claim_id, amount_credited=D("0"))
        db.add(led)
    led.supplier_id, led.po_number, led.invoice_no = claim.supplier_id, claim.po_number, claim.invoice_no
    led.estimated_amount = claim.estimated_amount or D("0")
    led.approved_amount = claim.approved_amount or D("0")
    credited = led.amount_credited or D("0")
    base = led.approved_amount if led.approved_amount > 0 else led.estimated_amount
    led.outstanding_amount = max(D("0"), base - credited)
    led.status = claim.status
    db.flush()
    return led


def simulate_send(db: Session, claim_id: str, actor: str) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise WorkflowError("Unknown claim")
    if not claim.supplier_email_draft:
        raise WorkflowError("No supplier communication draft exists (it is generated only on approval)")
    set_status(db, claim, "Sent (Simulated)", actor, "simulated send - no email transmitted")
    audit(db, "SIMULATED_SEND", "Claim", claim_id, dict(note="No real email was sent"), actor)
    return claim


def record_response(db: Session, claim_id: str, response_type: str, message: str, actor: str) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None or claim.status not in POST_SEND:
        raise WorkflowError("A supplier response can only be recorded after the (simulated) claim was sent")
    if response_type not in ("ACKNOWLEDGED", "ACCEPTED", "INFO_REQUESTED", "DISPUTED"):
        raise WorkflowError("Unknown response type")
    db.add(SupplierResponse(claim_id=claim_id, response_type=response_type, message=message))
    target = "Disputed" if response_type == "DISPUTED" else "Supplier Responded"
    if claim.status in ("Partially Credited",) and target == "Supplier Responded":
        target = "Partially Credited"  # keep credit status; response is still logged
    if claim.status != target:
        set_status(db, claim, target, actor, f"supplier response {response_type}")
    led = ensure_ledger(db, claim)
    led.supplier_response = f"[{response_type}] {message}"
    audit(db, "SUPPLIER_RESPONSE", "Claim", claim_id, dict(type=response_type), actor)
    return claim


def reconcile_credit(db: Session, claim_id: str, credit_note_no: str, amount: Decimal | None, credit_date: date | None,
                     actor: str) -> Claim:
    """Apply an actual credit note against a claim. A credit-note number can be reconciled exactly once."""
    claim = db.get(Claim, claim_id)
    if claim is None or claim.status not in POST_SEND:
        raise WorkflowError("Credits can only be reconciled after the claim was sent (simulated)")
    no = (credit_note_no or "").strip().upper()
    if not no:
        raise WorkflowError("Credit note number is required")
    calc = db.get(RecoveryCalculation, claim.calc_id)
    if no in (calc.credit_note_nos or []):
        raise WorkflowError(f"{no} was already deducted as a previous credit in this claim's calculation")
    cn = db.get(CreditNote, no)
    if cn is not None:
        if cn.reconciled_claim_id:
            raise WorkflowError(f"Duplicate: credit note {no} is already reconciled to {cn.reconciled_claim_id}")
        if cn.supplier_id != claim.supplier_id:
            raise WorkflowError("Credit note belongs to a different supplier")
        amount = cn.amount
    elif amount is None or Decimal(amount) <= 0:
        raise WorkflowError("A positive credit amount is required for a new credit note")
    led = ensure_ledger(db, claim)
    if Decimal(amount) > led.outstanding_amount:  # validate BEFORE persisting anything
        raise WorkflowError(f"Credit {amount} exceeds outstanding {led.outstanding_amount}")
    if cn is None:
        cn = CreditNote(credit_note_no=no, supplier_id=claim.supplier_id, invoice_no=claim.invoice_no,
                        po_number=claim.po_number, amount=Decimal(amount), currency="INR",
                        credit_date=credit_date or date.today(), reason_code=TARIFF_CREDIT_REASON,
                        reason_text=f"Credit against {claim_id}")
        db.add(cn)
    cn.reconciled_claim_id = claim_id
    led.amount_credited = (led.amount_credited or D("0")) + Decimal(amount)
    db.add(SupplierResponse(claim_id=claim_id, response_type="CREDIT_RECEIVED", message=f"{no}: {amount}",
                            credit_note_no=no))
    led.outstanding_amount = max(D("0"), (led.approved_amount or D("0")) - led.amount_credited)
    new = "Fully Credited" if led.outstanding_amount == 0 else "Partially Credited"
    set_status(db, claim, new, actor, f"credit {no} {amount}")
    led.outstanding_amount = max(D("0"), (led.approved_amount or D("0")) - led.amount_credited)
    audit(db, "CREDIT_RECONCILED", "Claim", claim_id, dict(credit_note=no, amount=str(amount),
                                                          outstanding=str(led.outstanding_amount)), actor)
    return claim


def dispute(db: Session, claim_id: str, reason: str, actor: str) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None or claim.status not in POST_SEND:
        raise WorkflowError("Only a sent claim can be disputed")
    if not reason.strip():
        raise WorkflowError("Dispute reason required")
    db.add(SupplierResponse(claim_id=claim_id, response_type="DISPUTED", message=reason))
    set_status(db, claim, "Disputed", actor, reason)
    return claim


def close(db: Session, claim_id: str, actor: str) -> Claim:
    claim = db.get(Claim, claim_id)
    if claim is None:
        raise WorkflowError("Unknown claim")
    set_status(db, claim, "Closed", actor)
    return claim
