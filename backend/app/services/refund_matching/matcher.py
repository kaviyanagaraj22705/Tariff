"""Module 5 - match a refund-notice item to a PO / invoice line (pure scoring, fully explained).

Score (max 100):  invoice ref 35 | PO ref 30 | material 20 | period 5 | amount consistency 10 (5 if unverifiable)
Penalties: PO given but different (-15), refund qty > invoiced qty (-10).
Statuses: EXACT (>=90 with invoice ref match, no conflicts) | STRONG (>=60) | POSSIBLE (>=40) |
          AMBIGUOUS (near-tie or weak evidence) | NO_MATCH.  Only EXACT/STRONG are auto-accepted.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from backend.app.utils.normalize import canon_ref

EXACT, STRONG, POSSIBLE, AMBIGUOUS, NO_MATCH = "EXACT", "STRONG", "POSSIBLE", "AMBIGUOUS", "NO_MATCH"
AUTO_ACCEPT = {EXACT, STRONG}


@dataclass
class Candidate:
    supplier_id: str
    invoice_no: str
    po_number: str
    line_no: int
    material_id: str
    quantity: Decimal
    invoice_date: date
    confirmed_tariff: Decimal | None = None  # explicit tariff charged against this line (None = unknown)


@dataclass
class ItemIn:
    invoice_no_raw: str | None = None
    po_number: str | None = None
    material_id: str | None = None
    quantity: Decimal | None = None
    refund_amount: Decimal | None = None


@dataclass
class MatchResult:
    status: str
    score: float
    chosen: Candidate | None
    rationale: list[str] = field(default_factory=list)
    alternatives: list[dict] = field(default_factory=list)

    @property
    def accepted(self) -> bool:
        return self.status in AUTO_ACCEPT


def score_candidate(c: Candidate, item: ItemIn, notice_date: date | None,
                    period: tuple[date | None, date | None]) -> tuple[float, list[str], bool]:
    """-> (score, reasons, invoice_ref_matched)."""
    s, why = 0.0, []
    inv_hit = bool(item.invoice_no_raw) and canon_ref(item.invoice_no_raw) == canon_ref(c.invoice_no)
    if item.invoice_no_raw:
        if inv_hit:
            s += 35
            why.append(f"Invoice reference '{item.invoice_no_raw}' matches {c.invoice_no} after normalisation (+35)")
        else:
            why.append(f"Invoice reference '{item.invoice_no_raw}' does not match {c.invoice_no}")
    if item.po_number:
        if item.po_number == c.po_number:
            s += 30
            why.append(f"PO {item.po_number} matches (+30)")
        else:
            s -= 15
            why.append(f"PO {item.po_number} conflicts with {c.po_number} (-15)")
    if item.material_id:
        if item.material_id == c.material_id:
            s += 20
            why.append(f"Material {c.material_id} matches (+20)")
    ps, pe = period
    if ps and pe:
        if ps <= c.invoice_date <= pe:
            s += 5
            why.append(f"Invoice date {c.invoice_date} inside refund period {ps}..{pe} (+5)")
        else:
            why.append(f"Invoice date {c.invoice_date} outside refund period {ps}..{pe}")
    elif notice_date and c.invoice_date <= notice_date:
        s += 5
        why.append("Invoice precedes the notice date (+5)")
    if item.refund_amount is not None:
        if c.confirmed_tariff is None:
            s += 5
            why.append("No explicit tariff amount on invoice to verify refund against (+5)")
        elif item.refund_amount <= c.confirmed_tariff:
            s += 10
            why.append(f"Refund {item.refund_amount} <= tariff charged {c.confirmed_tariff} (+10)")
        else:
            why.append(f"Refund {item.refund_amount} exceeds tariff charged {c.confirmed_tariff}")
    if item.quantity is not None and item.quantity > c.quantity:
        s -= 10
        why.append(f"Refund quantity {item.quantity} exceeds invoiced quantity {c.quantity} (-10)")
    return s, why, inv_hit


def match_item(item: ItemIn, candidates: list[Candidate], notice_date: date | None = None,
               period: tuple[date | None, date | None] = (None, None)) -> MatchResult:
    pool = [c for c in candidates if not item.material_id or c.material_id == item.material_id]
    if not pool:
        return MatchResult(NO_MATCH, 0.0, None, ["No invoice line for this supplier matches the stated material"])
    scored = []
    for c in pool:
        sc, why, hit = score_candidate(c, item, notice_date, period)
        scored.append((sc, c, why, hit))
    scored.sort(key=lambda t: (-t[0], t[1].invoice_date, t[1].invoice_no))
    top_s, top_c, top_why, top_hit = scored[0]
    alts = [dict(invoice_no=c.invoice_no, line_no=c.line_no, po_number=c.po_number, score=round(sc, 1))
            for sc, c, _, _ in scored[1:4]]
    rationale = list(top_why)
    second = scored[1][0] if len(scored) > 1 else None

    if top_s < 20:
        return MatchResult(NO_MATCH, round(top_s, 1), None,
                           ["Insufficient matching evidence (best score %.0f)" % top_s], alts)
    if second is not None and top_s - second < 10:
        rationale.append(f"{sum(1 for t in scored if top_s - t[0] < 10)} candidate lines score within 10 points: "
                         "ambiguous, reviewer must choose")
        return MatchResult(AMBIGUOUS, round(top_s, 1), top_c, rationale, alts)
    conflict = any("conflicts" in w or "exceeds" in w for w in top_why)
    if top_s >= 90 and top_hit and not conflict:
        status = EXACT
    elif top_s >= 60 and not conflict:
        status = STRONG
    elif top_s >= 40:
        status = POSSIBLE
    else:
        status = AMBIGUOUS
        rationale.append("Weak evidence for a single candidate")
    if conflict and status in (EXACT, STRONG):
        status = POSSIBLE
        rationale.append("Conflicting evidence: downgraded to POSSIBLE")
    return MatchResult(status, round(top_s, 1), top_c, rationale, alts)
