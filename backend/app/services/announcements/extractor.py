"""Extract refund programmes from an announcement. LLM-first when available, ALWAYS grounded in the source text:

  * a quote must appear verbatim in the announcement;
  * HTS codes, country names and date strings are kept only if they appear verbatim in the text;
  * dates are parsed by code from those verbatim strings (the model never supplies a date value);
  * anything that fails a check is dropped; if nothing survives, the rule-based result is used.
Nothing here decides eligibility: a programme is just a structured reading of what the announcement says.
"""
from __future__ import annotations

import re
from datetime import date

from backend.app.core.logging import get_logger
from backend.app.services.ai.llm_client import llm
from backend.app.utils.normalize import squash

log = get_logger(__name__)

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                      "september", "october", "november", "december"], 1)}
DATE_RX = re.compile(r"\b(" + "|".join(m.capitalize() for m in MONTHS) + r")\s+(\d{1,2}),\s*(\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
HTS_RX = re.compile(r"\b\d{4}\.\d{2}(?:\.\d{2,4})?\b")
REFUND_RX = re.compile(r"\brefund|reimburs|reliquidat|drawback|protest", re.I)
TARIFF_RX = re.compile(r"\btariff|\bdut(?:y|ies)\b|IEEPA|International Emergency Economic Powers|Section\s*(?:232|301|201)|additional ad valorem|HTS", re.I)
COND_RX = re.compile(r"\b(must|provided that|only|eligible|not eligible|subject to|unless|required to|no later than|"
                     r"within \d+ days|importer of record)\b", re.I)
DEADLINE_RX = re.compile(r"no later than|deadline|must be (?:filed|submitted|received)|within \d+ days|until", re.I)
EFFECTIVE_RX = re.compile(r"effective|beginning|on or after|starting|as of|entered", re.I)
COUNTRIES = ["China", "Hong Kong", "Germany", "Singapore", "Sweden", "Bangladesh", "India", "Vietnam", "Mexico", "Canada",
             "Japan", "South Korea", "Korea", "Taiwan", "Thailand", "Indonesia", "Malaysia", "Brazil", "European Union",
             "Turkey", "United Kingdom"]
CATEGORY_WORDS = ["steel", "aluminum", "aluminium", "copper", "electronics", "semiconductor", "textile", "apparel",
                  "polymer", "plastic", "machinery", "automotive", "spare part", "lumber", "solar", "battery"]

_SYS = """You read official US government tariff announcements (CBP CSMS messages, Federal Register notices).
Return JSON: {"refund_related": true|false, "programmes": [ ... ]}. A programme is a distinct tariff-REFUND, reliquidation,
drawback or court-ordered-refund process that the text itself describes. Each programme object:
{"name": str, "eligible_categories": [str], "hts_codes": [str], "countries": [str], "conditions": [str],
 "effective_date_text": str|null, "deadline_text": str|null, "quote": str}
Rules: copy quote, conditions, date texts, HTS codes and country names EXACTLY as written in the text (verbatim substrings).
Never infer. If the text does not state something, use null or an empty list. Do not decide who is eligible."""


def parse_date_text(s: str | None) -> date | None:
    m = DATE_RX.search(s or "")
    if not m:
        return None
    try:
        if m.group(1):
            return date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
        return date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if len(s.strip()) > 25]


NEGATION_RX = re.compile(r"does not (?:concern|relate|apply)|not related to|no action is required|unrelated", re.I)


def is_refund_related(text: str) -> bool:
    """True only if some sentence itself ties a refund/reliquidation/drawback term to a tariff/duty term and is not
    a negation ('this notice does not concern tariffs or refunds')."""
    for s in _sentences(text):
        if REFUND_RX.search(s) and TARIFF_RX.search(s) and not NEGATION_RX.search(s):
            return True
    return False


def _date_str(s: str | None) -> str | None:
    m = DATE_RX.search(s or "")
    return m.group(0) if m else None


def _programme(name: str, quote: str, hts: list[str], countries: list[str], cats: list[str],
               conds: list[str], eff_txt: str | None, dl_txt: str | None, method: str) -> dict:
    eff_d, dl_d = parse_date_text(eff_txt), parse_date_text(dl_txt)
    return dict(name=name[:200], quote=quote, hts_codes=sorted(set(hts)), countries=sorted(set(countries)),
                eligible_categories=sorted(set(cats)), conditions=conds[:8],
                effective_date_text=eff_txt, effective_date=eff_d.isoformat() if eff_d else None,
                deadline_text=dl_txt, deadline=dl_d.isoformat() if dl_d else None, method=method)


def extract_rules(title: str, text: str) -> list[dict]:
    """Deterministic reading: one programme per announcement, built only from literal matches in the text."""
    if not is_refund_related(f"{title}\n{text}"):
        return []
    body = squash(text)
    sents = _sentences(text)
    refund_sents = [s for s in sents if REFUND_RX.search(s)]
    quote = squash(refund_sents[0]) if refund_sents else squash(sents[0] if sents else title)
    hts = [h for h in HTS_RX.findall(body) if not h.startswith("99")]  # chapter 99 = the surcharge line, not goods
    countries = [c for c in COUNTRIES if re.search(rf"\b{re.escape(c)}\b", body)]
    cats = [w for w in CATEGORY_WORDS if re.search(rf"\b{w}", body, re.I)]
    conds = [squash(s) for s in sents if COND_RX.search(s)]
    dl = next((squash(s) for s in sents if DEADLINE_RX.search(s) and DATE_RX.search(s)), None)
    ef = next((squash(s) for s in sents if EFFECTIVE_RX.search(s) and DATE_RX.search(s) and squash(s) != dl), None)
    return [_programme(title, quote, hts, countries, cats, conds, _date_str(ef), _date_str(dl), "rules")]


def extract_llm(title: str, text: str) -> list[dict] | None:
    """Grounded LLM reading. Returns None if the model is unavailable/failed or nothing survived grounding."""
    if not llm.available:
        return None
    data = llm.complete_json(_SYS, f"TITLE: {title}\n\n{text[:14000]}", max_tokens=2500)
    if not isinstance(data, dict) or not data.get("refund_related"):
        return None
    corpus = squash(f"{title} {text}")
    out = []
    for p in data.get("programmes") or []:
        quote = squash(str(p.get("quote", "")))
        if not quote or quote not in corpus:
            log.info("Discarded ungrounded LLM programme")
            continue

        def keep(items) -> list[str]:
            vals = [squash(str(i)) for i in (items or [])]
            return [v for v in vals if v and v in corpus]

        hts = [h for h in keep(p.get("hts_codes")) if HTS_RX.fullmatch(h) and not h.startswith("99")]
        eff, dl = squash(str(p.get("effective_date_text") or "")), squash(str(p.get("deadline_text") or ""))
        eff = eff if eff in corpus and parse_date_text(eff) else None
        dl = dl if dl in corpus and parse_date_text(dl) else None
        cats = [str(c).lower() for c in (p.get("eligible_categories") or []) if str(c).lower() in corpus.lower()]
        out.append(_programme(str(p.get("name") or title), quote, hts, keep(p.get("countries")), cats,
                              keep(p.get("conditions")), eff, dl, f"{llm.mode}+grounding"))
    return out or None


def extract(title: str, text: str) -> tuple[bool, list[dict], str]:
    """(is_refund_related, programmes, method). The rules decide relatedness; the LLM only refines the programmes."""
    if not is_refund_related(f"{title}\n{text}"):
        return False, [], "rules"
    prog = extract_llm(title, text)
    if prog:
        return True, prog, prog[0]["method"]
    return True, extract_rules(title, text), "rules"
