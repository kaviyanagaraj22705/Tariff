from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class FieldMeta(BaseModel):
    confidence: float = 1.0
    source: str = ""          # e.g. "RN-SZB-001.eml:line 9"
    needs_review: bool = False
    note: str = ""


class NoticeItem(BaseModel):
    invoice_no_raw: str | None = None
    po_number: str | None = None
    material_id: str | None = None
    quantity: Decimal | None = None
    refund_amount: Decimal | None = None
    source: str = ""


class NoticeExtraction(BaseModel):
    notice_id: str
    path: str
    supplier_name_raw: str | None = None
    supplier_id: str | None = None
    refund_reference: str | None = None
    notice_date: date | None = None
    currency: str | None = "INR"
    total_refund_amount: Decimal | None = None
    contract_ref: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    items: list[NoticeItem] = Field(default_factory=list)
    field_meta: dict[str, FieldMeta] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    ambiguity_notes: list[str] = Field(default_factory=list)
    method: str = "rules"

    @property
    def status(self) -> str:
        return "NEEDS_REVIEW" if self.missing_fields or self.ambiguity_notes else "OK"


class InvoiceLineX(BaseModel):
    line_no: int
    material_id: str | None
    description: str
    quantity: Decimal
    unit_price: Decimal
    amount: Decimal
    source: str


class InvoiceExtraction(BaseModel):
    path: str
    supplier_name: str | None = None
    supplier_id: str | None = None
    invoice_no: str | None = None
    invoice_date: date | None = None
    po_number: str | None = None
    incoterm: str | None = None
    currency: str | None = None
    total: Decimal | None = None
    lines: list[InvoiceLineX] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    method: str = "text"
    page_count: int = 1
