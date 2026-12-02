"""Phase 3 endpoints: detection/supplier feedback, learned rules, simulated training, held-out evaluation."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database import session as dbs
from backend.app.models import InvoiceItem, LearnedRule, RefundNotification, Supplier, TariffDetection
from backend.app.services.feedback import learned
from backend.app.services.feedback.service import add_feedback

router = APIRouter()
STATUSES = ("EXPLICIT_TARIFF", "POSSIBLE_HIDDEN_TARIFF", "NO_TARIFF_EVIDENCE")


class DetectionFeedbackIn(BaseModel):
    invoice_no: str
    line_no: int
    correct_status: str
    reviewer: str
    reason: str = ""


class NoticeSupplierIn(BaseModel):
    supplier_id: str
    reviewer: str
    reason: str = ""


class RuleStatusIn(BaseModel):
    status: str
    actor: str


@router.post("/detections/feedback")
def detection_feedback(body: DetectionFeedbackIn, db: Session = Depends(dbs.get_db)) -> dict:
    """The server reads the line description itself, so a correction cannot be attached to text that is not on the invoice."""
    if body.correct_status not in STATUSES:
        raise HTTPException(422, f"correct_status must be one of {STATUSES}")
    if not body.reviewer.strip():
        raise HTTPException(422, "reviewer is required")
    item = db.scalar(select(InvoiceItem).where(InvoiceItem.invoice_no == body.invoice_no, InvoiceItem.line_no == body.line_no))
    if item is None or item.line_type != "CHARGE":
        raise HTTPException(404, "Only charge lines of existing invoices can be corrected")
    cur = db.scalars(select(TariffDetection.status).where(TariffDetection.invoice_no == body.invoice_no,
                                                          TariffDetection.line_no == body.line_no)).first()
    fb = add_feedback(db, "INCORRECT_TARIFF_DETECTION", dict(invoice_no=body.invoice_no, line_no=body.line_no, status=cur),
                      dict(description=item.description, correct_status=body.correct_status), "EDIT",
                      body.reason or None, body.invoice_no, body.reviewer, None)
    return dict(feedback_id=fb.feedback_id, phrase=learned.phrase_of(item.description))


@router.post("/notices/{notice_id}/supplier")
def notice_supplier(notice_id: str, body: NoticeSupplierIn, db: Session = Depends(dbs.get_db)) -> dict:
    n = db.get(RefundNotification, notice_id)
    if n is None or db.get(Supplier, body.supplier_id) is None:
        raise HTTPException(404, "Unknown notice or supplier")
    if not n.supplier_name_raw:
        raise HTTPException(422, "The notice has no extracted supplier name to learn from")
    if not body.reviewer.strip():
        raise HTTPException(422, "reviewer is required")
    fb = add_feedback(db, "INCORRECT_SUPPLIER_EXTRACTION", dict(supplier_id=n.supplier_id),
                      dict(supplier_name_raw=n.supplier_name_raw, supplier_id=body.supplier_id), "EDIT",
                      body.reason or None, n.refund_reference, body.reviewer, None)
    return dict(feedback_id=fb.feedback_id, note="Applied the next time documents are ingested (Reset and run pipeline).")


@router.get("/learning/rules")
def rules(db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [learned.rule_view(r) for r in db.scalars(select(LearnedRule).order_by(LearnedRule.kind, LearnedRule.value))]


@router.post("/learning/consolidate")
def consolidate(db: Session = Depends(dbs.get_db)) -> dict:
    return learned.consolidate(db)


@router.post("/learning/rules/{rule_id}/status")
def rule_status(rule_id: int, body: RuleStatusIn, db: Session = Depends(dbs.get_db)) -> dict:
    try:
        return learned.rule_view(learned.set_rule_status(db, rule_id, body.status, body.actor))
    except KeyError:
        raise HTTPException(404, "Unknown rule")
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/learning/simulate-training")
def simulate_training(db: Session = Depends(dbs.get_db)) -> dict:
    return learned.simulate_training(db)


@router.post("/learning/evaluate")
def evaluate_learning(db: Session = Depends(dbs.get_db)) -> dict:
    return learned.compare_on_holdout(db)


@router.get("/learning/result")
def last_result() -> dict:
    p = settings.generated_dir / "reports" / "learning_evaluation.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
