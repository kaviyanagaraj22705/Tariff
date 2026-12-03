"""Ingest announcements -> extract programmes -> match against SAP-backed records -> create de-duplicated alerts.

De-duplication:
  * an announcement is unique per (source, external_id); unchanged text (same hash) is skipped, no re-extraction;
  * an alert is unique per (announcement, programme, supplier); re-running never creates a second one and never
    resets a status a reviewer already set.
Nothing here contacts a supplier, creates a claim, or marks anything eligible.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.logging import get_logger
from backend.app.models import AnnouncementAlert, GovAnnouncement
from backend.app.services.announcements import sources
from backend.app.services.announcements.extractor import extract
from backend.app.services.announcements.matcher import match_programme
from backend.app.utils.audit import audit

log = get_logger(__name__)


def _ann_id(source: str, external_id: str) -> str:
    return "ANN-" + hashlib.sha1(f"{source}|{external_id}".encode()).hexdigest()[:10].upper()


def ingest(db: Session, rec: dict, force: bool = False) -> dict:
    """Store one announcement and (re)build its alerts. Returns a small outcome dict."""
    text = rec["text"].strip()
    h = hashlib.sha256((rec["title"] + "\n" + text).encode()).hexdigest()
    ann = db.scalar(select(GovAnnouncement).where(GovAnnouncement.source == rec["source"],
                                                  GovAnnouncement.external_id == rec["external_id"]))
    if ann and ann.content_hash == h and not force:
        return dict(ann_id=ann.ann_id, outcome="duplicate", alerts_created=0)
    outcome = "updated" if ann else "new"
    related, programmes, method = extract(rec["title"], text)
    if ann is None:
        ann = GovAnnouncement(ann_id=_ann_id(rec["source"], rec["external_id"]), source=rec["source"],
                              external_id=rec["external_id"])
        db.add(ann)
    ann.title, ann.url, ann.published_date, ann.text, ann.content_hash = rec["title"], rec["url"], rec.get("published_date"), text, h
    ann.is_refund_related, ann.programmes, ann.extraction_method = related, programmes, method
    db.flush()
    audit(db, "ANNOUNCEMENT_INGESTED", "GovAnnouncement", ann.ann_id,
          dict(source=ann.source, external_id=ann.external_id, outcome=outcome, programmes=len(programmes), method=method))
    created = 0
    for idx, prog in enumerate(programmes):
        for m in match_programme(db, prog):
            key = f"{ann.ann_id}|{idx}|{m['supplier_id']}"
            alert = db.scalar(select(AnnouncementAlert).where(AnnouncementAlert.dedupe_key == key))
            if alert is None:
                db.add(AnnouncementAlert(ann_id=ann.ann_id, programme_idx=idx, supplier_id=m["supplier_id"], dedupe_key=key,
                                         strength=m["strength"], match_basis=m["match_basis"],
                                         matched_records=m["matched_records"]))
                created += 1
            elif alert.status == "NEW":  # untouched by a reviewer: safe to refresh with the latest SAP data
                alert.strength, alert.match_basis, alert.matched_records = m["strength"], m["match_basis"], m["matched_records"]
    db.flush()
    return dict(ann_id=ann.ann_id, outcome=outcome, alerts_created=created)


def refresh(db: Session, live: bool = True, sample: bool = False, urls: list[str] | None = None,
            since: str | None = None, force: bool = False) -> dict:
    """Pull from official sources (and/or the labelled synthetic sample), ingest everything, report what happened."""
    records: list[dict] = []
    errors: list[str] = []
    if live:
        try:
            records += sources.fetch_federal_register(since=since)
        except sources.SourceError as exc:
            errors.append(str(exc))
    for u in urls or []:
        try:
            records.append(sources.fetch_official_url(u))
        except sources.SourceError as exc:
            errors.append(str(exc))
    if sample:
        records += sources.load_sample()
    tally = dict(fetched=len(records), new=0, updated=0, duplicate=0, alerts_created=0, refund_related=0)
    for rec in records:
        r = ingest(db, rec, force)
        tally[r["outcome"]] += 1
        tally["alerts_created"] += r["alerts_created"]
    tally["refund_related"] = sum(1 for a in db.scalars(select(GovAnnouncement)) if a.is_refund_related)
    return dict(**tally, errors=errors)


def review_alert(db: Session, alert_id: int, status: str, reviewer: str, note: str | None) -> AnnouncementAlert:
    from datetime import datetime, timezone
    if status not in {"RELEVANT", "DISMISSED", "NEEDS_INFO", "NEW"}:
        raise ValueError("status must be RELEVANT, DISMISSED, NEEDS_INFO or NEW")
    a = db.get(AnnouncementAlert, alert_id)
    if a is None:
        raise LookupError("alert not found")
    old = a.status
    a.status, a.reviewer, a.review_note = status, reviewer, note
    a.reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    audit(db, "ANNOUNCEMENT_ALERT_REVIEWED", "AnnouncementAlert", str(alert_id), dict(old=old, new=status, note=note), reviewer)
    return a
