"""Phase 3 learning loop - deterministic and inspectable.

Reviewer corrections are consolidated into stored rules (table `learned_rules`):
  EXPLICIT_TERM / HIDDEN_TERM / EXCLUDE_TERM   charge-description phrases (need >= MIN_SUPPORT distinct lines)
  SUPPLIER_ALIAS                               a notice supplier name a reviewer mapped to a supplier (support 1 is enough:
                                               it is an exact-string identity, not a statistical claim)
Conflicting corrections for the same phrase mark the rule CONFLICT and it is not applied. Every rule can be disabled.
Nothing here calls an LLM, and learned rules never touch the recovery calculation - they only change what the
detector flags and which supplier a notice is attributed to, both of which still pass through human review.

Improvement is reported only from `compare_on_holdout`, which runs the whole pipeline on a dataset that was not used
to derive the rules, once without and once with the rules.
"""
from __future__ import annotations

import json
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import settings
from backend.app.models import InvoiceItem, LearnedRule, RefundNotification, ReviewerFeedback, TariffDetection
from backend.app.services.tariff_detection import detector
from backend.app.services.tariff_detection.detector import Learned
from backend.app.utils.audit import audit

MIN_SUPPORT = 2
STATUS_TO_KIND = {detector.EXPLICIT: "EXPLICIT_TERM", detector.HIDDEN: "HIDDEN_TERM", detector.NONE: "EXCLUDE_TERM"}
SIM_REVIEWER = "simulated-oracle"


def phrase_of(description: str) -> str:
    """Stable phrase for a charge description: lower-case, cut at ' on item', ' (' or ' - '."""
    t = description.lower().strip()
    for cut in (" on item", " (", " - "):
        if cut in t:
            t = t.split(cut)[0]
    return re.sub(r"\s+", " ", t).strip()


# --------------------------------------------------------------------------- load / export / import
def load_learned(db: Session) -> Learned:
    out = Learned()
    for r in db.scalars(select(LearnedRule).where(LearnedRule.status == "ACTIVE")):
        if r.kind == "EXPLICIT_TERM":
            out.explicit.add(r.value)
        elif r.kind == "HIDDEN_TERM":
            out.hidden.add(r.value)
        elif r.kind == "EXCLUDE_TERM":
            out.exclude.add(r.value)
        elif r.kind == "SUPPLIER_ALIAS" and r.supplier_id:
            out.aliases.setdefault(r.supplier_id, []).append(r.value)
    return out


def export_rules(db: Session) -> list[dict]:
    return [dict(kind=r.kind, value=r.value, supplier_id=r.supplier_id, support=r.support, status=r.status,
                 source_feedback_ids=r.source_feedback_ids) for r in db.scalars(select(LearnedRule))]


def import_rules(db: Session, rules: list[dict]) -> None:
    for r in rules:
        db.add(LearnedRule(**r))
    db.flush()


def rule_view(r: LearnedRule) -> dict:
    return dict(rule_id=r.rule_id, kind=r.kind, value=r.value, supplier_id=r.supplier_id, support=r.support,
                status=r.status, source_feedback_ids=r.source_feedback_ids or [], created_at=r.created_at.isoformat())


# --------------------------------------------------------------------------- consolidate
def consolidate(db: Session) -> dict:
    """Derive rules from all stored feedback. Idempotent; rules a reviewer DISABLED stay disabled."""
    fbs = db.scalars(select(ReviewerFeedback).order_by(ReviewerFeedback.feedback_id)).all()
    phrases: dict[str, dict[str, set]] = {}  # phrase -> kind -> {line keys}
    fb_ids: dict[tuple[str, str], list[int]] = {}
    aliases: dict[str, dict[str, set]] = {}  # raw normalised -> supplier -> {feedback ids}
    for f in fbs:
        o, c = f.original_value or {}, f.corrected_value or {}
        if f.category == "INCORRECT_TARIFF_DETECTION" and c.get("description") and c.get("correct_status") in STATUS_TO_KIND:
            ph = phrase_of(c["description"])
            if not ph:
                continue
            kind = STATUS_TO_KIND[c["correct_status"]]
            line = f"{o.get('invoice_no')}#{o.get('line_no')}"
            phrases.setdefault(ph, {}).setdefault(kind, set()).add(line)
            fb_ids.setdefault((kind, ph), []).append(f.feedback_id)
        elif f.category == "INCORRECT_SUPPLIER_EXTRACTION" and c.get("supplier_id") and c.get("supplier_name_raw"):
            aliases.setdefault(c["supplier_name_raw"].strip(), {}).setdefault(c["supplier_id"], set()).add(f.feedback_id)

    existing = {(r.kind, r.value, r.supplier_id or ""): r for r in db.scalars(select(LearnedRule))}
    seen: set[tuple[str, str, str]] = set()

    def upsert(kind, value, supplier, support, status, ids):
        key = (kind, value, supplier or "")
        seen.add(key)
        r = existing.get(key)
        if r is None:
            db.add(LearnedRule(kind=kind, value=value, supplier_id=supplier, support=support, status=status,
                               source_feedback_ids=sorted(ids)))
        else:
            r.support, r.source_feedback_ids = support, sorted(ids)
            if r.status != "DISABLED":
                r.status = status

    for ph, kinds in phrases.items():
        conflict = len(kinds) > 1
        for kind, lines in kinds.items():
            status = "CONFLICT" if conflict else ("ACTIVE" if len(lines) >= MIN_SUPPORT else "PENDING")
            upsert(kind, ph, None, len(lines), status, fb_ids[(kind, ph)])
    for raw, sups in aliases.items():
        for sid, ids in sups.items():
            upsert("SUPPLIER_ALIAS", raw, sid, len(ids), "CONFLICT" if len(sups) > 1 else "ACTIVE", ids)
    # rules whose supporting feedback no longer exists are dropped (DISABLED ones are kept as a record)
    for key, r in existing.items():
        if key not in seen and r.status != "DISABLED":
            db.delete(r)
    db.flush()
    rules = db.scalars(select(LearnedRule)).all()
    summary = {s: sum(1 for r in rules if r.status == s) for s in ("ACTIVE", "PENDING", "CONFLICT", "DISABLED")}
    audit(db, "LEARNING_CONSOLIDATED", "LearnedRule", "all", summary)
    return summary


