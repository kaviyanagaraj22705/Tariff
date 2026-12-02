"""MockSAPAdapter: serves SAP-like data from CSV/JSON exports in data/. No live SAP connection."""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd

from backend.app.adapters.sap.base import Record, SAPAdapter
from backend.app.core.config import settings


def _d(v) -> date | None:
    return None if v is None or (isinstance(v, float) and pd.isna(v)) or v == "" else date.fromisoformat(str(v)[:10])


def _n(v) -> Decimal:
    return Decimal(str(v))


def _s(v):
    return None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v)


class MockSAPAdapter(SAPAdapter):
    name = "MockSAPAdapter"

    def __init__(self, data_dir: Path | None = None):
        self.dir = Path(data_dir or settings.data_dir)

    def _csv(self, rel: str) -> pd.DataFrame:
        p = self.dir / rel
        if not p.exists():
            raise FileNotFoundError(f"Sample data missing: {p}. Run scripts/generate_sample_data.py")
        return pd.read_csv(p, dtype=str, keep_default_na=False)

    def get_suppliers(self) -> list[Record]:
        return [dict(supplier_id=r.supplier_id, name=r.name, country=r.country,
                     aliases=[a for a in r.aliases.split("|") if a], payment_terms=r.payment_terms)
                for r in self._csv("suppliers/suppliers.csv").itertuples()]

    def get_materials(self) -> list[Record]:
        return [r._asdict() for r in self._csv("suppliers/materials.csv").itertuples(index=False)]

    def get_purchase_orders(self) -> list[Record]:
        return [dict(po_number=r.po_number, supplier_id=r.supplier_id, po_date=_d(r.po_date),
                     incoterm=_s(r.incoterm), currency=r.currency)
                for r in self._csv("purchase_orders/purchase_orders.csv").itertuples()]

    def get_purchase_order_items(self) -> list[Record]:
        return [dict(po_number=r.po_number, item_no=int(r.item_no), material_id=r.material_id,
                     quantity=_n(r.quantity), unit_price=_n(r.unit_price))
                for r in self._csv("purchase_orders/purchase_order_items.csv").itertuples()]

    def get_invoices(self) -> list[Record]:
        raw = json.loads((self.dir / "invoices" / "invoices.json").read_text(encoding="utf-8"))
        out = []
        for iv in raw:
            out.append(dict(
                invoice_no=iv["invoice_no"], supplier_id=iv["supplier_id"], po_number=iv["po_number"],
                invoice_date=_d(iv["invoice_date"]), currency=iv["currency"], incoterm=iv.get("incoterm"),
                payment_status=iv["payment_status"], total_amount=_n(iv["total_amount"]),
                pdf_path=iv.get("pdf_file"),
                lines=[dict(line_no=l["line_no"], line_type=l["line_type"], material_id=l["material_id"],
                            description=l["description"], quantity=_n(l["quantity"]),
                            unit_price=_n(l["unit_price"]), line_amount=_n(l["line_amount"]),
                            ref_line_no=l.get("ref_line_no")) for l in iv["lines"]]))
        return out

    def get_goods_receipts(self) -> list[Record]:
        return [dict(gr_number=r.gr_number, po_number=r.po_number, item_no=int(r.item_no),
                     material_id=r.material_id, gr_date=_d(r.gr_date), quantity=_n(r.quantity))
                for r in self._csv("goods_receipts/goods_receipts.csv").itertuples()]

    def get_credit_notes(self) -> list[Record]:
        """Returns rows exactly as exported (duplicates included - de-duplication is the loader's job)."""
        return [dict(credit_note_no=r.credit_note_no, supplier_id=r.supplier_id, invoice_no=_s(r.invoice_no) or None,
                     po_number=_s(r.po_number) or None, amount=_n(r.amount), currency=r.currency,
                     credit_date=_d(r.credit_date), reason_code=r.reason_code, reason_text=_s(r.reason_text))
                for r in self._csv("credit_notes/credit_notes.csv").itertuples()]
