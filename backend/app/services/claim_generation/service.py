"""Module 7 - claim preparation, evidence pack and PDF.

Every number in a claim comes from a RecoveryCalculation (deterministic). Evidence rows are classified as
CONFIRMED_FACT (document evidence), AI_DETECTED (heuristic/AI finding) or ASSUMPTION (unresolved).
The explanation text may be written by an LLM, but only numbers present in the calculation may appear in it.
"""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.models import (Claim, ClaimEvidence, ContractClause, Invoice, InvoiceItem, RecoveryCalculation,
                                RefundMatch, RefundNotification, Supplier, TariffDetection)
from backend.app.services.ai.llm_client import llm
from backend.app.services.recovery_calculation import engine as calc_engine
from backend.app.utils.audit import audit


def _m(x) -> str:
    return "n/a" if x is None else f"INR {Decimal(x):,.2f}"


def _p(x) -> str:
    return "n/a" if x is None else f"{Decimal(x).normalize():f}"


def _facts_numbers(calc: RecoveryCalculation) -> set[str]:
    vals = [calc.original_tariff_amount, calc.supplier_refund_amount, calc.refund_base, calc.entitlement_amount,
            calc.previous_credit, calc.offsets, calc.potential_recovery, calc.eligible_pct]
    out = set()
    for v in vals:
        if v is not None:
            d = Decimal(v)
            out |= {f"{d:,.2f}", f"{d:.2f}", f"{d:,.0f}", f"{d:.0f}", f"{d.normalize():f}"}
    return out


def build_explanation(supplier: str, calc: RecoveryCalculation, clause: ContractClause | None,
                      invoice_no: str | None) -> tuple[str, str]:
    """-> (text, author) where author is 'template' or 'claude'. Numbers are never produced by the model."""
    if calc.potential_recovery is None:
        text = (f"No recovery amount has been calculated for this refund notice from {supplier} "
                f"(status: {calc.status}). " + " ".join(calc.warnings))
        return text, "template"
    template = (
        f"{supplier} reported a customs-duty refund of {_m(calc.supplier_refund_amount)}"
        f"{' relating to invoice ' + invoice_no if invoice_no else ''}. Under "
        f"{clause.contract_id if clause else 'the contract'} (section {clause.section_ref if clause else '?'}, "
        f"page {clause.page_number if clause else '?'}), the buyer is entitled to {_p(calc.eligible_pct)}% of the refund. "
        f"Refund base {_m(calc.refund_base)} x {_p(calc.eligible_pct)}% = {_m(calc.entitlement_amount)}. After deducting "
        f"credits already received ({_m(calc.previous_credit)}) and offsets ({_m(calc.offsets)}), the remaining "
        f"potential recovery is {_m(calc.potential_recovery)}. This figure is a deterministic calculation pending "
        f"human approval; it is not a legal determination.")
    if llm.available:
        facts = dict(supplier=supplier, invoice=invoice_no, refund=str(calc.supplier_refund_amount),
                     refund_base=str(calc.refund_base), pct=_p(calc.eligible_pct),
                     entitlement=str(calc.entitlement_amount), prior_credit=str(calc.previous_credit),
                     offsets=str(calc.offsets), remaining=str(calc.potential_recovery),
                     clause_quote=clause.quote if clause else None)
        txt = llm.complete_text("Write a concise, professional 3-4 sentence explanation of this supplier tariff "
                                "refund claim for a finance reviewer. Use ONLY the figures supplied. Do not "
                                "calculate anything. Do not give legal conclusions.", str(facts))
        if txt:
            allowed = _facts_numbers(calc) | {_p(calc.eligible_pct)}
            nums = re.findall(r"\d[\d,]*\.?\d*", txt)
            ok = all(n.rstrip(".,") in allowed or len(n.rstrip(".,")) <= 2 for n in nums)
            if ok:
                return txt.strip(), llm.mode
    return template, "template"


def claim_id_for(match: RefundMatch) -> str:
    """Stable business key: the same notice item always yields the same claim id across reprocessing."""
    return f"CLM-{match.notice_id.removeprefix('RN-')}-{match.item_index + 1}"


