"""Workflow endpoints: review actions, ledger, follow-up, documents, feedback, settings."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

import pymupdf
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.api.routes import _row
from backend.app.core.config import settings
from backend.app.database import session as dbs
from backend.app.models import (AuditLog, Claim, RecoveryLedger, ReviewerFeedback, SourceDocument, SupplierResponse)
from backend.app.services import pipeline
from backend.app.services.approval import service as approval
from backend.app.services.document_extraction import ingest
from backend.app.services.feedback.service import add_feedback
from backend.app.services.recovery_tracking import ledger as led
from backend.app.services.recovery_tracking.ledger import WorkflowError

router = APIRouter()


def guarded(fn, db: Session):
    try:
        out = fn()
        db.flush()
        return out
    except WorkflowError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    except (ingest.IngestError, ValueError) as e:
        db.rollback()
        raise HTTPException(422, str(e))


class ApproveIn(BaseModel):
    reviewer: str
    approved_amount: Decimal | None = None
    acknowledge_assumptions: bool = False
    notes: str | None = None


class RejectIn(BaseModel):
    reviewer: str
    reason: str


class EditIn(BaseModel):
    reviewer: str
    edit_type: str
    payload: dict = Field(default_factory=dict)
    reason: str


class ActorIn(BaseModel):
    actor: str = "reviewer"


class ResponseIn(ActorIn):
    response_type: str
    message: str = ""


class CreditIn(ActorIn):
    credit_note_no: str
    amount: Decimal | None = None
    credit_date: date | None = None


class ReasonIn(ActorIn):
    reason: str


class FeedbackIn(BaseModel):
    category: str
    original: dict | None = None
    corrected: dict | None = None
    reason: str | None = None
    document: str | None = None
    reviewer: str
    claim_id: str | None = None


@router.post("/claims/{claim_id}/approve")
def approve(claim_id: str, body: ApproveIn, db: Session = Depends(dbs.get_db)) -> dict:
    c = guarded(lambda: approval.approve(db, claim_id, body.reviewer, body.approved_amount,
                                         body.acknowledge_assumptions, body.notes), db)
    return {**_row(c, {"supplier_email_draft"}), "email_draft_ready": bool(c.supplier_email_draft)}


@router.post("/claims/{claim_id}/reject")
def reject(claim_id: str, body: RejectIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: approval.reject(db, claim_id, body.reviewer, body.reason), db), {"supplier_email_draft"})


@router.post("/claims/{claim_id}/edit")
def edit(claim_id: str, body: EditIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: approval.edit(db, claim_id, body.reviewer, body.edit_type, body.payload, body.reason), db),
                {"supplier_email_draft"})


@router.get("/claims/{claim_id}/email")
def email_draft(claim_id: str, db: Session = Depends(dbs.get_db)) -> dict:
    c = db.get(Claim, claim_id)
    if c is None:
        raise HTTPException(404, "claim not found")
    if not c.supplier_email_draft or not led.has_approval(db, claim_id):
        raise HTTPException(403, "Supplier communication is unlocked only after human approval")
    return dict(claim_id=claim_id, status=c.status, draft=c.supplier_email_draft)


@router.post("/claims/{claim_id}/send")
def send(claim_id: str, body: ActorIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: led.simulate_send(db, claim_id, body.actor), db), {"supplier_email_draft"})


@router.post("/claims/{claim_id}/response")
def response(claim_id: str, body: ResponseIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: led.record_response(db, claim_id, body.response_type, body.message, body.actor), db),
                {"supplier_email_draft"})


@router.post("/claims/{claim_id}/credit")
def credit(claim_id: str, body: CreditIn, db: Session = Depends(dbs.get_db)) -> dict:
    guarded(lambda: led.reconcile_credit(db, claim_id, body.credit_note_no, body.amount, body.credit_date, body.actor), db)
    return _row(db.get(RecoveryLedger, claim_id))


@router.post("/claims/{claim_id}/dispute")
def dispute(claim_id: str, body: ReasonIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: led.dispute(db, claim_id, body.reason, body.actor), db), {"supplier_email_draft"})


@router.post("/claims/{claim_id}/close")
def close(claim_id: str, body: ActorIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: led.close(db, claim_id, body.actor), db), {"supplier_email_draft"})


@router.post("/matches/{match_id}/correct")
def correct_match(match_id: int, claim_id: str, reviewer: str, invoice_no: str, line_no: int, reason: str,
                  db: Session = Depends(dbs.get_db)) -> dict:
    """Manual match correction (stored as an EDIT review + feedback; claim is recalculated)."""
    return _row(guarded(lambda: approval.edit(db, claim_id, reviewer, "match",
                                              dict(invoice_no=invoice_no, line_no=line_no), reason), db),
                {"supplier_email_draft"})


@router.get("/ledger")
def ledger(db: Session = Depends(dbs.get_db)) -> list[dict]:
    out = []
    for r in db.scalars(select(RecoveryLedger).order_by(RecoveryLedger.claim_id)):
        corr = db.scalars(select(ReviewerFeedback).where(ReviewerFeedback.claim_id == r.claim_id)).all()
        out.append({**_row(r), "reviewer_corrections": len(corr)})
    return out


@router.get("/claims/{claim_id}/history")
def history(claim_id: str, db: Session = Depends(dbs.get_db)) -> dict:
    from backend.app.models import HumanReview
    return dict(
        reviews=[_row(r) for r in db.scalars(select(HumanReview).where(HumanReview.claim_id == claim_id))],
        responses=[_row(r) for r in db.scalars(select(SupplierResponse).where(SupplierResponse.claim_id == claim_id))],
        audit=[_row(a) for a in db.scalars(select(AuditLog).where(AuditLog.entity_id == claim_id).order_by(AuditLog.audit_id))])


@router.get("/feedback")
def feedback(db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [_row(f) for f in db.scalars(select(ReviewerFeedback).order_by(ReviewerFeedback.feedback_id.desc()))]


@router.post("/feedback")
def post_feedback(body: FeedbackIn, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: add_feedback(db, body.category, body.original, body.corrected, None, body.reason,
                                             body.document, body.reviewer, body.claim_id), db))


@router.get("/audit")
def audit_log(limit: int = 200, db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [_row(a) for a in db.scalars(select(AuditLog).order_by(AuditLog.audit_id.desc()).limit(limit))]


# ---------------------------------------------------------------- pipeline / documents / settings
@router.post("/pipeline/reprocess")
def reprocess(db: Session = Depends(dbs.get_db)) -> dict:
    """Rebuild derived data; reviewed claims, reviews, feedback, ledger and audit history are preserved."""
    return pipeline.reprocess(db)


@router.post("/documents/upload")
async def upload(doc_type: str = Form(...), supplier_id: str | None = Form(None), file: UploadFile = File(...),
                 db: Session = Depends(dbs.get_db)) -> dict:
    data = await file.read()
    if len(data) > 10_000_000:
        raise HTTPException(413, "File too large")
    return _row(guarded(lambda: ingest.ingest_upload(db, doc_type, file.filename or "upload", data, supplier_id), db))


@router.post("/documents/{doc_id}/reprocess")
def reprocess_doc(doc_id: int, db: Session = Depends(dbs.get_db)) -> dict:
    return _row(guarded(lambda: ingest.reprocess_document(db, doc_id), db))


@router.get("/documents/{doc_id}/preview")
def preview(doc_id: int, page: int = 1, db: Session = Depends(dbs.get_db)) -> Response:
    d = db.get(SourceDocument, doc_id)
    if d is None:
        raise HTTPException(404, "document not found")
    from pathlib import Path
    p = Path(d.path)
    if not p.exists():
        raise HTTPException(404, "file missing")
    if p.suffix.lower() == ".pdf":
        pdf = pymupdf.open(str(p))
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "page out of range")
        return Response(pdf[page - 1].get_pixmap(dpi=90).tobytes("png"), media_type="image/png")
    return Response(p.read_text(encoding="utf-8"), media_type="text/plain; charset=utf-8")


class ConfigIn(BaseModel):
    ai_mode: str | None = None
    claude_model: str | None = None
    openrouter_model: str | None = None
    openrouter_api_key: str | None = None  # memory only, like the Anthropic key
    anthropic_api_key: str | None = None  # kept in process memory only; never stored or returned


@router.get("/config")
def get_config() -> dict:
    return dict(ai_mode=settings.ai_mode, ai_active=settings.ai_active,
                claude_model=settings.claude_model, api_key_configured=bool(settings.anthropic_api_key),
                openrouter_model=settings.openrouter_model, openrouter_key_configured=bool(settings.openrouter_api_key),
                price_anomaly_threshold_pct=settings.price_anomaly_threshold_pct,
                review_confidence_threshold=settings.review_confidence_threshold, database=dbs.health(),
                sap_adapter="MockSAPAdapter", data_dir=str(settings.data_dir))


@router.post("/config")
def set_config(body: ConfigIn) -> dict:
    if body.ai_mode is not None:
        if body.ai_mode not in ("mock", "claude", "openrouter"):
            raise HTTPException(422, "ai_mode must be mock, claude or openrouter")
        settings.ai_mode = body.ai_mode
    if body.claude_model:
        settings.claude_model = body.claude_model
    if body.openrouter_model:
        settings.openrouter_model = body.openrouter_model
    if body.openrouter_api_key:
        settings.openrouter_api_key = body.openrouter_api_key
    if body.anthropic_api_key:
        settings.anthropic_api_key = body.anthropic_api_key
    return get_config()


# ---------------------------------------------------------------- dashboard + helper listings
@router.get("/dashboard")
def dashboard(db: Session = Depends(dbs.get_db)) -> dict:
    """Every dashboard number is aggregated from database rows (nothing hard-coded)."""
    from sqlalchemy import func
    from backend.app.models import Invoice, PurchaseOrder, Supplier, TariffDetection
    n = lambda m: db.scalar(select(func.count()).select_from(m)) or 0  # noqa: E731
    dets = db.scalars(select(TariffDetection).where(TariffDetection.status != "NO_TARIFF_EVIDENCE")).all()
    flagged_lines = {(d.invoice_no, d.related_line_no or d.line_no) for d in dets}
    claims = db.scalars(select(Claim)).all()
    leds = {l.claim_id: l for l in db.scalars(select(RecoveryLedger))}
    names = {s.supplier_id: s.name for s in db.scalars(select(Supplier))}
    live = [c for c in claims if c.status not in ("Rejected",) and c.estimated_amount]
    approved_states = {"Approved", "Ready to Send", "Sent (Simulated)", "Supplier Responded", "Partially Credited",
                       "Fully Credited", "Disputed", "Closed"}
    zero = Decimal("0")
    per_sup: dict[str, dict] = {}
    for c in claims:
        l = leds.get(c.claim_id)
        r = per_sup.setdefault(c.supplier_id or "unknown", dict(supplier=names.get(c.supplier_id, "Unidentified"),
                                                                 estimated=0.0, approved=0.0, credited=0.0))
        r["estimated"] += float(c.estimated_amount or zero) if c.status != "Rejected" else 0.0
        r["approved"] += float(c.approved_amount or zero)
        r["credited"] += float(l.amount_credited if l else zero)
    return dict(
        suppliers=n(Supplier), purchase_orders=n(PurchaseOrder), invoices_analysed=n(Invoice),
        tariff_opportunities=len(flagged_lines),
        potential_recovery=float(sum((c.estimated_amount for c in live), zero)),
        approved_amount=float(sum((c.approved_amount or zero for c in claims), zero)),
        credited=float(sum((l.amount_credited for l in leds.values()), zero)),
        outstanding=float(sum((l.outstanding_amount for c in claims if c.status in approved_states
                               for l in [leds[c.claim_id]] if c.claim_id in leds and c.status not in ("Closed", "Fully Credited")), zero)),
        by_supplier=list(per_sup.values()),
        detections_by_status=dict(db.execute(select(TariffDetection.status, func.count()).group_by(TariffDetection.status)).all()),
        claims_by_status=dict(db.execute(select(Claim.status, func.count()).group_by(Claim.status)).all()),
        estimated_vs_actual=[dict(claim=c.claim_id, estimated=float(c.estimated_amount or zero),
                                  credited=float(leds[c.claim_id].amount_credited) if c.claim_id in leds else 0.0)
                             for c in claims if c.estimated_amount])


@router.get("/invoice-lines")
def invoice_lines(supplier_id: str, db: Session = Depends(dbs.get_db)) -> list[dict]:
    from backend.app.models import Invoice, InvoiceItem
    rows = db.execute(select(InvoiceItem, Invoice).join(Invoice).where(
        Invoice.supplier_id == supplier_id, InvoiceItem.line_type == "MATERIAL").order_by(Invoice.invoice_date)).all()
    return [dict(invoice_no=i.invoice_no, line_no=it.line_no, po_number=i.po_number, material_id=it.material_id,
                 description=it.description, quantity=float(it.quantity), unit_price=float(it.unit_price),
                 invoice_date=i.invoice_date.isoformat()) for it, i in rows]


@router.get("/reviews/summary")
def reviews_summary(db: Session = Depends(dbs.get_db)) -> dict:
    from sqlalchemy import func
    from backend.app.models import HumanReview
    return dict(db.execute(select(HumanReview.decision, func.count()).group_by(HumanReview.decision)).all())
