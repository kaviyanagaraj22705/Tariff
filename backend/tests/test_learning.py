"""Phase 3: feedback consolidation into rules, learned detection, held-out before/after evaluation."""
import json
from datetime import date
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.database import scratch
from backend.app.database import session as dbs
from backend.app.models import Base, LearnedRule, ReviewerFeedback, TariffDetection
from backend.app.services import pipeline
from backend.app.services.feedback import learned as lr
from backend.app.services.feedback.service import add_feedback
from backend.app.services.tariff_detection import detector as det


@pytest.fixture()
def empty(tmp_path):
    url = scratch.new_database("tariff_test")
    dbs.init_engine(url, force=True)
    Base.metadata.create_all(dbs.get_engine())
    with dbs.session_scope() as s:
        yield s


def tfb(db, inv, line, desc, status):
    add_feedback(db, "INCORRECT_TARIFF_DETECTION", dict(invoice_no=inv, line_no=line, status="NO_TARIFF_EVIDENCE"),
                 dict(description=desc, correct_status=status), "EDIT", "t", None, "rev", None)


def rules(db):
    return {(r.kind, r.value): r for r in db.scalars(select(LearnedRule))}


def test_phrase_normalisation():
    assert lr.phrase_of("Anti-dumping duty on item 10 (HS 8541)") == "anti-dumping duty"
    assert lr.phrase_of("Special surcharge - market adjustment on item 10") == "special surcharge"
    assert lr.phrase_of("Customs documentation fee") == "customs documentation fee"


def test_one_off_correction_does_not_become_an_active_rule(empty):
    tfb(empty, "I1", 30, "Anti-dumping duty on item 10", "EXPLICIT_TARIFF")
    lr.consolidate(empty)
    r = rules(empty)[("EXPLICIT_TERM", "anti-dumping duty")]
    assert r.status == "PENDING" and r.support == 1
    assert lr.load_learned(empty).explicit == set()


def test_two_distinct_lines_activate_rule_but_same_line_twice_does_not(empty):
    tfb(empty, "I1", 30, "Energy levy on item 10", "POSSIBLE_HIDDEN_TARIFF")
    tfb(empty, "I1", 30, "Energy levy on item 10", "POSSIBLE_HIDDEN_TARIFF")
    lr.consolidate(empty)
    assert rules(empty)[("HIDDEN_TERM", "energy levy")].status == "PENDING"
    tfb(empty, "I2", 30, "Energy levy on item 10", "POSSIBLE_HIDDEN_TARIFF")
    lr.consolidate(empty)
    assert rules(empty)[("HIDDEN_TERM", "energy levy")].status == "ACTIVE"
    assert "energy levy" in lr.load_learned(empty).hidden


def test_contradicting_corrections_make_a_conflict_that_is_not_applied(empty):
    for inv in ("I1", "I2"):
        tfb(empty, inv, 30, "Safety fee on item 10", "EXPLICIT_TARIFF")
    for inv in ("I3", "I4"):
        tfb(empty, inv, 30, "Safety fee on item 10", "NO_TARIFF_EVIDENCE")
    lr.consolidate(empty)
    assert {r.status for r in rules(empty).values()} == {"CONFLICT"}
    ld = lr.load_learned(empty)
    assert not ld.explicit and not ld.exclude
    with pytest.raises(ValueError):
        lr.set_rule_status(empty, next(iter(rules(empty).values())).rule_id, "ACTIVE", "x")


def test_disabled_rule_stays_disabled_after_reconsolidation(empty):
    for inv in ("I1", "I2"):
        tfb(empty, inv, 30, "Energy levy on item 10", "POSSIBLE_HIDDEN_TARIFF")
    lr.consolidate(empty)
    rid = rules(empty)[("HIDDEN_TERM", "energy levy")].rule_id
    lr.set_rule_status(empty, rid, "DISABLED", "boss")
    lr.consolidate(empty)
    assert rules(empty)[("HIDDEN_TERM", "energy levy")].status == "DISABLED"
    assert not lr.load_learned(empty).hidden


def test_supplier_alias_rule(empty):
    add_feedback(empty, "INCORRECT_SUPPLIER_EXTRACTION", dict(supplier_id=None),
                 dict(supplier_name_raw="PRP Polymers (Singapore)", supplier_id="SUP-1003"), "EDIT", None, None, "rev", None)
    lr.consolidate(empty)
    assert lr.load_learned(empty).aliases == {"SUP-1003": ["PRP Polymers (Singapore)"]}


def L(no, desc, amt="40"):
    return det.LineIn("I1", "S1", date(2025, 5, 1), "FCA", no, "CHARGE", "M1", desc, D("1"), D(amt), D(amt), 10)


def test_detector_uses_learned_terms_and_marks_method():
    ld = det.Learned(explicit={"anti-dumping duty"}, hidden={"energy levy"}, exclude={"packaging surcharge"})
    r = {d.line_no: d for d in det.detect([L(30, "Anti-dumping duty on item 10"), L(31, "Energy levy on item 10"),
                                           L(32, "Packaging surcharge on item 10")], learned=ld)}
    assert r[30].status == det.EXPLICIT and r[30].method.endswith("+LEARNED_TERM") and r[30].confirmed
    assert r[31].status == det.HIDDEN and r[31].method.endswith("+LEARNED_TERM") and not r[31].confirmed
    assert r[32].status == det.NONE  # base rules alone would call this a hidden surcharge