def generate_claim(db: Session, calc: RecoveryCalculation) -> Claim:
    match = db.get(RefundMatch, calc.match_id)
    notice = db.get(RefundNotification, match.notice_id)
    supplier = db.get(Supplier, match.supplier_id) if match.supplier_id else None
    sname = supplier.name if supplier else (notice.supplier_name_raw or "Unknown supplier")
    clause = db.get(ContractClause, calc.clause_pk) if calc.clause_pk else None
    claimable = calc.status in calc_engine.CALCULATED_STATUSES and (calc.potential_recovery or 0) > 0
    cid = claim_id_for(match)
    claim = db.get(Claim, cid)
    if claim is None:
        claim = Claim(claim_id=cid, calc_id=calc.calc_id, match_id=match.match_id)
        db.add(claim)
    else:  # refresh after a reviewer edit: rebuild evidence, keep identity
        db.execute(delete(ClaimEvidence).where(ClaimEvidence.claim_id == cid))
    claim.calc_id, claim.match_id = calc.calc_id, match.match_id
    claim.supplier_id, claim.po_number, claim.invoice_no = match.supplier_id, match.po_number, match.invoice_no
    claim.status = "Pending Review" if claimable else "Draft"
    claim.estimated_amount = calc.potential_recovery if claimable else None
    claim.blocking_reasons = [] if claimable else (calc.warnings or [f"Calculation status {calc.status}"])
    claim.explanation, author = build_explanation(sname, calc, clause, match.invoice_no)
    claim.summary = (f"{claim.claim_id} | {sname} | PO {match.po_number or '-'} | Invoice {match.invoice_no or '-'} | "
                     f"Potential recovery {_m(calc.potential_recovery)} | calc status {calc.status}")
    db.flush()

    ev: list[ClaimEvidence] = []

    def add(fc, label, value, doc=None, ref=None):
        ev.append(ClaimEvidence(claim_id=claim.claim_id, fact_class=fc, label=label, value=str(value),
                                source_doc=doc, source_ref=ref))

    notice_file = Path(notice.items[0].get("source", "")).name if notice.items else notice.notice_id
    add("CONFIRMED_FACT", "Refund notice", f"{notice.refund_reference or notice.notice_id} dated {notice.notice_date}",
        notice.notice_id, notice_file)
    add("CONFIRMED_FACT", "Supplier refund amount (per notice)", _m(calc.supplier_refund_amount), notice.notice_id,
        notice_file)
    if match.invoice_no:
        inv = db.get(Invoice, match.invoice_no)
        line = db.scalar(select(InvoiceItem).where(InvoiceItem.invoice_no == match.invoice_no,
                                                   InvoiceItem.line_no == match.line_no))
        add("CONFIRMED_FACT", "Invoice / PO", f"{match.invoice_no} / PO {match.po_number}, dated {inv.invoice_date}",
            inv.pdf_path, f"{match.invoice_no}")
        if line:
            add("CONFIRMED_FACT", "Material", f"{match.material_id} - {line.description}, qty {line.quantity}",
                inv.pdf_path, f"line {line.line_no}")
        dets = db.scalars(select(TariffDetection).where(TariffDetection.invoice_no == match.invoice_no,
                                                        TariffDetection.related_line_no == match.line_no)).all()
        dets += db.scalars(select(TariffDetection).where(TariffDetection.invoice_no == match.invoice_no,
                                                         TariffDetection.line_no == match.line_no,
                                                         TariffDetection.status != "NO_TARIFF_EVIDENCE")).all()
        for d in dets:
            if d.confirmed:
                add("CONFIRMED_FACT", "Original tariff charge (explicit)", _m(d.identified_amount), inv.pdf_path,
                    d.evidence_source)
            else:
                add("AI_DETECTED", f"Tariff indicator: {d.status}", d.reason, inv.pdf_path, d.evidence_source)
    if clause:
        add("CONFIRMED_FACT", "Contract clause (verbatim)", f'"{clause.quote}"' if clause.quote else "(none found)",
            clause.contract_id, f"section {clause.section_ref}, page {clause.page_number}")
        add("CONFIRMED_FACT" if clause.refund_pct is not None else "AI_DETECTED", "Refund-sharing percentage",
            f"{_p(clause.refund_pct)}% (explicit in clause)" if clause.refund_pct is not None else "not stated",
            clause.contract_id, f"section {clause.section_ref}")
        add("AI_DETECTED", "Clause interpretation (automated, not legal advice)", clause.interpretation,
            clause.contract_id, clause.extraction_method)
    for no in calc.credit_note_nos:
        add("CONFIRMED_FACT", "Previously received credit note", no, "credit_notes.csv", no)
    for s in calc.steps:
        add("CONFIRMED_FACT", f"Calculation: {s['label']}", f"{s['formula']} = {s['value']}", "recovery_calculations",
            f"calc {calc.calc_id}")
    for w in calc.warnings:
        add("ASSUMPTION", "Unresolved item / assumption", w)
    add("AI_DETECTED" if author != "template" else "CONFIRMED_FACT",
        "Claim explanation", f"({author}-written; numbers verified against calculation)" if author != "template"
        else "(template-generated from calculation)", "recovery_calculations", f"calc {calc.calc_id}")
    db.add_all(ev)
    audit(db, "CLAIM_GENERATED", "Claim", claim.claim_id, dict(calc_id=calc.calc_id, status=claim.status))
    db.flush()
    return claim


