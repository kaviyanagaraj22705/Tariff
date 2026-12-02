"""Measures pipeline output against data/evaluation/ground_truth.json (written by the data generator).

These numbers are MEASURED on the synthetic dataset. They demonstrate correctness on that dataset only and must not
be presented as production accuracy.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.models import (Claim, ClaimEvidence, ContractClause, RecoveryCalculation, RefundMatch,
                                TariffDetection)
from backend.app.services.tariff_detection import detector

TARGETS = {
    "explicit_tariff_recall": (0.95, ">="),
    "hidden_tariff_recall": (0.80, ">="),
    "clause_extraction_accuracy": (0.90, ">="),
    "refund_matching_accuracy": (0.95, ">="),
    "calculation_correctness": (1.00, ">="),
    "claims_with_complete_source_links": (1.00, ">="),
    "unapproved_supplier_communications_sent": (0, "=="),
}


def load_truth(path: Path | None = None) -> dict:
    p = path or settings.data_dir / "evaluation" / "ground_truth.json"
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _ratio(hit: int, total: int) -> float:
    return hit / total if total else 1.0


def evaluate(db: Session, truth: dict | None = None) -> dict:
    truth = truth or load_truth()
    dets = db.scalars(select(TariffDetection)).all()
    by_line: dict[tuple[str, int], set[str]] = {}
    for d in dets:
        by_line.setdefault((d.invoice_no, d.line_no), set()).add(d.status)
    res: dict = {}

    def recall(lines, status):
        hit = sum(1 for inv, ln in lines if status in by_line.get((inv, ln), set()))
        return hit, len(lines)

    h, t = recall(truth["explicit_charge_lines"], detector.EXPLICIT)
    res["explicit_tariff_recall"] = dict(value=_ratio(h, t), detail=f"{h}/{t}")
    fp = sum(1 for inv, ln in truth["decoy_charge_lines"] if detector.EXPLICIT in by_line.get((inv, ln), set()))
    fp += sum(1 for inv, ln in truth["hidden_charge_lines"] if detector.EXPLICIT in by_line.get((inv, ln), set()))
    res["explicit_false_positives"] = dict(value=fp, detail="decoy/hidden lines wrongly called explicit")
    h, t = recall(truth["hidden_charge_lines"], detector.HIDDEN)
    res["hidden_tariff_recall"] = dict(value=_ratio(h, t), detail=f"{h}/{t}")
    fp = sum(1 for inv, ln in truth["decoy_charge_lines"] if detector.HIDDEN in by_line.get((inv, ln), set()))
    res["hidden_false_positives"] = dict(value=fp, detail="freight decoys wrongly flagged hidden")
    h, t = recall(truth["anomaly_lines"], detector.ANOMALY)
    res["price_anomaly_recall"] = dict(value=_ratio(h, t), detail=f"{h}/{t}")
    fp = sum(1 for inv, ln in truth["no_evidence_lines"] if detector.ANOMALY in by_line.get((inv, ln), set()))
    res["price_anomaly_false_positives"] = dict(value=fp, detail="drift-only lines wrongly flagged")
    ddp_lines = [(d.invoice_no, d.line_no) for d in dets if d.invoice_no in truth["ddp_invoices"]
                 and d.status != detector.NONE and d.status in (detector.DDP,)]
    res["ddp_flagged_lines"] = dict(value=len(ddp_lines), detail="material lines on DDP invoices flagged for review")

    # clause extraction accuracy (category + pct + section + page for the primary refund-relevant clause)
    ok = tot = 0
    clause_detail = []
    for cid, exp in truth["clauses"].items():
        rows = [c for c in db.scalars(select(ContractClause).where(ContractClause.contract_id == cid))
                if c.category != "DDP_TERMS"]
        tot += 1
        got = rows[0] if rows else None
        good = bool(got) and got.category == exp["category"] and \
            ((got.refund_pct is None and exp["pct"] is None) or
             (got.refund_pct is not None and exp["pct"] is not None and Decimal(got.refund_pct) == Decimal(exp["pct"]))) \
            and got.section_ref == exp["section"] and got.page_number == exp["page"]
        ok += good
        clause_detail.append(f"{cid}:{'OK' if good else 'FAIL'}")
    res["clause_extraction_accuracy"] = dict(value=_ratio(ok, tot), detail=", ".join(clause_detail))

    # refund -> invoice line matching accuracy
    ok = tot = 0
    for nid, exp in truth["notices"].items():
        matches = db.scalars(select(RefundMatch).where(RefundMatch.notice_id == nid).order_by(RefundMatch.item_index)).all()
        for i, e in enumerate(exp["expect"]):
            tot += 1
            m = matches[i] if i < len(matches) else None
            if m is None:
                continue
            if e["status"] in ("AMBIGUOUS", "NO_MATCH"):
                ok += (m.status == e["status"] and not m.accepted)
            else:
                ok += (m.invoice_no == e["invoice_no"] and m.line_no == e["line_no"] and m.status == e["status"])
    res["refund_matching_accuracy"] = dict(value=_ratio(ok, tot), detail=f"{ok}/{tot} notice items")

    # notice extraction accuracy: supplier resolved correctly AND total refund amount read correctly
    from backend.app.models import RefundNotification
    ok = tot = 0
    for nid, exp in truth["notices"].items():
        n = db.get(RefundNotification, nid)
        tot += 1
        if n and n.supplier_id == exp["supplier_id"] and (
                exp.get("total") is None or (n.total_refund_amount is not None
                                             and Decimal(n.total_refund_amount) == Decimal(exp["total"]))):
            ok += 1
    res["notice_extraction_accuracy"] = dict(value=_ratio(ok, tot), detail=f"{ok}/{tot} notices (supplier and total)")

    # calculation correctness: demo scenario exact + independent recomputation of every calculated row
    demo = truth["demo"]
    cl = db.scalar(select(Claim).where(Claim.invoice_no == demo["invoice_no"]))
    calc = db.get(RecoveryCalculation, cl.calc_id) if cl else None
    checks = 0
    good = 0
    if calc:
        for got, want in ((calc.original_tariff_amount, demo["tariff"]), (calc.supplier_refund_amount, demo["supplier_refund"]),
                          (calc.eligible_pct, demo["pct"]), (calc.previous_credit, demo["prior_credit"]),
                          (calc.entitlement_amount, demo["entitlement"]), (calc.potential_recovery, demo["potential_recovery"])):
            checks += 1
            good += got is not None and Decimal(got) == Decimal(want)
    for c in db.scalars(select(RecoveryCalculation).where(RecoveryCalculation.entitlement_amount.is_not(None))):
        checks += 1
        recomputed = max(Decimal("0"), (Decimal(c.entitlement_amount) - Decimal(c.previous_credit) - Decimal(c.offsets)))
        base_ok = (Decimal(c.refund_base) * Decimal(c.eligible_pct) / 100).quantize(Decimal("0.01")) == Decimal(c.entitlement_amount)
        good += (recomputed.quantize(Decimal("0.01")) == Decimal(c.potential_recovery) and base_ok)
    res["calculation_correctness"] = dict(value=_ratio(good, checks), detail=f"{good}/{checks} checks")

    # traceability: every CONFIRMED_FACT evidence row carries a source document
    claims = db.scalars(select(Claim)).all()
    complete = 0
    for c in claims:
        facts = [e for e in db.scalars(select(ClaimEvidence).where(ClaimEvidence.claim_id == c.claim_id,
                                                                  ClaimEvidence.fact_class == "CONFIRMED_FACT"))]
        complete += bool(facts) and all(e.source_doc for e in facts)
    res["claims_with_complete_source_links"] = dict(value=_ratio(complete, len(claims)), detail=f"{complete}/{len(claims)}")

    from backend.app.services.recovery_tracking.ledger import NEEDS_APPROVAL, has_approval
    sent = sum(1 for c in claims if c.status in NEEDS_APPROVAL and not has_approval(db, c.claim_id))
    res["unapproved_supplier_communications_sent"] = dict(value=sent, detail="claims past approval with no APPROVE review row")
    for k, (target, op) in TARGETS.items():
        v = res[k]["value"]
        res[k]["target"] = f"{op} {target}"
        res[k]["met"] = (v >= target) if op == ">=" else (v == target)
    return res


def write_report(results: dict, out: Path | None = None) -> Path:
    out = out or settings.generated_dir / "reports" / "evaluation_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Evaluation report (synthetic dataset)", "",
             "Measured against `data/evaluation/ground_truth.json`. Valid for the synthetic data only.", "",
             "| Metric | Target | Actual | Met | Detail |", "|---|---:|---:|:---:|---|"]
    for k, v in results.items():
        val = f"{v['value']:.1%}" if isinstance(v["value"], float) else str(v["value"])
        lines.append(f"| {k} | {v.get('target', '-')} | {val} | {'yes' if v.get('met') else ('no' if 'met' in v else '-')} | {v['detail']} |")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out
