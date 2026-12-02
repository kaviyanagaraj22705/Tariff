"""Single-document ingestion: user uploads and per-document reprocessing (synthetic/uploaded files only)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.models import (ContractClause, Invoice, RefundNotification, SourceDocument, Supplier, SupplierContract)
from backend.app.services.contract_analysis.analyzer import analyze_contract
from backend.app.services.document_extraction.invoice_parser import parse_invoice_pdf
from backend.app.services.document_extraction.notice_parser import parse_notice
from backend.app.utils.audit import audit

TYPES = {"REFUND_NOTICE": ("refund_notifications", {".eml", ".txt"}), "CONTRACT": ("contracts", {".pdf"}),
         "AMENDMENT": ("contracts", {".pdf"}), "INVOICE_PDF": ("invoices/pdf", {".pdf"})}


class IngestError(Exception):
    pass


def _suppliers(db: Session) -> list[dict]:
    return [dict(supplier_id=s.supplier_id, name=s.name, aliases=s.aliases or []) for s in db.scalars(select(Supplier))]


def _fill_notice(db: Session, path: Path, doc: SourceDocument) -> None:
    n = parse_notice(path, _suppliers(db))
    doc.supplier_id, doc.reference, doc.extraction_method = n.supplier_id, n.refund_reference, n.method
    doc.extraction_status = n.status
    doc.extracted = json.loads(n.model_dump_json())
    doc.issues = n.missing_fields + n.ambiguity_notes
    db.flush()
    row = db.get(RefundNotification, n.notice_id)
    vals = dict(supplier_id=n.supplier_id, supplier_name_raw=n.supplier_name_raw, refund_reference=n.refund_reference,
                notice_date=n.notice_date, currency=n.currency, total_refund_amount=n.total_refund_amount,
                contract_ref=n.contract_ref, period_start=n.period_start, period_end=n.period_end,
                items=[json.loads(i.model_dump_json()) for i in n.items], missing_fields=n.missing_fields,
                ambiguity_notes=n.ambiguity_notes, doc_id=doc.doc_id)
    if row is None:
        db.add(RefundNotification(notice_id=n.notice_id, **vals))
    else:
        for k, v in vals.items():
            setattr(row, k, v)


def _fill_invoice(db: Session, path: Path, doc: SourceDocument) -> None:
    ext = parse_invoice_pdf(path)
    issues = list(ext.issues)
    inv = db.get(Invoice, ext.invoice_no) if ext.invoice_no else None
    if inv is None:
        issues.append("invoice not found in SAP data")
    doc.supplier_id, doc.reference, doc.page_count = ext.supplier_id, ext.invoice_no, ext.page_count
    doc.extraction_method, doc.issues = ext.method, issues
    doc.extraction_status = "NEEDS_REVIEW" if issues else "OK"
    doc.extracted = json.loads(ext.model_dump_json())


def _fill_contract(db: Session, path: Path, doc: SourceDocument, contract_id: str, amendment: bool) -> None:
    sup = db.get(Supplier, doc.supplier_id)
    results = analyze_contract(path, contract_id, sup.supplier_id, sup.name)
    doc.extracted = dict(clauses=[r.model_dump(mode="json") for r in results])
    doc.extraction_method = results[0].extraction_method if results else "rules"
    doc.extraction_status = "NEEDS_REVIEW" if any(r.review_recommendation == "HUMAN_REVIEW_REQUIRED" for r in results) else "OK"
    doc.page_count = max((r.page_number or 1) for r in results)
    if db.get(SupplierContract, contract_id) is None:
        db.add(SupplierContract(contract_id=contract_id, supplier_id=sup.supplier_id, is_amendment=amendment,
                                title=contract_id, effective_date=results[0].effective_from if results else None,
                                doc_id=doc.doc_id))
        db.flush()
    existing = {(c.section_ref): c for c in db.scalars(select(ContractClause).where(ContractClause.contract_id == contract_id))}
    for r in results:
        data = r.model_dump(exclude={"extraction_method"})
        if r.section_ref in existing:  # update in place: calculations may reference this clause row
            for k, v in data.items():
                setattr(existing[r.section_ref], k, v)
        else:
            db.add(ContractClause(**data, extraction_method=r.extraction_method))


def ingest_upload(db: Session, doc_type: str, filename: str, content: bytes, supplier_id: str | None = None) -> SourceDocument:
    if doc_type not in TYPES:
        raise IngestError(f"Unsupported document type {doc_type}")
    folder, exts = TYPES[doc_type]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)
    if Path(name).suffix.lower() not in exts:
        raise IngestError(f"{doc_type} must be one of {sorted(exts)}")
    if doc_type in ("CONTRACT", "AMENDMENT") and (not supplier_id or db.get(Supplier, supplier_id) is None):
        raise IngestError("A valid supplier_id is required for contracts")
    dest = settings.data_dir / "uploads" / folder / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() or db.scalar(select(SourceDocument).where(SourceDocument.path == str(dest))):
        raise IngestError(f"{name} was already uploaded")
    dest.write_bytes(content)
    doc = SourceDocument(doc_type=doc_type, path=str(dest), supplier_id=supplier_id)
    db.add(doc)
    db.flush()
    _process(db, doc)
    audit(db, "DOCUMENT_UPLOADED", "SourceDocument", str(doc.doc_id), dict(type=doc_type, file=name))
    return doc


def _process(db: Session, doc: SourceDocument) -> None:
    p = Path(doc.path)
    if doc.doc_type == "REFUND_NOTICE":
        _fill_notice(db, p, doc)
    elif doc.doc_type == "INVOICE_PDF":
        _fill_invoice(db, p, doc)
    else:
        _fill_contract(db, p, doc, doc.reference or p.stem, doc.doc_type == "AMENDMENT")


def reprocess_document(db: Session, doc_id: int) -> SourceDocument:
    doc = db.get(SourceDocument, doc_id)
    if doc is None or not Path(doc.path).exists():
        raise IngestError("Document or file not found")
    _process(db, doc)
    audit(db, "DOCUMENT_REPROCESSED", "SourceDocument", str(doc_id), dict(status=doc.extraction_status))
    return doc
