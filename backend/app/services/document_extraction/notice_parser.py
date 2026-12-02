"""Parse supplier refund notification emails (.eml / .txt) into structured data.

Rules path is deterministic. In Claude mode the model proposes the structure, but every value must be
grounded in the email text; ungrounded values are dropped and flagged (never invented).
"""
from __future__ import annotations

import email
import re
from decimal import Decimal
from email import policy
from pathlib import Path

from backend.app.schemas.extraction import FieldMeta, NoticeExtraction, NoticeItem
from backend.app.services.ai.llm_client import llm
from backend.app.utils.normalize import parse_amount, parse_date, parse_money, resolve_supplier

HEDGES = re.compile(r"\b(may be passed|in due course|some of your|partial refund of duties|to discuss|portion)\b", re.I)
CONTRACT_RX = re.compile(r"\bCT-[A-Z]{3}-\d{4}(?:-A\d+)?\b")
PERIOD_RX = re.compile(r"during\s+(\d{1,2} \w+ \d{4})\s+to\s+(\d{1,2} \w+ \d{4})", re.I)


def _body_and_headers(raw: str) -> tuple[str, dict]:
    msg = email.message_from_string(raw, policy=policy.default)
    body = msg.get_body(preferencelist=("plain",))
    text = body.get_content() if body else (msg.get_payload() if isinstance(msg.get_payload(), str) else "")
    legacy = email.message_from_string(raw)  # lenient header parsing (policy.default blanks non-RFC dates)
    return text, {k: str(v) for k, v in legacy.items()}


def _parse_header_date(value: str):
    from email.utils import parsedate_to_datetime

    value = (value or "").strip()
    if d := parse_date(value[:10]):
        return d
    try:
        return parsedate_to_datetime(value).date()
    except (TypeError, ValueError):
        return None


def _parse_item(line: str, src: str) -> NoticeItem:
    it = NoticeItem(source=src)
    for part in (p.strip() for p in line.split("|")):
        if m := re.match(r"Invoice\s+(.+)$", part, re.I):
            it.invoice_no_raw = m.group(1).strip()
        elif m := re.match(r"PO\s+(\d{10})$", part, re.I):
            it.po_number = m.group(1)
        elif m := re.match(r"Material\s+(MAT-\d{4})", part, re.I):
            it.material_id = m.group(1).upper()
        elif m := re.match(r"Qty\s+([\d.]+)", part, re.I):
            it.quantity = Decimal(m.group(1))
        elif m := re.match(r"Refund\s+(.+)$", part, re.I):
            it.refund_amount = parse_money(m.group(1))
    return it


def parse_notice_rules(path: Path, suppliers: list[dict]) -> NoticeExtraction:
    raw = path.read_text(encoding="utf-8")
    body, headers = _body_and_headers(raw)
    lines = body.splitlines()
    nid = path.stem
    ext = NoticeExtraction(notice_id=nid, path=str(path), method="rules")
    ext.notice_date = _parse_header_date(headers.get("Date", ""))
    ext.field_meta["notice_date"] = FieldMeta(source=f"{path.name}:header Date")
    non_empty = [(i + 1, l.strip()) for i, l in enumerate(lines) if l.strip()]
    if non_empty:
        ln, ext.supplier_name_raw = non_empty[-1]
        ext.field_meta["supplier_name_raw"] = FieldMeta(confidence=0.9, source=f"{path.name}:body line {ln}")
    for i, l in enumerate(lines, start=1):
        if m := re.match(r"^(?:Refund reference|Reference):\s*(.+)$", l.strip(), re.I):
            ext.refund_reference = m.group(1).strip()
            ext.field_meta["refund_reference"] = FieldMeta(source=f"{path.name}:body line {i}")
        elif m := re.match(r"^Supplier ID:\s*(SUP-\d{4})", l.strip()):
            ext.supplier_id = m.group(1)
            ext.field_meta["supplier_id"] = FieldMeta(source=f"{path.name}:body line {i}")
        elif m := re.match(r"^Total refund received:\s*(.+)$", l.strip(), re.I):
            ext.total_refund_amount = parse_money(m.group(1))
            ext.field_meta["total_refund_amount"] = FieldMeta(source=f"{path.name}:body line {i}")
        elif m := re.match(r"^\d+\)\s+(.*)$", l.strip()):
            ext.items.append(_parse_item(m.group(1), f"{path.name}:body line {i}"))
    if m := CONTRACT_RX.search(body):
        ext.contract_ref = m.group(0)
        ext.field_meta["contract_ref"] = FieldMeta(source=f"{path.name}:body")

    # free-text notices (no itemised table)
    if not ext.items:
        if m := re.search(r"refund of\s+((?:INR|Rs\.?)\s*[\d,]+(?:\.\d{1,2})?)", body, re.I):
            amt = parse_money(m.group(1))
            mat = re.search(r"\bMAT-\d{4}\b", body)
            ext.items.append(NoticeItem(material_id=mat.group(0) if mat else None, refund_amount=amt,
                                        source=f"{path.name}:body"))
            ext.total_refund_amount = amt
            ext.ambiguity_notes.append("Refund is not itemised by invoice or PO; period/material only")
        if m := PERIOD_RX.search(body):
            ext.period_start, ext.period_end = parse_date(m.group(1)), parse_date(m.group(2))
            ext.field_meta["period"] = FieldMeta(confidence=0.8, source=f"{path.name}:body")

    # supplier resolution (explicit ID first, then normalised name/alias)
    sid, conf, how = resolve_supplier(ext.supplier_id or ext.supplier_name_raw, suppliers)
    ext.supplier_id = sid
    ext.field_meta["supplier_id"] = FieldMeta(confidence=conf, note=how, needs_review=conf < 0.9 or sid is None,
                                              source=ext.field_meta.get("supplier_id", FieldMeta()).source or
                                              ext.field_meta.get("supplier_name_raw", FieldMeta()).source)
    if sid is None:
        ext.missing_fields.append("supplier_id")

    # completeness / ambiguity flags -> human review (never fill in blanks)
    if not ext.refund_reference:
        ext.missing_fields.append("refund_reference")
    if ext.total_refund_amount is None and not any(i.refund_amount for i in ext.items):
        ext.missing_fields.append("refund_amount")
    if not ext.items:
        ext.missing_fields.append("items (invoice/PO/material references)")
    elif not any(i.invoice_no_raw or i.po_number for i in ext.items):
        ext.ambiguity_notes.append("No invoice or PO reference in notice")
    if HEDGES.search(body):
        ext.ambiguity_notes.append("Non-committal / vague wording in notice")
    return ext