def test_without_learning_unknown_wording_is_missed_and_decoy_is_flagged():
    r = {d.line_no: d for d in det.detect([L(30, "Anti-dumping duty on item 10"), L(32, "Packaging surcharge on item 10")])}
    assert r[30].status == det.NONE and r[32].status == det.HIDDEN


def test_learned_term_does_not_apply_to_other_wording():
    ld = det.Learned(explicit={"anti-dumping duty"})
    assert det.detect([L(30, "Safeguard duty on item 10")], learned=ld)[0].status == det.NONE


@pytest.fixture()
def pipe(dataset, tmp_path):
    url = scratch.new_database("tariff_test")
    dbs.init_engine(url, force=True)
    with dbs.session_scope() as s:
        pipeline.run_full_pipeline(s, data_dir=dataset)
        yield s


def test_rules_survive_reprocess_and_affect_detection(pipe):
    n_before = len(pipe.scalars(select(TariffDetection).where(TariffDetection.status == det.EXPLICIT)).all())
    pipe.add(LearnedRule(kind="EXPLICIT_TERM", value="freight and insurance", support=2, status="ACTIVE"))
    pipe.flush()
    pipeline.reprocess(pipe)
    assert pipe.scalar(select(LearnedRule)) is not None
    n_after = len(pipe.scalars(select(TariffDetection).where(TariffDetection.status == det.EXPLICIT)).all())
    assert n_after > n_before  # the freight decoy is now (wrongly) explicit: a bad rule has a visible effect...
    rule = pipe.scalar(select(LearnedRule))
    lr.set_rule_status(pipe, rule.rule_id, "DISABLED", "alice")
    pipeline.reprocess(pipe)
    assert len(pipe.scalars(select(TariffDetection).where(TariffDetection.status == det.EXPLICIT)).all()) == n_before  # ...and disabling reverts it


def test_main_dataset_is_unchanged_by_profiles(dataset):
    from backend.app.services.sample_data.generator import build_dataset
    t = build_dataset("main")["truth"]
    assert len(t["explicit_charge_lines"]) == 9 and len(t["decoy_charge_lines"]) == 5
    h = build_dataset("holdout")["truth"]
    tr = build_dataset("train")["truth"]
    assert h["explicit_charge_lines"] != tr["explicit_charge_lines"] or h["decoy_charge_lines"] != tr["decoy_charge_lines"]


def test_holdout_comparison_improves_but_is_not_perfect(pipe, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "generated_dir", tmp_path / "gen")
    # corrections come from the TRAIN run (simulated reviewer); evaluation is on the HOLDOUT run
    out_sim = lr.simulate_training(pipe)
    assert out_sim["simulated_corrections"] > 0 and out_sim["rules"]["ACTIVE"] > 0
    assert all(f.reviewer == lr.SIM_REVIEWER for f in pipe.scalars(select(ReviewerFeedback)))
    res = lr.compare_on_holdout(pipe)
    m = {x["metric"]: x for x in res["metrics"]}
    for k in ("explicit_tariff_recall", "hidden_tariff_recall", "refund_matching_accuracy", "notice_extraction_accuracy"):
        assert m[k]["after"] > m[k]["before"], k
        assert m[k]["after"] < 1.0, f"{k}: unseen wording/names must remain wrong, otherwise the holdout is not held out"
    assert m["hidden_false_positives"]["after"] < m["hidden_false_positives"]["before"]
    assert m["hidden_false_positives"]["after"] >= 1  # the unseen 'Handling surcharge' decoy is still flagged
    assert (tmp_path / "gen" / "reports" / "learning_evaluation.json").exists()
    assert any("simulated" in c.lower() for c in res["caveats"])
    # the isolated runs must not have disturbed the real database
    assert pipe.scalar(select(TariffDetection)) is not None


def test_learning_api(pipe):
    from backend.app.main import app
    c = TestClient(app)
    line = next(d for d in pipe.scalars(select(TariffDetection).where(TariffDetection.status == det.EXPLICIT)))
    r = c.post("/api/detections/feedback", json=dict(invoice_no=line.invoice_no, line_no=line.line_no,
                                                     correct_status="NO_TARIFF_EVIDENCE", reviewer="alice", reason="x"))
    assert r.status_code == 200 and r.json()["phrase"]
    assert c.post("/api/detections/feedback", json=dict(invoice_no=line.invoice_no, line_no=10, correct_status="NO_TARIFF_EVIDENCE",
                                                        reviewer="alice")).status_code == 404  # not a charge line
    assert c.post("/api/detections/feedback", json=dict(invoice_no=line.invoice_no, line_no=line.line_no,
                                                        correct_status="BOGUS", reviewer="a")).status_code == 422
    assert c.post("/api/learning/consolidate").status_code == 200
    assert any(x["status"] == "PENDING" for x in c.get("/api/learning/rules").json())