# --------------------------------------------------------------------------- PDF
def build_claim_pdf(db: Session, claim_id: str) -> Path:
    claim = db.get(Claim, claim_id)
    calc = db.get(RecoveryCalculation, claim.calc_id)
    sup = db.get(Supplier, claim.supplier_id) if claim.supplier_id else None
    out = settings.generated_dir / "claims" / f"{claim_id}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm, title=claim_id)
    story = [Paragraph(f"Supplier Tariff Refund Recovery Claim - {claim_id}", ss["Title"]),
             Paragraph(f"Status: <b>{claim.status}</b>"
                       + ("  (NOT APPROVED - draft for review)" if claim.status in ("Draft", "Pending Review") else ""),
                       body), Spacer(1, 6)]
    hdr = [["Supplier", f"{sup.name if sup else '-'} ({claim.supplier_id or '-'})"],
           ["Purchase order", claim.po_number or "-"], ["Invoice", claim.invoice_no or "-"],
           ["Original tariff charge", _m(calc.original_tariff_amount)],
           ["Supplier refund amount", _m(calc.supplier_refund_amount)],
           ["Refund-sharing percentage", f"{_p(calc.eligible_pct)}%" if calc.eligible_pct is not None else "not established"],
           ["Entitlement", _m(calc.entitlement_amount)], ["Previously received credit", _m(calc.previous_credit)],
           ["Potential recovery", _m(calc.potential_recovery)], ["Calculation status", calc.status]]
    t = Table(hdr, colWidths=[55 * mm, 115 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 9),
                           ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke)]))
    story += [t, Spacer(1, 8), Paragraph("<b>Explanation</b>", body), Paragraph(claim.explanation or "", body),
              Spacer(1, 6), Paragraph(f"<b>Calculation formula:</b> {calc.formula or 'n/a'}", body), Spacer(1, 8)]
    for fc, title in (("CONFIRMED_FACT", "Confirmed facts (document-evidenced / deterministic)"),
                      ("AI_DETECTED", "AI-detected possibilities (not confirmed)"),
                      ("ASSUMPTION", "Unresolved assumptions / open items")):
        rows = [[Paragraph(e.label, body), Paragraph(e.value[:700], body), Paragraph(f"{e.source_doc or ''}<br/>{e.source_ref or ''}", body)]
                for e in claim.evidence if e.fact_class == fc]
        if rows:
            story.append(Paragraph(f"<b>{title}</b>", body))
            tt = Table([["Item", "Value", "Source"]] + rows, colWidths=[45 * mm, 85 * mm, 40 * mm], repeatRows=1)
            tt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey), ("FONTSIZE", (0, 0), (-1, 0), 8),
                                    ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story += [tt, Spacer(1, 8)]
    doc.build(story)
    try:
        claim.pdf_path = str(out.relative_to(settings.project_root))
    except ValueError:  # isolated evaluation runs write outside the project tree
        claim.pdf_path = str(out)
    return out
