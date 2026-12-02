"""Module 4 - contract clause analysis.

Hard rules enforced in code (not left to a model):
  * the quote is always verbatim text from the PDF (verified);
  * refund_pct is parsed from the quote itself, only if explicitly written - never inferred;
  * a missing clause is reported as NO_REFUND_SHARING_FOUND, never as an entitlement;
  * ambiguous / low-confidence clauses carry a HUMAN_REVIEW_REQUIRED recommendation;
  * interpretations are automated readings, not legal decisions.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.core.logging import get_logger
from backend.app.services.ai.llm_client import llm
from backend.app.services.document_extraction.pdf_reader import read_pdf
from backend.app.utils.normalize import extract_pct, parse_date, squash

log = get_logger(__name__)

CATEGORIES = {"EXPLICIT_REFUND_SHARING", "CONDITIONAL_REFUND_SHARING", "PRICE_ADJUSTMENT",
              "NO_REFUND_SHARING_FOUND", "AMBIGUOUS", "CONTRACT_AMENDMENT_REQUIRED", "DDP_TERMS"}
REFUND_CATS = {"EXPLICIT_REFUND_SHARING", "CONDITIONAL_REFUND_SHARING"}
DISCLAIMER = "Automated reading of the clause - not a legal determination."

_SEC_START = re.compile(r"^(\d{1,2}\.\d{1,2})\s+([A-Z][A-Za-z ()/&-]{2,60}?)\.\s*(.*)$")
_REFUND_KW = re.compile(r"refund|rebate|reimburs|benefit from a reduction", re.I)
_DUTY_KW = re.compile(r"\bduty\b|\bduties\b|tariff|customs|import levies|import levy", re.I)
_COND_KW = re.compile(r"provided that|subject to|only if|only where|except|exclud", re.I)


class ClauseResult(BaseModel):
    supplier_name: str
    supplier_id: str
    contract_id: str
    quote: str
    section_ref: str | None = None
    page_number: int | None = None
    category: str
    refund_pct: Decimal | None = None
    conditions: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    effective_from: date | None = None
    confidence: float
    interpretation: str
    review_recommendation: str
    extraction_method: str = "rules"


def split_sections(pages: list[str]) -> list[dict]:
    """Return [{section, title, text, page}] with line-wrap whitespace collapsed (wording unchanged)."""
    secs: list[dict] = []
    for pno, text in enumerate(pages, start=1):
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            m = _SEC_START.match(line)
            if m:
                secs.append(dict(section=m.group(1), title=m.group(2), text=m.group(3), page=pno))
            elif secs and secs[-1]["page"] <= pno:
                secs[-1]["text"] += " " + line
    for s in secs:
        s["text"] = squash(s["text"])
    return secs


def _conditions(text: str) -> tuple[list[str], list[str]]:
    conds, excl = [], []
    for sent in re.split(r"(?<=[.])\s+", text):
        if re.search(r"exclud", sent, re.I):
            excl.append(sent.strip())
    if m := re.search(r"provided that (.+?)(?:\.\s|\.$)", text, re.I):
        conds.append("provided that " + m.group(1).strip())
    if m := re.search(r"(shipped on or after \d{1,2} \w+ \d{4})", text, re.I):
        conds.append(m.group(1))
    return conds, excl


def classify_section(text: str) -> tuple[str, float, Decimal | None, str] | None:
    """-> (category, confidence, pct, interpretation) or None if the section is irrelevant."""
    low = text.lower()
    if "delivered duty paid" in low or re.search(r"\bddp\b", low):
        return ("DDP_TERMS", 0.9, None,
                "Goods are supplied DDP: import duties are embedded in the delivered price. This is NOT a "
                "refund-sharing term; any duty refund entitlement is not established by this clause.")
    has_duty, has_refund = bool(_DUTY_KW.search(text)), bool(_REFUND_KW.search(text))
    if has_duty and has_refund:
        pct = extract_pct(text)
        if pct is not None and _COND_KW.search(text):
            return ("CONDITIONAL_REFUND_SHARING", 0.88, pct,
                    f"Clause states a {pct}% share of supplier duty refunds, subject to stated conditions/"
                    "exclusions that must be verified per transaction.")
        if pct is not None:
            return ("EXPLICIT_REFUND_SHARING", 0.95, pct,
                    f"Clause explicitly states the buyer receives {pct}% of duty refunds received by the supplier.")
        return ("AMBIGUOUS", 0.5, None,
                "Clause refers to sharing of duty benefits but states no percentage or mechanism. "
                "Entitlement cannot be determined.")
    if has_duty and re.search(r"adjust", low) and re.search(r"price", low):
        return ("PRICE_ADJUSTMENT", 0.8, None,
                "Price-adjustment clause triggered by duty changes. It states no refund-sharing percentage, so a "
                "recoverable amount cannot be derived from it.")
    return None


def _recommend(category: str, conf: float) -> str:
    if category in ("AMBIGUOUS", "PRICE_ADJUSTMENT", "CONTRACT_AMENDMENT_REQUIRED") or conf < settings.review_confidence_threshold:
        return "HUMAN_REVIEW_REQUIRED"
    if category == "NO_REFUND_SHARING_FOUND":
        return "CONFIRM_ABSENCE_WITH_LEGAL"
    if category == "CONDITIONAL_REFUND_SHARING":
        return "VERIFY_CONDITIONS_AT_CLAIM_REVIEW"
    return "VERIFY_AT_CLAIM_REVIEW"


def analyze_contract(path: str | Path, contract_id: str, supplier_id: str, supplier_name: str,
                     default_effective: date | None = None) -> list[ClauseResult]:
    pdf = read_pdf(path)
    full = "\n".join(pdf.pages)
    eff = default_effective
    if m := re.search(r"(?:Effective Date:|effective)\s+(\d{1,2} \w+ \d{4})", full):
        eff = parse_date(m.group(1)) or eff
    secs = split_sections(pdf.pages)
    results: list[ClauseResult] = []
    for s in secs:
        cls = classify_section(s["text"])
        if not cls:
            continue
        cat, conf, pct, interp = cls
        conds, excl = _conditions(s["text"]) if cat != "DDP_TERMS" else ([], [])
        results.append(ClauseResult(
            supplier_name=supplier_name, supplier_id=supplier_id, contract_id=contract_id, quote=s["text"],
            section_ref=s["section"], page_number=s["page"], category=cat, refund_pct=pct, conditions=conds,
            exclusions=excl, effective_from=eff, confidence=conf, interpretation=f"{interp} {DISCLAIMER}",
            review_recommendation=_recommend(cat, conf), extraction_method="rules"))

    if llm.available:
        results = _llm_refine(results, pdf.pages, secs, contract_id, supplier_id, supplier_name, eff)

    if not any(r.category in REFUND_CATS | {"PRICE_ADJUSTMENT", "AMBIGUOUS"} for r in results):
        results.append(ClauseResult(
            supplier_name=supplier_name, supplier_id=supplier_id, contract_id=contract_id, quote="",
            section_ref=None, page_number=None, category="NO_REFUND_SHARING_FOUND", refund_pct=None,
            effective_from=eff, confidence=0.8,
            interpretation=("No clause on duty-refund sharing or duty-based price adjustment was found in this "
                            "document. Absence of a clause is NOT an entitlement. " + DISCLAIMER),
            review_recommendation=_recommend("NO_REFUND_SHARING_FOUND", 0.8)))
    return results


# --------------------------------------------------------------------------- Claude refinement (grounded)
_SYS = ("You analyse supplier contracts for clauses about tariff/customs-duty refund sharing, import cost "
        "adjustment and price adjustment. Return a JSON list; each item: {section, quote, category, "
        "conditions:[...], interpretation}. 'quote' MUST be copied verbatim from the contract. Categories: "
        + ", ".join(sorted(CATEGORIES)) + ". Do not state a percentage that is not written in the quote.")


def _llm_refine(rule_results, pages, secs, contract_id, supplier_id, supplier_name, eff) -> list[ClauseResult]:
    corpus = squash(" ".join(pages))
    prompt = "\n".join(f"[page {i}] {t}" for i, t in enumerate(pages, 1))
    data = llm.complete_json(_SYS, prompt, max_tokens=3000)
    if not isinstance(data, list):
        return rule_results
    by_sec = {r.section_ref: r for r in rule_results}
    out = []
    for item in data:
        quote = squash(str(item.get("quote", "")))
        cat = item.get("category")
        if not quote or quote not in corpus or cat not in CATEGORIES:
            log.info("Discarded ungrounded LLM clause for %s", contract_id)
            continue
        if any(r.quote and (squash(r.quote) in quote or quote in squash(r.quote)) for r in rule_results):
            continue  # the rule-based parse already covers this text: rules win, no duplicate clause
        base = by_sec.get(item.get("section"))
        pct = extract_pct(quote)  # percentage comes from the quote text only
        if cat in REFUND_CATS and pct is None:
            cat = "AMBIGUOUS"
        conf = base.confidence if base else 0.6
        out.append(ClauseResult(
            supplier_name=supplier_name, supplier_id=supplier_id, contract_id=contract_id, quote=quote,
            section_ref=item.get("section"),
            page_number=base.page_number if base else next((i for i, t in enumerate(pages, 1) if quote in squash(t)), None), category=cat,
            refund_pct=pct, conditions=[str(c) for c in item.get("conditions", []) if str(c) in quote],
            exclusions=base.exclusions if base else [], effective_from=eff, confidence=conf,
            interpretation=f"{item.get('interpretation', '')} {DISCLAIMER}".strip(),
            review_recommendation=_recommend(cat, conf), extraction_method=f"{llm.mode}+grounding"))
    # rule-detected clauses are always kept; model clauses are only additions the rules did not find
    return rule_results + out
