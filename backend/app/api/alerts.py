"""Alerts: things that need attention now, derived live from database state (nothing stored, nothing hard-coded).

Rules (all read-only):
  * Claim waiting for approval                         (Pending Review)
  * Approved claim not yet sent                        (Approved / Ready to Send)
  * Supplier silent after claim sent                   (Sent for >= `silent_days` days, no response)
  * Refund-filing window closing / passed              (notice date + `window_days`; the window is an ASSUMPTION
                                                        the user sets, it is not read from any contract)
  * Price anomaly / hidden surcharge newly flagged     (tariff detections that are indicators, not confirmed)
  * Claim blocked from calculation                     (Draft with blocking reasons)
  * Ambiguous or unmatched refund line                 (match needs a human)
  * Credit outstanding on approved claim
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database import session as dbs
from backend.app.models import AnnouncementAlert, GovAnnouncement, Claim, RecoveryLedger, RefundMatch, RefundNotification, Supplier, SupplierResponse, TariffDetection

router = APIRouter()

SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
SENT_STATES = {"Sent (Simulated)", "Supplier Responded", "Partially Credited", "Disputed"}


def _days(since: datetime | None, today: date) -> int:
    return max(0, (today - since.date()).days) if since else 0


@router.get("/alerts")
def alerts(window_days: int = 90, silent_days: int = 14, db: Session = Depends(dbs.get_db)) -> dict:
    today = date.today()
    out: list[dict] = []

    def add(sev: str, kind: str, title: str, detail: str, ref: str | None = None, amount: float | None = None,
            page: str | None = None) -> None:
        out.append(dict(severity=sev, kind=kind, title=title, detail=detail, ref=ref, amount=amount, page=page))

    claims = db.scalars(select(Claim).order_by(Claim.claim_id)).all()
    leds = {l.claim_id: l for l in db.scalars(select(RecoveryLedger))}
    responded = {r for (r,) in db.execute(select(SupplierResponse.claim_id).distinct()).all()}
    matches = {m.match_id: m for m in db.scalars(select(RefundMatch))}
    notices = {n.notice_id: n for n in db.scalars(select(RefundNotification))}

    for c in claims:
        amt = float(c.estimated_amount) if c.estimated_amount else None
        age = _days(c.updated_at, today)
        if c.status == "Pending Review":
            add("medium", "AWAITING_APPROVAL", f"{c.claim_id} is waiting for approval",
                f"Calculated and ready for a reviewer. In this state for {age} day(s).", c.claim_id, amt, "Claim review")
        elif c.status in ("Approved", "Ready to Send"):
            add("medium", "NOT_SENT", f"{c.claim_id} is approved but not sent",
                f"Status: {c.status}. Mark as sent (simulated) in the ledger.", c.claim_id,
                float(c.approved_amount) if c.approved_amount else amt, "Recovery ledger")
        elif c.status == "Draft" and c.blocking_reasons:
            add("low", "BLOCKED", f"{c.claim_id} cannot be calculated",
                "; ".join(str(r) for r in c.blocking_reasons[:2]), c.claim_id, None, "Claim review")
        if c.status in SENT_STATES and c.claim_id not in responded and _days(c.updated_at, today) >= silent_days:
            add("high", "SUPPLIER_SILENT", f"{c.claim_id}: no supplier reply for {age} days",
                f"Sent but unanswered for {silent_days}+ days. Send a follow-up.", c.claim_id,
                float(c.approved_amount) if c.approved_amount else amt, "Recovery ledger")
        led = leds.get(c.claim_id)
        if led and c.status in ("Partially Credited", "Disputed", "Supplier Responded") and led.outstanding_amount > 0:
            add("medium", "CREDIT_OUTSTANDING", f"{c.claim_id}: credit still outstanding",
                f"{float(led.outstanding_amount):,.2f} approved but not yet credited.", c.claim_id,
                float(led.outstanding_amount), "Recovery ledger")
        # filing window (assumption, user-set): only for claims that are not yet sent or finished
        m = matches.get(c.match_id)
        n = notices.get(m.notice_id) if m else None
        if n and n.notice_date and c.status in ("Draft", "Pending Review", "Approved", "Ready to Send"):
            left = window_days - (today - n.notice_date).days
            if left < 0:
                add("high", "WINDOW_PASSED", f"{c.claim_id}: {window_days}-day window passed {-left} days ago",
                    f"Refund notice dated {n.notice_date}. The window is an assumption you can change; check the contract.",
                    c.claim_id, amt, "Claim review")
            elif left <= 14:
                add("high", "WINDOW_CLOSING", f"{c.claim_id}: window closes in {left} days",
                    f"Refund notice dated {n.notice_date}.", c.claim_id, amt, "Claim review")

    names = {x.supplier_id: x.name for x in db.scalars(select(Supplier))}
    label = {"POSSIBLE_HIDDEN_TARIFF": "possible hidden surcharge", "PRICE_ANOMALY": "unexplained price rise",
             "DDP_REVIEW_REQUIRED": "DDP pricing to review"}
    groups: dict[tuple, dict] = {}
    for d in db.scalars(select(TariffDetection).where(TariffDetection.status.in_(list(label))).order_by(
            TariffDetection.invoice_no, TariffDetection.line_no)):
        g = groups.setdefault((d.supplier_id, d.status), dict(lines=set(), invoices=set(), reason=d.reason or ""))
        g["lines"].add((d.invoice_no, d.related_line_no or d.line_no))
        g["invoices"].add(d.invoice_no)
    for (sup, status), g in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        n, inv = len(g["lines"]), len(g["invoices"])
        add("medium", "NEW_INDICATOR", f"{names.get(sup, sup)}: {n} line(s) with {label[status]}",
            f"Across {inv} invoice(s). Indicator only, not a confirmed tariff. Example: {g['reason'][:140]}",
            sup, None, "Tariff detection")

    ann_titles = {a.ann_id: a for a in db.scalars(select(GovAnnouncement))}
    open_by_ann: dict[str, int] = {}
    for al in db.scalars(select(AnnouncementAlert).where(AnnouncementAlert.status == "NEW")):
        open_by_ann[al.ann_id] = open_by_ann.get(al.ann_id, 0) + 1
    for ann_id, n in open_by_ann.items():
        a = ann_titles[ann_id]
        add("medium", "GOV_ANNOUNCEMENT", f"{n} supplier(s) possibly affected: {a.title[:90]}",
            f"From {a.source.replace('_', ' ').title()}. Potential relevance only, not an eligibility decision.",
            a.external_id, None, "Government announcements")

    for mt in matches.values():
        if mt.status in ("AMBIGUOUS", "NO_MATCH", "POSSIBLE") and not mt.reviewer_corrected:
            add("medium", "MATCH_REVIEW", f"Refund line {mt.notice_id}#{mt.item_index} needs a human match",
                f"Match status {mt.status}. Correct it on the Refund matching page.", mt.notice_id,
                float(mt.refund_amount) if mt.refund_amount else None, "Refund matching")

    out.sort(key=lambda a: (SEV_ORDER[a["severity"]], a["kind"], a["ref"] or ""))
    counts = {s: sum(1 for a in out if a["severity"] == s) for s in SEV_ORDER}
    return dict(as_of=today.isoformat(), window_days=window_days, silent_days=silent_days, counts=counts, alerts=out)