# --------------------------------------------------------------------------- Claude path (grounded)
_SYS = ("You extract supplier customs-duty refund notifications into JSON. Never invent values: use null when "
        "a field is not stated. Keys: refund_reference, supplier_name, total_refund_amount (number), contract_ref, "
        "items: [{invoice_no, po_number, material_id, quantity, refund_amount}].")


def _token_rx(value: str) -> re.Pattern:
    """Whole-token pattern: alphanumeric chunks of `value` in order, separators flexible, no partial-token hits."""
    chunks = re.findall(r"[A-Za-z0-9]+", str(value))
    return re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-/._]*".join(map(re.escape, chunks)) + r"(?![A-Za-z0-9])", re.I)


def _grounded(field: str, val, text: str) -> bool:
    """A value is accepted only if it appears in the email in the right role (not merely as a substring)."""
    if val is None:
        return True
    if field in ("invoice_no", "po_number", "material_id"):
        return bool(re.findall(r"[A-Za-z0-9]+", str(val))) and bool(_token_rx(val).search(text))
    n = parse_amount(str(val))
    if n is None:
        return False
    if field == "refund_amount":  # must sit next to a currency marker
        return any(parse_amount(m.group(1)) == n for m in re.finditer(
            r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d{1,2})?)", text, re.I))
    if field == "quantity":  # must follow a quantity label
        return any(parse_amount(m.group(1)) == n for m in re.finditer(r"(?:Qty|Quantity)[:\s]*([\d,]+(?:\.\d+)?)", text, re.I))
    return False


def parse_notice(path: Path, suppliers: list[dict]) -> NoticeExtraction:
    """Rules always run. Claude (if enabled) may only fill gaps: where the rule parser already read an itemised
    table, its items are kept and any disagreement is recorded for the reviewer."""
    rule = parse_notice_rules(path, suppliers)
    if not llm.available:
        return rule
    body, _ = _body_and_headers(path.read_text(encoding="utf-8"))
    data = llm.complete_json(_SYS, body)
    if not isinstance(data, dict):
        return rule
    out = rule.model_copy(deep=True)
    dropped: list[str] = []
    items = []
    for it in data.get("items") or []:
        clean = {}
        for k in ("invoice_no", "po_number", "material_id", "quantity", "refund_amount"):
            v = it.get(k)
            if _grounded(k, v, body):
                clean[k] = v
            else:
                dropped.append(f"{k}={v}")
        items.append(NoticeItem(invoice_no_raw=clean.get("invoice_no"), po_number=clean.get("po_number"),
                                material_id=clean.get("material_id"), quantity=parse_amount(clean.get("quantity")),
                                refund_amount=parse_amount(clean.get("refund_amount")), source=f"{path.name}:{llm.mode}"))
    rule_has_table = any(i.invoice_no_raw or i.po_number for i in rule.items)
    if rule_has_table:
        sig = lambda xs: sorted((i.invoice_no_raw or "", i.po_number or "", str(i.refund_amount)) for i in xs)  # noqa: E731
        if items and sig(items) != sig(rule.items):
            out.ambiguity_notes.append("LLM extraction disagrees with the rule-based parse; rule-based values kept")
    elif items:
        out.items, out.method = items, f"{llm.mode}+grounding"
    if dropped:
        out.ambiguity_notes.append("LLM values not found in source text were discarded: " + ", ".join(dropped))
    return out
