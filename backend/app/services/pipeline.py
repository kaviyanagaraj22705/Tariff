"""Orchestrates the end-to-end process on top of the database. Each stage is independently callable."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.adapters.mock_sap import MockSAPAdapter
from backend.app.adapters.sap.base import SAPAdapter
from backend.app.core.config import settings
from backend.app.core.logging import get_logger
from backend.app.models import (AuditLog, Base, Claim, ClaimEvidence, ContractClause, CreditNote, GoodsReceipt,
                                HumanReview, RecoveryLedger,
                                Invoice, InvoiceItem, Material, PurchaseOrder, PurchaseOrderItem, RecoveryCalculation,
                                RefundMatch, RefundNotification, SourceDocument, Supplier, SupplierContract,
                                TariffDetection)
from backend.app.services.claim_generation.service import build_claim_pdf, generate_claim
from backend.app.services.recovery_tracking.ledger import ensure_ledger
from backend.app.services.contract_analysis.analyzer import analyze_contract
from backend.app.services.document_extraction.invoice_parser import parse_invoice_pdf
from backend.app.services.document_extraction.notice_parser import parse_notice
from backend.app.services.recovery_calculation import engine as calc
from backend.app.services.refund_matching import matcher
from backend.app.services.tariff_detection import detector
from backend.app.utils.audit import audit
from backend.app.utils.normalize import parse_date

log = get_logger(__name__)
TARIFF_CREDIT_REASON = "TARIFF_REFUND_SHARE"


def reset_schema(db: Session) -> None:
    db.commit()
    bind = db.get_bind()
    Base.metadata.drop_all(bind)
    Base.metadata.create_all(bind)


# --------------------------------------------------------------------------- stage 0: SAP-like data
def load_sap_data(db: Session, adapter: SAPAdapter) -> dict:
    for s in adapter.get_suppliers():
        db.add(Supplier(**s))
    db.flush()  # parents before children: FK order is enforced by PostgreSQL
    for m in adapter.get_materials():
        db.add(Material(**m))
    db.flush()
    for p in adapter.get_purchase_orders():
        db.add(PurchaseOrder(**p))
    db.flush()
    for it in adapter.get_purchase_order_items():
        db.add(PurchaseOrderItem(**it))
    for iv in adapter.get_invoices():
        lines = iv.pop("lines")
        inv = Invoice(**iv)
        inv.items = [InvoiceItem(**l) for l in lines]
        db.add(inv)
    for gr in adapter.get_goods_receipts():
        db.add(GoodsReceipt(**gr))
    seen, dups = set(), 0
    for cn in adapter.get_credit_notes():  # exports may repeat rows: a credit note number loads once
        if cn["credit_note_no"] in seen:
            dups += 1
            continue
        seen.add(cn["credit_note_no"])
        db.add(CreditNote(**cn))
    db.flush()
    info = dict(duplicate_credit_note_rows_skipped=dups, adapter=adapter.name)
    audit(db, "SAP_DATA_LOADED", "Dataset", "all", info)
    return info


# --------------------------------------------------------------------------- stage 1: documents
def ingest_documents(db: Session, data_dir: Path | None = None) -> dict:
    from backend.app.services.feedback.learned import load_learned
    learned = load_learned(db)
    data_dir = Path(data_dir or settings.data_dir)
    suppliers = [dict(supplier_id=s.supplier_id, name=s.name,
                      aliases=[*(s.aliases or []), *learned.aliases.get(s.supplier_id, [])]) for s in db.scalars(select(Supplier))]
    names = {s["supplier_id"]: s["name"] for s in suppliers}
    stats = dict(contracts=0, clauses=0, invoices=0, invoice_mismatches=0, notices=0, notices_needing_review=0)

    # contracts + amendments
    idx = json.loads((data_dir / "contracts" / "contracts_index.json").read_text(encoding="utf-8"))
    for c in idx:
        path = data_dir / c["file"]
        doc = SourceDocument(doc_type="AMENDMENT" if c["is_amendment"] else "CONTRACT", path=str(path),
                             supplier_id=c["supplier_id"], reference=c["contract_id"], extraction_method="rules")
        results = analyze_contract(path, c["contract_id"], c["supplier_id"], names[c["supplier_id"]],
                                   parse_date(c["effective_date"]))
        doc.page_count = max((r.page_number or 1) for r in results)
        doc.extraction_status = "NEEDS_REVIEW" if any(r.review_recommendation == "HUMAN_REVIEW_REQUIRED"
                                                      for r in results) else "OK"
        doc.extracted = dict(clauses=[r.model_dump(mode="json") for r in results])
        doc.extraction_method = results[0].extraction_method if results else "rules"
        db.add(doc)
        db.flush()
        db.add(SupplierContract(contract_id=c["contract_id"], supplier_id=c["supplier_id"],
                                parent_contract_id=c["parent_contract_id"], is_amendment=c["is_amendment"],
                                title=c["title"], effective_date=parse_date(c["effective_date"]), doc_id=doc.doc_id))
        db.flush()
        for r in results:
            db.add(ContractClause(**r.model_dump(exclude={"extraction_method"}), extraction_method=r.extraction_method))
            stats["clauses"] += 1
        stats["contracts"] += 1
        audit(db, "CONTRACT_ANALYSED", "Contract", c["contract_id"], dict(clauses=len(results)))

    # invoice PDFs: extract, then cross-validate against the SAP export
    for pdf in sorted((data_dir / "invoices" / "pdf").glob("*.pdf")):
        ext = parse_invoice_pdf(pdf)
        inv = db.get(Invoice, ext.invoice_no) if ext.invoice_no else None
        issues = list(ext.issues)
        if inv is None:
            issues.append("invoice not found in SAP data")
        else:
            if ext.total is not None and abs(ext.total - inv.total_amount) > Decimal("0.5"):
                issues.append(f"PDF total {ext.total} != SAP total {inv.total_amount}")
            if len(ext.lines) != len(inv.items):
                issues.append(f"PDF has {len(ext.lines)} lines, SAP has {len(inv.items)}")
            if ext.po_number != inv.po_number:
                issues.append("PO number differs between PDF and SAP")
        stats["invoices"] += 1
        stats["invoice_mismatches"] += bool(issues)
        db.add(SourceDocument(doc_type="INVOICE_PDF", path=str(pdf), supplier_id=ext.supplier_id,
                              reference=ext.invoice_no, page_count=ext.page_count,
                              extraction_status="NEEDS_REVIEW" if issues else "OK", extraction_method=ext.method,
                              extracted=json.loads(ext.model_dump_json()), issues=issues))
    db.flush()

    # refund notices
    for f in sorted((data_dir / "refund_notifications").iterdir()):
        if f.suffix.lower() not in (".eml", ".txt"):
            continue
        n = parse_notice(f, suppliers)
        doc = SourceDocument(doc_type="REFUND_NOTICE", path=str(f), supplier_id=n.supplier_id,
                             reference=n.refund_reference, extraction_method=n.method,
                             extraction_status=n.status, extracted=json.loads(n.model_dump_json()),
                             issues=n.missing_fields + n.ambiguity_notes)
        db.add(doc)
        db.flush()
        db.add(RefundNotification(
            notice_id=n.notice_id, supplier_id=n.supplier_id, supplier_name_raw=n.supplier_name_raw,
            refund_reference=n.refund_reference, notice_date=n.notice_date, currency=n.currency,
            total_refund_amount=n.total_refund_amount, contract_ref=n.contract_ref, period_start=n.period_start,
            period_end=n.period_end, items=[json.loads(i.model_dump_json()) for i in n.items],
            missing_fields=n.missing_fields, ambiguity_notes=n.ambiguity_notes, doc_id=doc.doc_id))
        stats["notices"] += 1
        stats["notices_needing_review"] += n.status != "OK"
        audit(db, "NOTICE_EXTRACTED", "RefundNotification", n.notice_id, dict(status=n.status, method=n.method))
    db.flush()
    return stats


# --------------------------------------------------------------------------- stage 2: detection
def run_detection(db: Session) -> dict:
    from backend.app.services.feedback.learned import load_learned
    learned = load_learned(db)
    db.execute(delete(TariffDetection))
    ddp_suppliers = {c.supplier_id for c in db.scalars(select(ContractClause).where(ContractClause.category == "DDP_TERMS"))}
    inputs = []
    for inv in db.scalars(select(Invoice)):
        for l in inv.items:
            inputs.append(detector.LineIn(
                invoice_no=inv.invoice_no, supplier_id=inv.supplier_id, invoice_date=inv.invoice_date,
                incoterm=inv.incoterm, line_no=l.line_no, line_type=l.line_type, material_id=l.material_id,
                description=l.description, quantity=l.quantity, unit_price=l.unit_price, line_amount=l.line_amount,
                ref_line_no=l.ref_line_no, source=f"{inv.pdf_path or inv.invoice_no} line {l.line_no}"))
    dets = detector.detect(inputs, ddp_suppliers, learned=learned)
    for d in dets:
        db.add(TariffDetection(invoice_no=d.invoice_no, line_no=d.line_no, supplier_id=d.supplier_id,
                               material_id=d.material_id, related_line_no=d.related_line_no, status=d.status,
                               method=d.method, identified_amount=d.identified_amount,
                               indicator_amount=d.indicator_amount, confidence=d.confidence,
                               evidence_source=d.evidence_source, reason=d.reason, details=d.details,
                               confirmed=d.confirmed))
    db.flush()
    counts: dict[str, int] = {}
    for d in dets:
        counts[d.status] = counts.get(d.status, 0) + 1
    audit(db, "TARIFF_DETECTION_RUN", "Dataset", "all", counts)
    return counts


# --------------------------------------------------------------------------- stage 3: matching
def _confirmed_tariff(db: Session) -> dict[tuple[str, int], Decimal]:
    out: dict[tuple[str, int], Decimal] = {}
    for d in db.scalars(select(TariffDetection).where(TariffDetection.confirmed.is_(True))):
        if d.related_line_no is not None and d.identified_amount is not None:
            k = (d.invoice_no, d.related_line_no)
            out[k] = out.get(k, Decimal("0")) + d.identified_amount
    return out


def _candidates(db: Session, supplier_id: str, tariffs: dict) -> list[matcher.Candidate]:
    rows = db.execute(select(InvoiceItem, Invoice).join(Invoice).where(
        Invoice.supplier_id == supplier_id, InvoiceItem.line_type == "MATERIAL")).all()
    return [matcher.Candidate(supplier_id, inv.invoice_no, inv.po_number, it.line_no, it.material_id, it.quantity,
                              inv.invoice_date, tariffs.get((inv.invoice_no, it.line_no))) for it, inv in rows]


def protected_ids(db: Session) -> tuple[set[str], set[int], set[int]]:
    """Claims that carry a human decision are never rebuilt by reprocessing (audit/feedback integrity)."""
    cids = set(db.scalars(select(HumanReview.claim_id).distinct()))
    claims = db.scalars(select(Claim).where(Claim.claim_id.in_(cids))).all() if cids else []
    return cids, {c.match_id for c in claims}, {c.calc_id for c in claims}


def _clear_claims(db: Session) -> None:
    cids, _, _ = protected_ids(db)
    doomed = [c for c in db.scalars(select(Claim.claim_id)) if c not in cids]
    if doomed:
        db.execute(delete(RecoveryLedger).where(RecoveryLedger.claim_id.in_(doomed)))
        db.execute(delete(ClaimEvidence).where(ClaimEvidence.claim_id.in_(doomed)))
        db.execute(delete(Claim).where(Claim.claim_id.in_(doomed)))


def _clear_calculations(db: Session) -> None:
    _clear_claims(db)
    _, _, calc_ids = protected_ids(db)
    q = delete(RecoveryCalculation)
    if calc_ids:
        q = q.where(RecoveryCalculation.calc_id.not_in(calc_ids))
    db.execute(q)


def run_matching(db: Session) -> dict:
    _clear_calculations(db)  # FK order: ledger/evidence -> claims -> calculations -> matches
    _, keep_matches, _ = protected_ids(db)
    q = delete(RefundMatch)
    if keep_matches:
        q = q.where(RefundMatch.match_id.not_in(keep_matches))
    db.execute(q)
    kept_keys = {(m.notice_id, m.item_index) for m in db.scalars(select(RefundMatch))}
    tariffs = _confirmed_tariff(db)
    counts: dict[str, int] = {}
    for n in db.scalars(select(RefundNotification).order_by(RefundNotification.notice_id)):
        items = n.items or [{}]
        for idx, raw in enumerate(items):
            if (n.notice_id, idx) in kept_keys:
                continue  # protected: a reviewed claim depends on this match
            item = matcher.ItemIn(invoice_no_raw=raw.get("invoice_no_raw"), po_number=raw.get("po_number"),
                                  material_id=raw.get("material_id"),
                                  quantity=Decimal(str(raw["quantity"])) if raw.get("quantity") else None,
                                  refund_amount=Decimal(str(raw["refund_amount"])) if raw.get("refund_amount") else None)
            if n.supplier_id is None:
                res = matcher.MatchResult(matcher.NO_MATCH, 0.0, None, ["Supplier could not be identified"])
            else:
                res = matcher.match_item(item, _candidates(db, n.supplier_id, tariffs), n.notice_date,
                                         (n.period_start, n.period_end))
            c = res.chosen
            contract_id = n.contract_ref
            if not contract_id and n.supplier_id:
                contract_id = db.scalar(select(SupplierContract.contract_id).where(
                    SupplierContract.supplier_id == n.supplier_id, SupplierContract.is_amendment.is_(False)))
            keep = res.status in (matcher.EXACT, matcher.STRONG, matcher.POSSIBLE, matcher.AMBIGUOUS)
            db.add(RefundMatch(
                notice_id=n.notice_id, item_index=idx, supplier_id=n.supplier_id,
                po_number=c.po_number if (c and keep) else None, invoice_no=c.invoice_no if (c and keep) else None,
                line_no=c.line_no if (c and keep) else None, material_id=c.material_id if (c and keep) else item.material_id,
                contract_id=contract_id, score=res.score, status=res.status, rationale=res.rationale,
                alternatives=res.alternatives, refund_amount=item.refund_amount, refund_qty=item.quantity,
                accepted=res.accepted))
            counts[res.status] = counts.get(res.status, 0) + 1
    db.flush()
    audit(db, "REFUND_MATCHING_RUN", "Dataset", "all", counts)
    return counts


# --------------------------------------------------------------------------- stage 4: calculation
def calc_input_for_match(db: Session, m: RefundMatch) -> calc.CalcInput:
    clauses = [calc.ClauseIn(c.clause_pk, c.contract_id, c.category, c.refund_pct, float(c.confidence),
                             c.effective_from, c.conditions or [], c.exclusions or [], c.quote, c.section_ref,
                             c.page_number)
               for c in db.scalars(select(ContractClause).where(ContractClause.supplier_id == m.supplier_id))] \
        if m.supplier_id else []
    inv = db.get(Invoice, m.invoice_no) if m.invoice_no else None
    line = db.scalar(select(InvoiceItem).where(InvoiceItem.invoice_no == m.invoice_no,
                                               InvoiceItem.line_no == m.line_no)) if inv else None
    gr = db.scalar(select(GoodsReceipt).where(GoodsReceipt.po_number == m.po_number,
                                              GoodsReceipt.item_no == m.line_no)) if inv else None
    mat = db.get(Material, m.material_id) if m.material_id else None
    credits = []
    if inv:
        credits = [(c.credit_note_no, c.amount) for c in db.scalars(select(CreditNote).where(
            CreditNote.invoice_no == inv.invoice_no, CreditNote.reason_code == TARIFF_CREDIT_REASON,
            CreditNote.reconciled_claim_id.is_(None)))]
    tariff = _confirmed_tariff(db).get((m.invoice_no, m.line_no)) if inv else None
    notice = db.get(RefundNotification, m.notice_id)
    src_item = (notice.items[m.item_index] if notice.items and m.item_index < len(notice.items) else {})
    return calc.CalcInput(
        match_accepted=m.accepted or m.reviewer_corrected, clause=calc.select_clause(clauses, inv.invoice_date if inv else None),
        refund_amount=m.refund_amount, invoice_qty=line.quantity if line else None, notice_qty=m.refund_qty,
        gr_qty=gr.quantity if gr else None, confirmed_tariff=tariff, prior_credits=credits,
        invoice_paid=(inv.payment_status == "PAID") if inv else None, gr_date=gr.gr_date if gr else None,
        material_category=mat.category if mat else None,
        sources=dict(refund=src_item.get("source") or notice.notice_id, qty=f"{m.invoice_no} line {m.line_no}",
                     tariff=f"{m.invoice_no} charge line(s) referencing line {m.line_no}",
                     credits=", ".join(n for n, _ in credits)))


def run_calculations(db: Session) -> dict:
    _clear_calculations(db)
    counts: dict[str, int] = {}
    _, _, keep_calcs = protected_ids(db)
    done = {c.match_id for c in db.scalars(select(RecoveryCalculation))}
    for m in db.scalars(select(RefundMatch).order_by(RefundMatch.match_id)):
        if m.match_id in done:
            continue
        inp = calc_input_for_match(db, m)
        r = calc.calculate(inp)
        db.add(RecoveryCalculation(
            match_id=m.match_id, status=r.status, original_tariff_amount=r.original_tariff_amount,
            supplier_refund_amount=r.supplier_refund_amount, eligible_qty=r.eligible_qty, refund_base=r.refund_base,
            eligible_pct=r.eligible_pct, entitlement_amount=r.entitlement_amount, previous_credit=r.previous_credit,
            offsets=r.offsets, potential_recovery=r.potential_recovery, formula=r.formula, steps=r.steps,
            inputs=r.inputs, warnings=r.warnings, source_refs=[inp.sources], clause_pk=inp.clause.clause_pk if inp.clause else None,
            credit_note_nos=r.credit_note_nos))
        counts[r.status] = counts.get(r.status, 0) + 1
    db.flush()
    audit(db, "RECOVERY_CALCULATION_RUN", "Dataset", "all", counts)
    return counts


# --------------------------------------------------------------------------- stage 5: claims
def run_claims(db: Session) -> dict:
    _clear_claims(db)
    db.flush()
    existing = {c.calc_id for c in db.scalars(select(Claim))}
    n = 0
    for c in db.scalars(select(RecoveryCalculation).order_by(RecoveryCalculation.calc_id)).all():
        if c.calc_id in existing:
            continue
        claim = generate_claim(db, c)
        build_claim_pdf(db, claim.claim_id)
        ensure_ledger(db, claim)
        n += 1
    db.flush()
    return dict(claims=n)


def recalculate_match(db: Session, match: RefundMatch, overrides: dict | None = None) -> RecoveryCalculation:
    """Re-run the deterministic engine for one match with reviewer-justified overrides, update calc + claim."""
    inp = calc_input_for_match(db, match)
    ov = overrides or {}
    if "offsets" in ov:
        inp.offsets = Decimal(str(ov["offsets"]))
    if "refund_amount" in ov:
        inp.refund_amount = Decimal(str(ov["refund_amount"]))
    if "refund_pct" in ov and inp.clause is not None:
        inp.clause.refund_pct = Decimal(str(ov["refund_pct"]))
        if inp.clause.category not in ("EXPLICIT_REFUND_SHARING", "CONDITIONAL_REFUND_SHARING"):
            inp.clause.category = "EXPLICIT_REFUND_SHARING"  # reviewer-confirmed entitlement (recorded)
        inp.clause.confidence = max(inp.clause.confidence, settings.review_confidence_threshold)
    r = calc.calculate(inp)
    row = db.scalar(select(RecoveryCalculation).where(RecoveryCalculation.match_id == match.match_id))
    if row is None:
        row = RecoveryCalculation(match_id=match.match_id, status=r.status)
        db.add(row)
    row.status, row.original_tariff_amount = r.status, r.original_tariff_amount
    row.supplier_refund_amount, row.eligible_qty, row.refund_base = r.supplier_refund_amount, r.eligible_qty, r.refund_base
    row.eligible_pct, row.entitlement_amount, row.previous_credit = r.eligible_pct, r.entitlement_amount, r.previous_credit
    row.offsets, row.potential_recovery, row.formula, row.steps = r.offsets, r.potential_recovery, r.formula, r.steps
    row.inputs = {**r.inputs, "reviewer_overrides": ov}
    row.warnings, row.source_refs = r.warnings, [inp.sources]
    row.clause_pk = inp.clause.clause_pk if inp.clause else None
    row.credit_note_nos = r.credit_note_nos
    db.flush()
    claim = generate_claim(db, row)
    build_claim_pdf(db, claim.claim_id)
    ensure_ledger(db, claim)
    return row


def reprocess(db: Session) -> dict:
    """Rebuild derived data from current inputs. Reviewed claims, reviews, feedback, ledger and audit history are kept."""
    out = dict(detection=run_detection(db), matching=run_matching(db), calculation=run_calculations(db),
               claims=run_claims(db))
    cids, _, _ = protected_ids(db)
    out["protected_claims"] = sorted(cids)
    audit(db, "REPROCESS", "Dataset", "all", out)
    return out


def run_full_pipeline(db: Session, regenerate_data: bool = False, adapter: SAPAdapter | None = None,
                      data_dir: Path | None = None, rules: list[dict] | None = None) -> dict:
    """`rules` (exported learned rules) are re-inserted after the schema reset so a run can be evaluated with them."""
    if regenerate_data:
        from backend.app.services.sample_data.generator import generate_all
        generate_all(data_dir)
    reset_schema(db)
    if rules:
        from backend.app.services.feedback.learned import import_rules
        import_rules(db, rules)
    summary: dict = {}
    summary["sap"] = load_sap_data(db, adapter or MockSAPAdapter(data_dir))
    summary["documents"] = ingest_documents(db, data_dir)
    summary["detection"] = run_detection(db)
    summary["matching"] = run_matching(db)
    summary["calculation"] = run_calculations(db)
    summary["claims"] = run_claims(db)
    db.commit()
    log.info("Pipeline complete: %s", summary)
    return summary
