"""Module 6 - deterministic recovery calculation. RULES CALCULATE, AI EXPLAINS.

No LLM is imported or called here. Every input and intermediate value is recorded in `steps`.

    eligible_qty      = min(invoice qty, refund-notice qty, goods-receipt qty)
    allocated_refund  = refund amount x eligible_qty / notice qty
    tariff_eligible   = confirmed tariff x eligible_qty / invoice qty          (if tariff confirmed)
    refund_base       = min(allocated_refund, tariff_eligible)                 (never exceeds tariff passed on)
    entitlement       = refund_base x contractual %                            (% only if explicit in contract)
    potential         = max(0, entitlement - previous tariff credits - offsets)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from backend.app.core.config import settings
from backend.app.utils.normalize import parse_date

D = Decimal
CENT = D("0.01")

CALCULATED = "CALCULATED"
PENDING = "CALCULATED_PENDING_REVIEW"
EXCLUDED = "NOT_ELIGIBLE_EXCLUDED"
COND_UNMET = "CONDITION_NOT_MET"
NO_ENTITLEMENT = "NO_ENTITLEMENT_FOUND"
UNKNOWN = "ENTITLEMENT_UNKNOWN"
UNMATCHED = "MATCH_UNRESOLVED"
MISSING = "MISSING_DATA"
NOTHING = "NOTHING_OUTSTANDING"
CALCULATED_STATUSES = {CALCULATED, PENDING, NOTHING}


def q2(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def money(x: Decimal | None) -> str:
    return "n/a" if x is None else f"{x:,.2f}"


@dataclass
class ClauseIn:
    clause_pk: int | None
    contract_id: str
    category: str
    refund_pct: Decimal | None
    confidence: float
    effective_from: date | None
    conditions: list[str] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)
    quote: str = ""
    section_ref: str | None = None
    page_number: int | None = None


@dataclass
class CalcInput:
    match_accepted: bool
    clause: ClauseIn | None
    refund_amount: Decimal | None
    invoice_qty: Decimal | None
    notice_qty: Decimal | None = None
    gr_qty: Decimal | None = None
    confirmed_tariff: Decimal | None = None   # explicit tariff charged on the matched line (None = unknown)
    prior_credits: list[tuple[str, Decimal]] = field(default_factory=list)  # (credit_note_no, amount)
    offsets: Decimal = D("0")
    invoice_paid: bool | None = None
    gr_date: date | None = None
    material_category: str | None = None
    sources: dict[str, str] = field(default_factory=dict)


@dataclass
class CalcResult:
    status: str
    steps: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    inputs: dict = field(default_factory=dict)
    original_tariff_amount: Decimal | None = None
    supplier_refund_amount: Decimal | None = None
    eligible_qty: Decimal | None = None
    refund_base: Decimal | None = None
    eligible_pct: Decimal | None = None
    entitlement_amount: Decimal | None = None
    previous_credit: Decimal = D("0")
    offsets: Decimal = D("0")
    potential_recovery: Decimal | None = None
    formula: str = ""
    credit_note_nos: list[str] = field(default_factory=list)

    @property
    def calculated(self) -> bool:
        return self.status in CALCULATED_STATUSES


def select_clause(clauses: list[ClauseIn], on_date: date | None) -> ClauseIn | None:
    """Latest-effective applicable clause (an amendment effective on/before the invoice date supersedes the base)."""
    rel = {"EXPLICIT_REFUND_SHARING", "CONDITIONAL_REFUND_SHARING", "PRICE_ADJUSTMENT", "AMBIGUOUS",
           "CONTRACT_AMENDMENT_REQUIRED"}
    app = [c for c in clauses if c.category in rel and (c.effective_from is None or on_date is None
                                                        or c.effective_from <= on_date)]
    if app:
        return sorted(app, key=lambda c: (c.effective_from or date.min, c.confidence))[-1]
    for c in clauses:
        if c.category == "NO_REFUND_SHARING_FOUND":
            return c
    return None


def dedupe_credits(credits: list[tuple[str, Decimal]]) -> list[tuple[str, Decimal]]:
    """Each credit-note number counts once, no matter how often it appears."""
    seen, out = set(), []
    for no, amt in credits:
        if no not in seen:
            seen.add(no)
            out.append((no, amt))
    return out


def _evaluate_conditions(inp: CalcInput, res: CalcResult) -> str | None:
    """Return a terminal status if a condition/exclusion blocks the claim; else None."""
    cl = inp.clause
    assert cl is not None
    for ex in cl.exclusions:
        if re.search(r"spare parts", ex, re.I):
            if inp.material_category == "SPARE_PARTS":
                res.warnings.append(f"Excluded by clause: '{ex}' (material category is SPARE_PARTS)")
                return EXCLUDED
        else:
            res.warnings.append(f"Exclusion could not be evaluated automatically: '{ex}'")
            res.status = PENDING
    for cond in cl.conditions:
        if re.search(r"paid the related invoice in full", cond, re.I):
            if inp.invoice_paid is False:
                res.warnings.append(f"Condition not met: '{cond}' (invoice is not paid in full)")
                return COND_UNMET
            if inp.invoice_paid is None:
                res.warnings.append(f"Condition unverified (payment status unknown): '{cond}'")
                res.status = PENDING
        elif m := re.search(r"shipped on or after (\d{1,2} \w+ \d{4})", cond, re.I):
            d0 = parse_date(m.group(1))
            if inp.gr_date is None or d0 is None:
                res.warnings.append(f"Condition unverified (no shipment/receipt date): '{cond}'")
                res.status = PENDING
            elif inp.gr_date < d0:
                res.warnings.append(f"Condition not met: '{cond}' (receipt {inp.gr_date})")
                return COND_UNMET
            else:
                res.warnings.append("Shipment date approximated by goods-receipt date; confirm at review")
        else:
            res.warnings.append(f"Condition could not be evaluated automatically: '{cond}'")
            res.status = PENDING
    return None


def calculate(inp: CalcInput) -> CalcResult:
    res = CalcResult(status=CALCULATED)
    res.inputs = dict(
        refund_amount=str(inp.refund_amount), invoice_qty=str(inp.invoice_qty), notice_qty=str(inp.notice_qty),
        gr_qty=str(inp.gr_qty), confirmed_tariff=str(inp.confirmed_tariff), offsets=str(inp.offsets),
        clause_pct=str(inp.clause.refund_pct) if inp.clause else None,
        clause_contract=inp.clause.contract_id if inp.clause else None)

    def step(label: str, formula: str, value, src: str = "") -> None:
        res.steps.append(dict(label=label, formula=formula, value=None if value is None else str(value), source=src))

    # ---------- gates (nothing is computed when entitlement is not established)
    if not inp.match_accepted:
        res.status = UNMATCHED
        res.warnings.append("Refund is not matched to a PO/invoice line with sufficient confidence (or the match "
                            "needs reviewer confirmation). No recovery calculated.")
        return res
    cl = inp.clause
    if cl is None:
        res.status = UNKNOWN
        res.warnings.append("No analysed contract clause available for this supplier/date. Entitlement unknown.")
        return res
    if cl.category == "NO_REFUND_SHARING_FOUND":
        res.status = NO_ENTITLEMENT
        res.warnings.append("Contract contains no refund-sharing clause. Missing clause is not an entitlement; "
                            "escalate to Procurement/Legal.")
        return res
    if cl.category not in ("EXPLICIT_REFUND_SHARING", "CONDITIONAL_REFUND_SHARING") or cl.refund_pct is None:
        res.status = UNKNOWN
        res.warnings.append(f"Clause category {cl.category} states no explicit refund-sharing percentage. "
                            "Entitlement unknown; no percentage is assumed.")
        return res
    if cl.confidence < settings.review_confidence_threshold:
        res.status = UNKNOWN
        res.warnings.append(f"Clause confidence {cl.confidence:.2f} below threshold; human review required first.")
        return res
    miss = [n for n, v in (("refund_amount", inp.refund_amount), ("invoice_qty", inp.invoice_qty)) if v is None]
    if miss:
        res.status = MISSING
        res.warnings.append("Missing required inputs: " + ", ".join(miss))
        return res
    assert inp.refund_amount is not None and inp.invoice_qty is not None
    if inp.refund_amount <= 0 or inp.invoice_qty <= 0 or (inp.notice_qty is not None and inp.notice_qty <= 0):
        res.status = MISSING
        res.warnings.append("Invalid (non-positive) refund amount or quantity.")
        return res

    blocked = _evaluate_conditions(inp, res)
    if blocked:
        res.status = blocked
        return res

    # ---------- calculation
    res.supplier_refund_amount = inp.refund_amount
    step("Supplier refund per notice", f"{money(inp.refund_amount)}", inp.refund_amount, inp.sources.get("refund", ""))
    qtys = [q for q in (inp.invoice_qty, inp.notice_qty, inp.gr_qty) if q is not None]
    eq = min(qtys)
    res.eligible_qty = eq
    step("Eligible quantity", f"min({', '.join(str(q) for q in qtys)}) = {eq}", eq, inp.sources.get("qty", ""))
    if inp.notice_qty is None:
        res.warnings.append("Refund notice states no quantity; full refund amount allocated to this line.")
        allocated = inp.refund_amount
    else:
        allocated = q2(inp.refund_amount * eq / inp.notice_qty)
        if eq < inp.notice_qty:
            res.warnings.append(f"Refund covers {inp.notice_qty} units but only {eq} are eligible on this line.")
    step("Allocated supplier refund", f"{money(inp.refund_amount)} x {eq} / {inp.notice_qty or eq} = {money(allocated)}",
         allocated)

    if inp.confirmed_tariff is not None:
        res.original_tariff_amount = inp.confirmed_tariff
        tariff_elig = q2(inp.confirmed_tariff * eq / inp.invoice_qty)
        step("Tariff passed to buyer (eligible qty)",
             f"{money(inp.confirmed_tariff)} x {eq} / {inp.invoice_qty} = {money(tariff_elig)}", tariff_elig,
             inp.sources.get("tariff", ""))
        base = min(allocated, tariff_elig)
        if allocated > tariff_elig:
            res.warnings.append("Supplier refund exceeds the tariff passed to the buyer; capped at the tariff charged.")
        step("Refund base (cannot exceed tariff charged)", f"min({money(allocated)}, {money(tariff_elig)}) = {money(base)}", base)
    else:
        base = allocated
        step("Refund base", f"{money(allocated)} (no confirmed tariff charge to cap against)", base)
        res.warnings.append("Tariff pass-through to buyer is NOT confirmed by an explicit invoice charge (assumption).")
        res.status = PENDING if res.status == CALCULATED else res.status
    res.refund_base = base

    pct = cl.refund_pct
    res.eligible_pct = pct
    ent = q2(base * pct / D(100))
    res.entitlement_amount = ent
    step("Contractual entitlement", f"{money(base)} x {pct}% = {money(ent)}", ent,
         f"{cl.contract_id} cl.{cl.section_ref} p.{cl.page_number}")

    credits = dedupe_credits(inp.prior_credits)
    prior = sum((a for _, a in credits), D("0"))
    res.previous_credit, res.credit_note_nos = prior, [n for n, _ in credits]
    res.offsets = inp.offsets
    step("Previously credited (tariff-related, de-duplicated)",
         " + ".join(f"{money(a)} [{n}]" for n, a in credits) or "0.00", prior, inp.sources.get("credits", ""))
    step("Offsets", money(inp.offsets), inp.offsets)
    raw = ent - prior - inp.offsets
    pot = max(D("0"), q2(raw))
    if raw < 0:
        res.warnings.append(f"Credits/offsets exceed entitlement by {money(-raw)}: possible over-credit, review.")
    res.potential_recovery = pot
    step("Remaining potential recovery",
         f"{money(ent)} - {money(prior)} - {money(inp.offsets)} = {money(pot)}", pot)
    res.formula = (f"{money(base)} x {pct}% = {money(ent)}; "
                   f"{money(ent)} - {money(prior)} - {money(inp.offsets)} = {money(pot)}")
    if pot == 0:
        res.status = NOTHING
    return res