def set_rule_status(db: Session, rule_id: int, status: str, actor: str) -> LearnedRule:
    if status not in ("ACTIVE", "DISABLED"):
        raise ValueError("A rule can only be set to ACTIVE or DISABLED")
    r = db.get(LearnedRule, rule_id)
    if r is None:
        raise KeyError(rule_id)
    if status == "ACTIVE" and r.status == "CONFLICT":
        raise ValueError("A conflicting rule cannot be enabled; resolve the contradicting corrections first")
    r.status = status
    audit(db, "LEARNED_RULE_" + status, "LearnedRule", str(rule_id), dict(kind=r.kind, value=r.value), actor)
    db.flush()
    return r


# --------------------------------------------------------------------------- isolated pipeline runs
def _isolated_run(profile: str, rules: list[dict] | None, workdir: Path):
    """Run generate + full pipeline for `profile` in a throw-away PostgreSQL database; return (metrics, oracle mistakes)."""
    from backend.app.database.session import _make_engine
    from backend.app.services import pipeline
    from backend.app.services.evaluation.evaluator import evaluate, load_truth
    from backend.app.services.sample_data.generator import generate_all

    data_dir = workdir / f"data_{profile}"
    data_dir.mkdir(parents=True, exist_ok=True)
    generate_all(data_dir, profile=profile)
    truth = load_truth(data_dir / "evaluation" / "ground_truth.json")
    from backend.app.database import scratch
    scratch_url = scratch.new_database("tariff_eval")
    eng = _make_engine(scratch_url)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False, future=True)
    old_gen = settings.generated_dir
    settings.generated_dir = workdir / "generated"  # keep claim PDFs of the isolated run out of the real output
    try:
        with S() as s:
            pipeline.run_full_pipeline(s, data_dir=data_dir, rules=rules)
            res = evaluate(s, truth)
            mistakes = _oracle_corrections(s, truth)
            s.commit()
    finally:
        settings.generated_dir = old_gen
        eng.dispose()
        scratch.drop_database(scratch_url)
    return res, mistakes


def _oracle_corrections(db: Session, truth: dict) -> list[dict]:
    """What a reviewer with the ground truth would correct. Used ONLY for the simulated training run."""
    by_line: dict[tuple[str, int], set[str]] = {}
    for d in db.scalars(select(TariffDetection)):
        by_line.setdefault((d.invoice_no, d.line_no), set()).add(d.status)
    desc = {(i.invoice_no, i.line_no): i.description for i in db.scalars(select(InvoiceItem))}
    out: list[dict] = []

    def add(lines, want, wrong_if):
        for inv, ln in lines:
            sts = by_line.get((inv, ln), set())
            bad = (want not in sts) if wrong_if == "missing" else bool(sts & {detector.EXPLICIT, detector.HIDDEN})
            if bad:
                out.append(dict(category="INCORRECT_TARIFF_DETECTION",
                                original=dict(invoice_no=inv, line_no=ln, status=sorted(sts)[0] if sts else None),
                                corrected=dict(description=desc[(inv, ln)], correct_status=want),
                                reason=f"Oracle label: line should be {want}"))
    add(truth["explicit_charge_lines"], detector.EXPLICIT, "missing")
    add(truth["hidden_charge_lines"], detector.HIDDEN, "missing")
    add(truth["decoy_charge_lines"], detector.NONE, "false_positive")
    for nid, exp in truth["notices"].items():
        n = db.get(RefundNotification, nid)
        if n and n.supplier_id != exp["supplier_id"] and n.supplier_name_raw:
            out.append(dict(category="INCORRECT_SUPPLIER_EXTRACTION", original=dict(supplier_id=n.supplier_id),
                            corrected=dict(supplier_name_raw=n.supplier_name_raw, supplier_id=exp["supplier_id"]),
                            reason="Oracle label: notice attributed to wrong/unresolved supplier"))
    return out


