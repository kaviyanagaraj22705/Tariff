"""Compare an extracted programme with the SAP-backed master data (suppliers, materials, POs, invoices).

POTENTIAL RELEVANCE ONLY. A match means "this supplier/purchase may be in scope of the announcement and a person should
look"; it never means a refund was received or that the company is eligible.
  basis COUNTRY   - supplier country is named in the programme
  basis HTS       - a material's HS code starts with a programme HTS code (>= 4 digits)
  basis CATEGORY  - a programme category word appears in the material category/description
  STRONG = country plus (HTS or category); POSSIBLE = any single basis.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Invoice, InvoiceItem, Material, Supplier

ALIASES = {"prc": "china", "people's republic of china": "china", "peoples republic of china": "china",
           "korea": "south korea", "republic of korea": "south korea", "eu": "european union", "uk": "united kingdom"}
EU = {"germany", "sweden", "france", "italy", "spain", "netherlands", "poland"}
LIST_CAP = 25


def _country(c: str | None) -> str:
    c = (c or "").strip().lower()
    return ALIASES.get(c, c)


def _digits(s: str | None) -> str:
    return re.sub(r"\D", "", s or "")


def _hts_hit(material_hs: str | None, codes: list[str]) -> str | None:
    m = _digits(material_hs)
    for code in codes:
        c = _digits(code)
        if len(c) >= 4 and m and (m.startswith(c) or c.startswith(m[:len(c)])):
            return code
    return None


def match_programme(db: Session, prog: dict) -> list[dict]:
    countries = {_country(c) for c in prog.get("countries", [])}
    eu_named = "european union" in countries
    codes = prog.get("hts_codes", [])
    cats = [c.lower() for c in prog.get("eligible_categories", [])]
    if not (countries or codes or cats):
        return []  # nothing to compare against: too generic to say anything about our purchases
    eff = prog.get("effective_date")
    results = []
    for sup in db.scalars(select(Supplier).order_by(Supplier.supplier_id)):
        sc = _country(sup.country)
        country_hit = bool(countries) and (sc in countries or (eu_named and sc in EU))
        mats = list(db.scalars(select(Material).where(Material.supplier_id == sup.supplier_id)))
        hit_mats, basis = [], []
        if country_hit:
            basis.append(f"COUNTRY: supplier country {sup.country} is named in the announcement")
        for m in mats:
            h = _hts_hit(m.hs_code, codes)
            kw = next((c for c in cats if c in f"{m.category} {m.description}".lower()), None)
            if h:
                hit_mats.append(dict(material_id=m.material_id, description=m.description, hs_code=m.hs_code, why=f"HTS {h}"))
            elif kw:
                hit_mats.append(dict(material_id=m.material_id, description=m.description, hs_code=m.hs_code,
                                     why=f"category '{kw}'"))
        n_hts = sum(1 for w in hit_mats if w["why"].startswith("HTS"))
        if n_hts:
            basis.append(f"HTS: {n_hts} material(s) have an HS code covered by the announcement")
        if len(hit_mats) - n_hts:
            basis.append(f"CATEGORY: {len(hit_mats) - n_hts} material(s) match a category named in the announcement")
        if countries and not country_hit:
            continue  # the announcement names specific countries; a supplier elsewhere is out of scope even if a product matches
        if not basis:
            continue
        strength = "STRONG" if (country_hit and hit_mats) else "POSSIBLE"
        scope = {w["material_id"] for w in hit_mats} if hit_mats else {m.material_id for m in mats}
        inv_rows, po_set = [], {}
        for inv in db.scalars(select(Invoice).where(Invoice.supplier_id == sup.supplier_id).order_by(Invoice.invoice_date)):
            items = db.scalars(select(InvoiceItem).where(InvoiceItem.invoice_no == inv.invoice_no,
                                                         InvoiceItem.line_type == "MATERIAL")).all()
            lines = [i for i in items if i.material_id in scope]
            if not lines:
                continue
            inv_rows.append(dict(invoice_no=inv.invoice_no, po_number=inv.po_number, invoice_date=inv.invoice_date.isoformat(),
                                 lines=len(lines), amount=float(sum(i.line_amount for i in lines)),
                                 on_or_after_effective_date=(inv.invoice_date.isoformat() >= eff) if eff else None))
            po_set[inv.po_number] = dict(po_number=inv.po_number)
        results.append(dict(
            supplier_id=sup.supplier_id, supplier_name=sup.name, strength=strength, match_basis=basis,
            matched_records=dict(
                materials=hit_mats[:LIST_CAP], material_count=len(hit_mats) or len(mats),
                purchase_orders=list(po_set.values())[:LIST_CAP], po_count=len(po_set),
                invoices=inv_rows[:LIST_CAP], invoice_count=len(inv_rows),
                invoice_total=round(sum(r["amount"] for r in inv_rows), 2),
                date_note=("Announcement states no effective date; nothing was date-filtered." if not eff
                           else f"Effective date stated: {eff}."))))
    return results
