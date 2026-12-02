"""Normalisation helpers: supplier names, document references, amounts, dates, percentages."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher

LEGAL_SUFFIXES = {"co", "ltd", "limited", "gmbh", "pte", "pvt", "private", "ab", "aktiebolag", "inc", "llc",
                  "corp", "corporation", "company", "sa", "plc", "bv", "ag"}


def normalize_name(name: str | None) -> str:
    if not name:
        return ""
    s = re.sub(r"[^a-z0-9 ]+", " ", name.lower().replace("&", " and "))
    toks = [t for t in s.split() if t not in LEGAL_SUFFIXES]
    return " ".join(toks)


def resolve_supplier(raw: str | None, suppliers: list[dict]) -> tuple[str | None, float, str]:
    """Return (supplier_id, confidence, how). suppliers: [{supplier_id, name, aliases}]."""
    if not raw:
        return None, 0.0, "no name"
    m = re.search(r"SUP-\d{4}", raw.upper())
    if m and any(s["supplier_id"] == m.group(0) for s in suppliers):
        return m.group(0), 1.0, "supplier id"
    n = normalize_name(raw)
    best: tuple[float, str | None] = (0.0, None)
    for s in suppliers:
        for cand in [s["name"], *s.get("aliases", [])]:
            c = normalize_name(cand)
            if not c:
                continue
            score = 1.0 if c == n else SequenceMatcher(None, c, n).ratio()
            if score > best[0]:
                best = (score, s["supplier_id"])
    if best[0] >= 0.99:
        return best[1], 1.0, "normalised name/alias exact"
    if best[0] >= 0.85:
        return best[1], round(best[0], 2), "fuzzy name match"
    return None, round(best[0], 2), "no confident supplier match"


def canon_ref(ref: str | None) -> str:
    """'INV SZB 2025 0004', 'Inv. SZB/2025/0004', 'inv-szb-2025-0004' all -> 'INVSZB20250004'."""
    return "".join(ch for ch in (ref or "").upper() if ch.isalnum())


_MONEY = re.compile(r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.I)


def parse_money(text: str) -> Decimal | None:
    m = _MONEY.search(text or "")
    return parse_amount(m.group(1)) if m else None


def parse_amount(s: str | None) -> Decimal | None:
    if s is None:
        return None
    try:
        return Decimal(str(s).replace(",", "").strip())
    except InvalidOperation:
        return None


_DATE_FMTS = ["%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%d-%b-%Y", "%B %d, %Y", "%d/%m/%Y"]


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    for f in _DATE_FMTS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def find_dates(text: str) -> list[date]:
    out = []
    for m in re.finditer(r"\d{4}-\d{2}-\d{2}|\d{1,2} [A-Z][a-z]+ \d{4}", text):
        d = parse_date(m.group(0))
        if d:
            out.append(d)
    return out


def extract_pct(text: str) -> Decimal | None:
    """Percentage ONLY if explicitly written ('80%', '80 percent', '(80%)'). Never inferred."""
    m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|per\s*cent|percent)", text, re.I)
    return Decimal(m.group(1)) if m else None


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()