def simulate_training(db: Session) -> dict:
    """Run the pipeline on the TRAIN dataset with no learned rules, let a clearly-labelled simulated reviewer correct
    its mistakes, store that feedback in this database and consolidate. Replaces earlier simulated feedback."""
    from backend.app.services.feedback.service import add_feedback
    with tempfile.TemporaryDirectory() as tmp:
        res, mistakes = _isolated_run("train", None, Path(tmp))
    for old in db.scalars(select(ReviewerFeedback).where(ReviewerFeedback.reviewer == SIM_REVIEWER)):
        db.delete(old)
    db.flush()
    for m in mistakes:
        add_feedback(db, m["category"], m["original"], m["corrected"], "EDIT", m["reason"], None, SIM_REVIEWER, None)
    rules = consolidate(db)
    return dict(simulated_corrections=len(mistakes), rules=rules, train_metrics_before=_pick(res))


METRICS = ("explicit_tariff_recall", "explicit_false_positives", "hidden_tariff_recall", "hidden_false_positives",
           "refund_matching_accuracy", "notice_extraction_accuracy")


def _pick(res: dict) -> dict:
    return {k: dict(value=res[k]["value"], detail=res[k]["detail"]) for k in METRICS}


def compare_on_holdout(db: Session) -> dict:
    """Before = pipeline with NO learned rules; after = same pipeline with this database's ACTIVE rules.
    Both run on the held-out dataset (different documents, seed and some unseen wording)."""
    rules = [r for r in export_rules(db) if r["status"] == "ACTIVE"]
    with tempfile.TemporaryDirectory() as tmp:
        before, _ = _isolated_run("holdout", None, Path(tmp))
        after, _ = _isolated_run("holdout", rules, Path(tmp))
    rows = []
    for k in METRICS:
        b, a = before[k]["value"], after[k]["value"]
        better_if_lower = k.endswith("false_positives")
        delta = (b - a) if better_if_lower else (a - b)
        rows.append(dict(metric=k, before=b, after=a, before_detail=before[k]["detail"], after_detail=after[k]["detail"],
                         change="improved" if delta > 1e-9 else ("worse" if delta < -1e-9 else "unchanged")))
    reviews = _acceptance(db)
    out = dict(generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), rules_applied=len(rules),
               rules=[dict(kind=r["kind"], value=r["value"], supplier_id=r["supplier_id"], support=r["support"]) for r in rules],
               corrections=_corrections(db), reviewer_acceptance=reviews, metrics=rows,
               caveats=["Held-out data is synthetic and generated by the same author as the training data, "
                        "so the result shows the mechanism works, not production accuracy.",
                        "The held-out set deliberately contains wording never seen in training; those items are "
                        "expected to remain wrong after learning.",
                        "Training corrections were made by a simulated reviewer using generator labels."
                        if any(f.reviewer == SIM_REVIEWER for f in db.scalars(select(ReviewerFeedback)))
                        else "Training corrections came from human reviewers."])
    out_dir = settings.generated_dir / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "learning_evaluation.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    (out_dir / "learning_evaluation.md").write_text(_md(out), encoding="utf-8")
    audit(db, "LEARNING_EVALUATED", "LearnedRule", "all", dict(rules_applied=len(rules)))
    return out


def _corrections(db: Session) -> dict:
    cats: dict[str, int] = {}
    fbs = db.scalars(select(ReviewerFeedback)).all()
    for f in fbs:
        cats[f.category] = cats.get(f.category, 0) + 1
    return dict(total=len(fbs), by_category=cats,
                simulated=sum(1 for f in fbs if f.reviewer == SIM_REVIEWER))


def _acceptance(db: Session) -> dict:
    from backend.app.models import HumanReview
    d: dict[str, int] = {}
    for r in db.scalars(select(HumanReview)):
        d[r.decision] = d.get(r.decision, 0) + 1
    tot = sum(d.values())
    return dict(decisions=d, acceptance_rate=(d.get("APPROVE", 0) / tot) if tot else None)


def _md(o: dict) -> str:
    f = lambda v: f"{v:.1%}" if isinstance(v, float) and v <= 1 else str(v)  # noqa: E731
    lines = ["# Learning-loop evaluation (held-out synthetic dataset)", "",
             f"Generated {o['generated_at']} · learned rules applied: {o['rules_applied']}", "",
             "| Metric | Before | After | Change |", "|---|---:|---:|---|"]
    for m in o["metrics"]:
        lines.append(f"| {m['metric']} | {f(m['before'])} ({m['before_detail']}) | {f(m['after'])} ({m['after_detail']}) | {m['change']} |")
    lines += ["", "## Caveats", *[f"- {c}" for c in o["caveats"]]]
    return "\n".join(lines) + "\n"
