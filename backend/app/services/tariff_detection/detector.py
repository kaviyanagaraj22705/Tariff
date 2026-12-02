"""Module 3 - tariff detection (pure functions; no DB, no AI).

Only an explicit, document-evidenced charge is ever treated as a confirmed tariff amount. Hidden surcharges,
DDP pricing and price increases are indicators for human review - never presented as confirmed tariffs.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from backend.app.core.config import settings

EXPLICIT = "EXPLICIT_TARIFF"
HIDDEN = "POSSIBLE_HIDDEN_TARIFF"
DDP = "DDP_REVIEW_REQUIRED"
ANOMALY = "PRICE_ANOMALY"
NONE = "NO_TARIFF_EVIDENCE"
REVIEW = "NEEDS_HUMAN_REVIEW"
PRIORITY = [EXPLICIT, REVIEW, HIDDEN, DDP, ANOMALY, NONE]

EXPLICIT_RX = re.compile(r"import tariff|customs duty|tariff surcharge|import duty|duty recovery|\btariff\b", re.I)
HIDDEN_RX = re.compile(r"special surcharge|surcharge|price adjustment|market adjustment|additional charge|"
                       r"supplementary charge|handling surcharge", re.I)
DDP_RX = re.compile(r"\bDDP\b|delivered duty paid", re.I)


@dataclass
class Learned:
    """Terms derived from reviewer corrections (see services/feedback/learned.py). Lower-case phrases."""
    explicit: set[str] = field(default_factory=set)
    hidden: set[str] = field(default_factory=set)
    exclude: set[str] = field(default_factory=set)
    aliases: dict[str, list[str]] = field(default_factory=dict)  # supplier_id -> raw names


def _has(terms: set[str], text: str) -> bool:
    t = text.lower()
    return any(x in t for x in terms)


@dataclass
class LineIn:
    invoice_no: str
    supplier_id: str
    invoice_date: date
    incoterm: str | None
    line_no: int
    line_type: str
    material_id: str | None
    description: str
    quantity: Decimal
    unit_price: Decimal
    line_amount: Decimal
    ref_line_no: int | None = None
    source: str = ""


@dataclass
class Detection:
    invoice_no: str
    line_no: int
    supplier_id: str
    material_id: str | None
    status: str
    method: str
    confidence: float
    evidence_source: str
    reason: str
    identified_amount: Decimal | None = None
    indicator_amount: Decimal | None = None
    related_line_no: int | None = None
    confirmed: bool = False
    details: dict = field(default_factory=dict)


def _pct(cur: Decimal, ref: Decimal) -> float:
    return float((cur - ref) / ref * 100) if ref else 0.0


def compute_price_anomalies(lines: list[LineIn], threshold_pct: float) -> dict[tuple[str, int], dict]:
    """Historical comparison per (supplier, material), chronologically.

    previous = last purchase price; baseline = median of earlier purchases NOT themselves flagged
    (so an elevated price level doesn't become its own baseline). Flag if increase vs previous OR vs
    baseline >= threshold. Needs at least one earlier purchase.
    """
    res: dict[tuple[str, int], dict] = {}
    hist: dict[tuple[str, str], list[tuple[Decimal, bool]]] = {}
    mat_lines = sorted((l for l in lines if l.line_type == "MATERIAL" and l.material_id),
                       key=lambda l: (l.invoice_date, l.invoice_no, l.line_no))
    for l in mat_lines:
        key = (l.supplier_id, l.material_id)  # type: ignore[arg-type]
        h = hist.setdefault(key, [])
        info = dict(previous_price=None, baseline_price=None, diff=None, pct_vs_previous=None,
                    pct_vs_baseline=None, flagged=False)
        if h:
            prev = h[-1][0]
            clean = [p for p, fl in h if not fl] or [p for p, _ in h]
            base = Decimal(str(statistics.median(clean))).quantize(Decimal("0.01"))
            pp, pb = _pct(l.unit_price, prev), _pct(l.unit_price, base)
            info.update(previous_price=prev, baseline_price=base, diff=l.unit_price - prev,
                        pct_vs_previous=round(pp, 2), pct_vs_baseline=round(pb, 2),
                        flagged=max(pp, pb) >= threshold_pct)
        h.append((l.unit_price, info["flagged"]))
        res[(l.invoice_no, l.line_no)] = info
    return res


def detect(lines: list[LineIn], ddp_suppliers: set[str] | None = None,
           threshold_pct: float | None = None, learned: Learned | None = None) -> list[Detection]:
    learned = learned or Learned()
    thr = settings.price_anomaly_threshold_pct if threshold_pct is None else threshold_pct
    ddp_suppliers = ddp_suppliers or set()
    anomalies = compute_price_anomalies(lines, thr)
    inv_ddp: dict[str, bool] = {}
    for l in lines:
        if l.incoterm and l.incoterm.upper() == "DDP" or DDP_RX.search(l.description):
            inv_ddp[l.invoice_no] = True
    out: list[Detection] = []

    for l in lines:
        src = l.source or f"invoice {l.invoice_no} line {l.line_no}"
        is_ddp = inv_ddp.get(l.invoice_no, False) or l.supplier_id in ddp_suppliers
        base = dict(invoice_no=l.invoice_no, line_no=l.line_no, supplier_id=l.supplier_id,
                    material_id=l.material_id, evidence_source=src)
        found = False

        if l.line_type == "CHARGE":
            excluded = _has(learned.exclude, l.description)
            by_rule = not excluded and not EXPLICIT_RX.search(l.description) and _has(learned.explicit, l.description)
            if excluded:
                pass  # reviewer-confirmed non-tariff charge: falls through to NO_TARIFF_EVIDENCE
            elif EXPLICIT_RX.search(l.description) or by_rule:
                found = True
                linked = l.ref_line_no is not None
                if is_ddp:
                    out.append(Detection(**base, status=REVIEW, method="EXPLICIT+DDP_CONFLICT" + ("+LEARNED_TERM" if by_rule else ""), confidence=0.5,
                                         identified_amount=l.line_amount, related_line_no=l.ref_line_no,
                                         reason="Explicit tariff charge on a DDP transaction: duties should already "
                                                "be included in the price - possible double charge."))
                else:
                    out.append(Detection(**base, status=EXPLICIT, method="EXPLICIT_TERM" + ("+LEARNED_TERM" if by_rule else ""),
                                         confidence=0.95 if linked else 0.85, identified_amount=l.line_amount,
                                         related_line_no=l.ref_line_no, confirmed=True,
                                         reason=f"Invoice line text '{l.description}' names a tariff/customs duty "
                                                "charge with an explicit amount."))
            elif not excluded and (HIDDEN_RX.search(l.description) or _has(learned.hidden, l.description)):
                found = True
                lh = not HIDDEN_RX.search(l.description)
                out.append(Detection(**base, status=HIDDEN, method="HIDDEN_SURCHARGE" + ("+LEARNED_TERM" if lh else ""), confidence=0.6,
                                     identified_amount=l.line_amount, related_line_no=l.ref_line_no,
                                     reason=f"Surcharge/adjustment line '{l.description}' does not mention tariffs; "
                                            "it may embed an import duty. Unconfirmed - needs review."))
        else:  # MATERIAL line
            if is_ddp:
                found = True
                an = anomalies.get((l.invoice_no, l.line_no), {})
                conf = 0.55 if an.get("flagged") else 0.4
                out.append(Detection(**base, status=DDP, method="DDP_TERMS", confidence=conf,
                                     details=dict(incoterm="DDP", price_anomaly_cooccurs=bool(an.get("flagged"))),
                                     reason="DDP / Delivered Duty Paid terms: import duties may be embedded in the "
                                            "price. Not every DDP transaction contains a recoverable tariff."
                                            + (" A price increase co-occurs." if an.get("flagged") else "")))
            an = anomalies.get((l.invoice_no, l.line_no))
            if an and an["flagged"]:
                found = True
                pct = max(an["pct_vs_previous"], an["pct_vs_baseline"])
                out.append(Detection(
                    **base, status=ANOMALY, method="PRICE_HISTORY",
                    confidence=round(min(0.7, 0.3 + pct / 50), 2),
                    indicator_amount=(l.unit_price - an["baseline_price"]) * l.quantity,
                    details={k: (str(v) if isinstance(v, Decimal) else v) for k, v in an.items()},
                    reason=f"Unit price {l.unit_price} vs previous {an['previous_price']} and baseline "
                           f"{an['baseline_price']} (+{pct:.1f}%). A price rise is only a potential tariff indicator, "
                           "not proof; the indicator amount is NOT a tariff amount."))
        if not found:
            out.append(Detection(**base, status=NONE, method="NONE", confidence=0.7,
                                 reason="No explicit tariff term, surcharge, DDP term or price anomaly found."))
    return out


def line_summary(dets: list[Detection]) -> dict[tuple[str, int], str]:
    """Consolidated status per line using PRIORITY."""
    best: dict[tuple[str, int], str] = {}
    for d in dets:
        k = (d.invoice_no, d.line_no)
        if k not in best or PRIORITY.index(d.status) < PRIORITY.index(best[k]):
            best[k] = d.status
    return best
