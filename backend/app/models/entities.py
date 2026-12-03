"""Relational schema. 21 business entities + SourceDocument for traceability."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (JSON, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer,
                        Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


MONEY = Numeric(16, 2)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------- master data
class Supplier(Base, TimestampMixin):
    __tablename__ = "suppliers"
    supplier_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    country: Mapped[str] = mapped_column(String(60))
    aliases: Mapped[list] = mapped_column(JSON, default=list)
    payment_terms: Mapped[str | None] = mapped_column(String(60))


class Material(Base, TimestampMixin):
    __tablename__ = "materials"
    material_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    description: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(40), default="GENERAL")
    hs_code: Mapped[str | None] = mapped_column(String(20))
    uom: Mapped[str] = mapped_column(String(10), default="EA")


# ---------------------------------------------------------------- SAP-like transactions
class PurchaseOrder(Base, TimestampMixin):
    __tablename__ = "purchase_orders"
    po_number: Mapped[str] = mapped_column(String(20), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    po_date: Mapped[date] = mapped_column(Date)
    incoterm: Mapped[str | None] = mapped_column(String(10))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    items: Mapped[list["PurchaseOrderItem"]] = relationship(back_populates="po", cascade="all, delete-orphan")


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (UniqueConstraint("po_number", "item_no"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    po_number: Mapped[str] = mapped_column(ForeignKey("purchase_orders.po_number"), index=True)
    item_no: Mapped[int] = mapped_column(Integer)
    material_id: Mapped[str] = mapped_column(ForeignKey("materials.material_id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    po: Mapped[PurchaseOrder] = relationship(back_populates="items")


class Invoice(Base, TimestampMixin):
    __tablename__ = "invoices"
    invoice_no: Mapped[str] = mapped_column(String(30), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    po_number: Mapped[str] = mapped_column(ForeignKey("purchase_orders.po_number"), index=True)
    invoice_date: Mapped[date] = mapped_column(Date, index=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    incoterm: Mapped[str | None] = mapped_column(String(10))
    payment_status: Mapped[str] = mapped_column(String(10), default="PAID")
    total_amount: Mapped[Decimal] = mapped_column(MONEY)
    pdf_path: Mapped[str | None] = mapped_column(String(300))
    items: Mapped[list["InvoiceItem"]] = relationship(back_populates="invoice", cascade="all, delete-orphan")


class InvoiceItem(Base):
    __tablename__ = "invoice_items"
    __table_args__ = (UniqueConstraint("invoice_no", "line_no"), Index("ix_inv_items_mat", "material_id"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_no: Mapped[str] = mapped_column(ForeignKey("invoices.invoice_no"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    line_type: Mapped[str] = mapped_column(String(10), default="MATERIAL")  # MATERIAL | CHARGE
    material_id: Mapped[str | None] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(String(300))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal] = mapped_column(MONEY)
    line_amount: Mapped[Decimal] = mapped_column(MONEY)
    ref_line_no: Mapped[int | None] = mapped_column(Integer)  # charge line -> material line it relates to
    invoice: Mapped[Invoice] = relationship(back_populates="items")


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    gr_number: Mapped[str] = mapped_column(String(20), primary_key=True)
    po_number: Mapped[str] = mapped_column(ForeignKey("purchase_orders.po_number"), index=True)
    item_no: Mapped[int] = mapped_column(Integer)
    material_id: Mapped[str] = mapped_column(String(20))
    gr_date: Mapped[date] = mapped_column(Date)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))


class CreditNote(Base):
    """Credit notes received from suppliers. Unique number prevents double-loading the same note."""
    __tablename__ = "credit_notes"
    credit_note_no: Mapped[str] = mapped_column(String(30), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    invoice_no: Mapped[str | None] = mapped_column(String(30), index=True)
    po_number: Mapped[str | None] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(MONEY)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    credit_date: Mapped[date] = mapped_column(Date)
    reason_code: Mapped[str] = mapped_column(String(30))  # TARIFF_REFUND_SHARE | QUALITY | REBATE ...
    reason_text: Mapped[str | None] = mapped_column(String(300))
    reconciled_claim_id: Mapped[str | None] = mapped_column(String(30))  # set by credit reconciliation


# ---------------------------------------------------------------- documents
class SourceDocument(Base, TimestampMixin):
    __tablename__ = "source_documents"
    doc_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    doc_type: Mapped[str] = mapped_column(String(30), index=True)  # CONTRACT|AMENDMENT|INVOICE_PDF|REFUND_NOTICE
    path: Mapped[str] = mapped_column(String(400), unique=True)
    supplier_id: Mapped[str | None] = mapped_column(String(20), index=True)
    reference: Mapped[str | None] = mapped_column(String(60))
    page_count: Mapped[int] = mapped_column(Integer, default=1)
    extraction_status: Mapped[str] = mapped_column(String(20), default="PENDING")  # OK|NEEDS_REVIEW|FAILED
    extraction_method: Mapped[str | None] = mapped_column(String(30))  # text|ocr|email|rules|claude
    extracted: Mapped[dict | None] = mapped_column(JSON)
    issues: Mapped[list | None] = mapped_column(JSON)


class SupplierContract(Base, TimestampMixin):
    __tablename__ = "supplier_contracts"
    contract_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.supplier_id"), index=True)
    parent_contract_id: Mapped[str | None] = mapped_column(String(30))  # set for amendments
    is_amendment: Mapped[bool] = mapped_column(Boolean, default=False)
    title: Mapped[str] = mapped_column(String(200))
    effective_date: Mapped[date | None] = mapped_column(Date)
    doc_id: Mapped[int | None] = mapped_column(ForeignKey("source_documents.doc_id"))


class ContractClause(Base, TimestampMixin):
    __tablename__ = "contract_clauses"
    clause_pk: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("supplier_contracts.contract_id"), index=True)
    supplier_id: Mapped[str] = mapped_column(String(20), index=True)
    supplier_name: Mapped[str] = mapped_column(String(200))
    section_ref: Mapped[str | None] = mapped_column(String(30))
    page_number: Mapped[int | None] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)  # exact original wording ("" when none found)
    category: Mapped[str] = mapped_column(String(40), index=True)
    refund_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))  # ONLY if explicitly stated
    conditions: Mapped[list] = mapped_column(JSON, default=list)
    exclusions: Mapped[list] = mapped_column(JSON, default=list)
    effective_from: Mapped[date | None] = mapped_column(Date)
    confidence: Mapped[float] = mapped_column(Numeric(4, 3))
    interpretation: Mapped[str] = mapped_column(Text)
    review_recommendation: Mapped[str] = mapped_column(String(60))
    review_status: Mapped[str] = mapped_column(String(20), default="UNREVIEWED")
    extraction_method: Mapped[str] = mapped_column(String(20), default="rules")


# ---------------------------------------------------------------- refund + detection + matching
class RefundNotification(Base, TimestampMixin):
    __tablename__ = "refund_notifications"
    notice_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    supplier_id: Mapped[str | None] = mapped_column(String(20), index=True)
    supplier_name_raw: Mapped[str | None] = mapped_column(String(200))
    refund_reference: Mapped[str | None] = mapped_column(String(60))
    notice_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str | None] = mapped_column(String(3))
    total_refund_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    contract_ref: Mapped[str | None] = mapped_column(String(30))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{invoice_no, po_number, material_id, qty, refund_amount}]
    missing_fields: Mapped[list] = mapped_column(JSON, default=list)
    ambiguity_notes: Mapped[list] = mapped_column(JSON, default=list)
    doc_id: Mapped[int | None] = mapped_column(ForeignKey("source_documents.doc_id"))


class TariffDetection(Base, TimestampMixin):
    __tablename__ = "tariff_detections"
    __table_args__ = (Index("ix_td_invoice_line", "invoice_no", "line_no"),)
    detection_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_no: Mapped[str] = mapped_column(ForeignKey("invoices.invoice_no"))
    line_no: Mapped[int] = mapped_column(Integer)
    supplier_id: Mapped[str] = mapped_column(String(20), index=True)
    material_id: Mapped[str | None] = mapped_column(String(20))
    related_line_no: Mapped[int | None] = mapped_column(Integer)  # material line a charge relates to
    status: Mapped[str] = mapped_column(String(40), index=True)
    method: Mapped[str] = mapped_column(String(60))
    identified_amount: Mapped[Decimal | None] = mapped_column(MONEY)  # amount evidenced on the document
    indicator_amount: Mapped[Decimal | None] = mapped_column(MONEY)  # NOT a tariff amount (price delta etc.)
    confidence: Mapped[float] = mapped_column(Numeric(4, 3))
    evidence_source: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSON)
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)  # only explicit evidence is "confirmed"


class RefundMatch(Base, TimestampMixin):
    __tablename__ = "refund_matches"
    match_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    notice_id: Mapped[str] = mapped_column(ForeignKey("refund_notifications.notice_id"), index=True)
    item_index: Mapped[int] = mapped_column(Integer, default=0)
    supplier_id: Mapped[str | None] = mapped_column(String(20))
    po_number: Mapped[str | None] = mapped_column(String(20))
    invoice_no: Mapped[str | None] = mapped_column(String(30))
    line_no: Mapped[int | None] = mapped_column(Integer)
    material_id: Mapped[str | None] = mapped_column(String(20))
    contract_id: Mapped[str | None] = mapped_column(String(30))
    score: Mapped[float] = mapped_column(Numeric(5, 2), default=0)
    status: Mapped[str] = mapped_column(String(20))  # EXACT|STRONG|POSSIBLE|AMBIGUOUS|NO_MATCH
    rationale: Mapped[list] = mapped_column(JSON, default=list)
    alternatives: Mapped[list] = mapped_column(JSON, default=list)
    refund_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    refund_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    reviewer_corrected: Mapped[bool] = mapped_column(Boolean, default=False)
    accepted: Mapped[bool] = mapped_column(Boolean, default=False)  # auto True only for EXACT/STRONG


class RecoveryCalculation(Base, TimestampMixin):
    __tablename__ = "recovery_calculations"
    calc_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("refund_matches.match_id"), index=True)
    status: Mapped[str] = mapped_column(String(40), index=True)
    original_tariff_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    supplier_refund_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    eligible_qty: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    refund_base: Mapped[Decimal | None] = mapped_column(MONEY)
    eligible_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    entitlement_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    previous_credit: Mapped[Decimal] = mapped_column(MONEY, default=0)
    offsets: Mapped[Decimal] = mapped_column(MONEY, default=0)
    potential_recovery: Mapped[Decimal | None] = mapped_column(MONEY)
    formula: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    inputs: Mapped[dict] = mapped_column(JSON, default=dict)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    source_refs: Mapped[list] = mapped_column(JSON, default=list)
    clause_pk: Mapped[int | None] = mapped_column(ForeignKey("contract_clauses.clause_pk"))
    credit_note_nos: Mapped[list] = mapped_column(JSON, default=list)


# ---------------------------------------------------------------- claims, review, ledger
class Claim(Base, TimestampMixin):
    __tablename__ = "claims"
    claim_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    calc_id: Mapped[int] = mapped_column(ForeignKey("recovery_calculations.calc_id"), unique=True)
    match_id: Mapped[int] = mapped_column(ForeignKey("refund_matches.match_id"))
    supplier_id: Mapped[str | None] = mapped_column(String(20), index=True)
    po_number: Mapped[str | None] = mapped_column(String(20))
    invoice_no: Mapped[str | None] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), default="Draft", index=True)
    estimated_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    approved_amount: Mapped[Decimal | None] = mapped_column(MONEY)
    summary: Mapped[str | None] = mapped_column(Text)
    explanation: Mapped[str | None] = mapped_column(Text)
    blocking_reasons: Mapped[list] = mapped_column(JSON, default=list)
    pdf_path: Mapped[str | None] = mapped_column(String(300))
    supplier_email_draft: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list["ClaimEvidence"]] = relationship(back_populates="claim", cascade="all, delete-orphan")


class ClaimEvidence(Base):
    __tablename__ = "claim_evidence"
    evidence_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.claim_id"), index=True)
    fact_class: Mapped[str] = mapped_column(String(20))  # CONFIRMED_FACT | AI_DETECTED | ASSUMPTION
    label: Mapped[str] = mapped_column(String(120))
    value: Mapped[str] = mapped_column(Text)
    source_doc: Mapped[str | None] = mapped_column(String(300))
    source_ref: Mapped[str | None] = mapped_column(String(120))
    claim: Mapped[Claim] = relationship(back_populates="evidence")


class HumanReview(Base):
    __tablename__ = "human_reviews"
    review_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.claim_id"), index=True)
    decision: Mapped[str] = mapped_column(String(10))  # APPROVE | EDIT | REJECT
    reviewer: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str | None] = mapped_column(Text)
    changes: Mapped[dict | None] = mapped_column(JSON)
    decided_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class RecoveryLedger(Base, TimestampMixin):
    __tablename__ = "recovery_ledger"
    __table_args__ = (CheckConstraint("amount_credited >= 0"),)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.claim_id"), primary_key=True)
    supplier_id: Mapped[str | None] = mapped_column(String(20))
    po_number: Mapped[str | None] = mapped_column(String(20))
    invoice_no: Mapped[str | None] = mapped_column(String(30))
    estimated_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    approved_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    amount_credited: Mapped[Decimal] = mapped_column(MONEY, default=0)
    outstanding_amount: Mapped[Decimal] = mapped_column(MONEY, default=0)
    status: Mapped[str] = mapped_column(String(30), index=True)
    supplier_response: Mapped[str | None] = mapped_column(Text)


class SupplierResponse(Base):
    __tablename__ = "supplier_responses"
    response_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.claim_id"), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    response_type: Mapped[str] = mapped_column(String(30))
    message: Mapped[str | None] = mapped_column(Text)
    credit_note_no: Mapped[str | None] = mapped_column(String(30))


class ReviewerFeedback(Base):
    __tablename__ = "reviewer_feedback"
    feedback_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    claim_id: Mapped[str | None] = mapped_column(String(30), index=True)
    category: Mapped[str] = mapped_column(String(40), index=True)
    original_value: Mapped[dict | None] = mapped_column(JSON)
    corrected_value: Mapped[dict | None] = mapped_column(JSON)
    decision: Mapped[str | None] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(Text)
    related_document: Mapped[str | None] = mapped_column(String(300))
    reviewer: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LearnedRule(Base):
    """A rule derived from reviewer corrections. Inspectable and individually disable-able."""
    __tablename__ = "learned_rules"
    rule_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(20), index=True)  # EXPLICIT_TERM|HIDDEN_TERM|EXCLUDE_TERM|SUPPLIER_ALIAS
    value: Mapped[str] = mapped_column(String(200))
    supplier_id: Mapped[str | None] = mapped_column(String(20))  # set for SUPPLIER_ALIAS
    support: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(12), default="ACTIVE")  # ACTIVE|PENDING|CONFLICT|DISABLED
    source_feedback_ids: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id"),)
    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="system")
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(60))
    details: Mapped[dict | None] = mapped_column(JSON)


# ---------------------------------------------------------------- US government announcement monitoring
class GovAnnouncement(Base, TimestampMixin):
    """An official US government announcement (CBP CSMS / Federal Register). One row per (source, external_id)."""
    __tablename__ = "gov_announcements"
    __table_args__ = (UniqueConstraint("source", "external_id"),)
    ann_id: Mapped[str] = mapped_column(String(30), primary_key=True)  # ANN-<hash>, stable across refreshes
    source: Mapped[str] = mapped_column(String(30), index=True)  # FEDERAL_REGISTER | CBP_CSMS | SAMPLE_FIXTURE
    external_id: Mapped[str] = mapped_column(String(80))  # FR document number / CSMS number / fixture id
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str] = mapped_column(String(600))
    published_date: Mapped[date | None] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    extraction_method: Mapped[str | None] = mapped_column(String(30))  # rules | openrouter+grounding | claude+grounding
    is_refund_related: Mapped[bool] = mapped_column(Boolean, default=False)
    programmes: Mapped[list] = mapped_column(JSON, default=list)  # extracted refund programmes (grounded)


class AnnouncementAlert(Base, TimestampMixin):
    """Potentially affected supplier for one programme of one announcement. NOT an eligibility decision."""
    __tablename__ = "announcement_alerts"
    __table_args__ = (UniqueConstraint("dedupe_key"),)
    alert_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ann_id: Mapped[str] = mapped_column(ForeignKey("gov_announcements.ann_id"), index=True)
    programme_idx: Mapped[int] = mapped_column(Integer, default=0)
    supplier_id: Mapped[str] = mapped_column(String(20), index=True)
    dedupe_key: Mapped[str] = mapped_column(String(120))  # ann_id|programme_idx|supplier_id
    strength: Mapped[str] = mapped_column(String(10))  # STRONG (country + HTS) | POSSIBLE (one basis)
    match_basis: Mapped[list] = mapped_column(JSON, default=list)
    matched_records: Mapped[dict] = mapped_column(JSON, default=dict)  # materials / purchase_orders / invoices
    status: Mapped[str] = mapped_column(String(20), default="NEW", index=True)  # NEW|RELEVANT|DISMISSED|NEEDS_INFO
    reviewer: Mapped[str | None] = mapped_column(String(80))
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
