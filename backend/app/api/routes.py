from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.database import session as dbs
from backend.app.models import (Claim, ClaimEvidence, ContractClause, Invoice, RecoveryCalculation, RefundMatch,
                                RefundNotification, SourceDocument, Supplier, TariffDetection)
from backend.app.services import pipeline
from backend.app.services.claim_generation.service import build_claim_pdf
from backend.app.services.evaluation.evaluator import evaluate

router = APIRouter()


def _row(o, exclude: set[str] | None = None) -> dict:
    exclude = exclude or set()
    out = {}
    for c in o.__table__.columns:
        if c.name in exclude:
            continue
        v = getattr(o, c.name)
        out[c.name] = float(v) if hasattr(v, "quantize") else (v.isoformat() if hasattr(v, "isoformat") else v)
    return out


@router.get("/health")
def health() -> dict:
    return {**dbs.health(), "ai_mode": settings.ai_active, "model": settings.active_model}


@router.post("/pipeline/run")
def run_pipeline(regenerate_data: bool = False, db: Session = Depends(dbs.get_db)) -> dict:
    """Resets the DB and re-runs every stage on the (optionally regenerated) SYNTHETIC dataset."""
    return pipeline.run_full_pipeline(db, regenerate_data=regenerate_data)


@router.get("/summary")
def summary(db: Session = Depends(dbs.get_db)) -> dict:
    """Dashboard numbers - every value is computed from database rows."""
    count = lambda m: db.scalar(select(func.count()).select_from(m)) or 0  # noqa: E731
    det = dict(db.execute(select(TariffDetection.status, func.count()).group_by(TariffDetection.status)).all())
    claims = dict(db.execute(select(Claim.status, func.count()).group_by(Claim.status)).all())
    potential = db.scalar(select(func.coalesce(func.sum(Claim.estimated_amount), 0))) or 0
    return dict(suppliers=count(Supplier), invoices=count(Invoice), detections_by_status=det, claims_by_status=claims,
                potential_recovery=float(potential), refund_notices=count(RefundNotification))


@router.get("/detections")
def detections(status: str | None = None, supplier_id: str | None = None, db: Session = Depends(dbs.get_db)) -> list[dict]:
    q = select(TariffDetection)
    if status:
        q = q.where(TariffDetection.status == status)
    if supplier_id:
        q = q.where(TariffDetection.supplier_id == supplier_id)
    return [_row(d) for d in db.scalars(q.order_by(TariffDetection.invoice_no, TariffDetection.line_no))]


@router.get("/clauses")
def clauses(db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [_row(c) for c in db.scalars(select(ContractClause).order_by(ContractClause.contract_id))]


@router.get("/matches")
def matches(db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [_row(m) for m in db.scalars(select(RefundMatch).order_by(RefundMatch.match_id))]


@router.get("/calculations/{calc_id}")
def calculation(calc_id: int, db: Session = Depends(dbs.get_db)) -> dict:
    c = db.get(RecoveryCalculation, calc_id)
    if not c:
        raise HTTPException(404, "calculation not found")
    return _row(c)


@router.get("/claims")
def claims(db: Session = Depends(dbs.get_db)) -> list[dict]:
    return [_row(c, {"supplier_email_draft"}) for c in db.scalars(select(Claim).order_by(Claim.claim_id))]


@router.get("/claims/{claim_id}")
def claim(claim_id: str, db: Session = Depends(dbs.get_db)) -> dict:
    c = db.get(Claim, claim_id)
    if not c:
        raise HTTPException(404, "claim not found")
    ev = db.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id == claim_id)).all()
    return {**_row(c), "evidence": [_row(e) for e in ev], "calculation": _row(db.get(RecoveryCalculation, c.calc_id))}


@router.get("/claims/{claim_id}/pdf")
def claim_pdf(claim_id: str, db: Session = Depends(dbs.get_db)) -> FileResponse:
    if not db.get(Claim, claim_id):
        raise HTTPException(404, "claim not found")
    path = build_claim_pdf(db, claim_id)
    return FileResponse(path, media_type="application/pdf", filename=f"{claim_id}.pdf")


@router.get("/documents")
def documents(doc_type: str | None = None, db: Session = Depends(dbs.get_db)) -> list[dict]:
    q = select(SourceDocument)
    if doc_type:
        q = q.where(SourceDocument.doc_type == doc_type)
    return [_row(d) for d in db.scalars(q)]


@router.get("/evaluation")
def evaluation(db: Session = Depends(dbs.get_db)) -> dict:
    return evaluate(db)


@router.get("/sap/status")
def sap_status() -> dict:
    """What the SAP adapter currently serves. Honest: this is the MOCK adapter reading exported files, not a live SAP."""
    from backend.app.adapters.mock_sap.adapter import MockSAPAdapter
    a = MockSAPAdapter()
    feeds = {"Suppliers": a.get_suppliers, "Materials": a.get_materials, "Purchase orders": a.get_purchase_orders,
             "PO items": a.get_purchase_order_items, "Supplier invoices": a.get_invoices,
             "Goods receipts": a.get_goods_receipts, "Credit notes": a.get_credit_notes}
    return dict(adapter=a.name, live=False,
                note="Simulated SAP feed from CSV/JSON files. A real S/4HANA adapter implements the same interface.",
                feeds=[dict(feed=k, records=len(fn())) for k, fn in feeds.items()])
