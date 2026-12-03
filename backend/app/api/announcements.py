"""US government announcement monitoring endpoints (read + review; refresh pulls only from official hosts)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.api.routes import _row
from backend.app.database import session as dbs
from backend.app.models import AnnouncementAlert, GovAnnouncement, Supplier
from backend.app.services.announcements import service

router = APIRouter()


class RefreshBody(BaseModel):
    live: bool = True
    sample: bool = False
    urls: list[str] = Field(default_factory=list, description="Official CBP/Federal Register URLs to ingest")
    since: str | None = Field(None, description="YYYY-MM-DD: only Federal Register documents published on/after")
    force: bool = Field(False, description="Re-extract and re-match announcements already stored (e.g. after a rules update)")


class ReviewBody(BaseModel):
    status: str
    reviewer: str = Field(min_length=1)
    note: str | None = None


@router.post("/announcements/refresh")
def refresh(body: RefreshBody, db: Session = Depends(dbs.get_db)) -> dict:
    return service.refresh(db, live=body.live, sample=body.sample, urls=body.urls, since=body.since, force=body.force)


@router.get("/announcements")
def announcements(refund_only: bool = True, db: Session = Depends(dbs.get_db)) -> list[dict]:
    q = select(GovAnnouncement).order_by(GovAnnouncement.published_date.desc().nullslast(), GovAnnouncement.ann_id)
    if refund_only:
        q = q.where(GovAnnouncement.is_refund_related.is_(True))
    counts = dict(db.execute(select(AnnouncementAlert.ann_id, func.count()).group_by(AnnouncementAlert.ann_id)).all())
    return [{**_row(a, {"text"}), "alert_count": counts.get(a.ann_id, 0)} for a in db.scalars(q)]


@router.get("/announcements/alerts")
def announcement_alerts(status: str | None = None, db: Session = Depends(dbs.get_db)) -> list[dict]:
    q = select(AnnouncementAlert).order_by(AnnouncementAlert.status, AnnouncementAlert.strength.desc(), AnnouncementAlert.alert_id)
    if status:
        q = q.where(AnnouncementAlert.status == status)
    anns = {a.ann_id: a for a in db.scalars(select(GovAnnouncement))}
    names = {s.supplier_id: s.name for s in db.scalars(select(Supplier))}
    out = []
    for al in db.scalars(q):
        a = anns[al.ann_id]
        prog = a.programmes[al.programme_idx] if al.programme_idx < len(a.programmes) else {}
        out.append({**_row(al), "supplier_name": names.get(al.supplier_id, al.supplier_id),
                    "announcement": dict(ann_id=a.ann_id, source=a.source, external_id=a.external_id, title=a.title, url=a.url,
                                         published_date=a.published_date.isoformat() if a.published_date else None,
                                         extraction_method=a.extraction_method),
                    "programme": prog})
    return out


@router.post("/announcements/alerts/{alert_id}/review")
def review(alert_id: int, body: ReviewBody, db: Session = Depends(dbs.get_db)) -> dict:
    try:
        return _row(service.review_alert(db, alert_id, body.status, body.reviewer.strip(), body.note))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
