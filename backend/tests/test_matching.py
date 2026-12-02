from datetime import date
from decimal import Decimal as D

from backend.app.services.refund_matching import matcher as mt

NOTICE_DATE = date(2026, 3, 1)


def cand(inv, line, mat="M1", po="4500000001", d=date(2025, 5, 1), tariff=None, qty="100"):
    return mt.Candidate("S1", inv, po, line, mat, D(qty), d, tariff)


def test_exact_match_after_reference_normalisation():
    r = mt.match_item(mt.ItemIn("inv szb 2025 0004", "4500000001", "M1", D("100"), D("2000")),
                      [cand("INV-SZB-2025-0004", 10, tariff=D("2500")), cand("INV-SZB-2025-0005", 10, po="4500000002")],
                      NOTICE_DATE)
    assert r.status == mt.EXACT and r.chosen.invoice_no == "INV-SZB-2025-0004" and r.accepted and r.score == 100
    assert any("normalisation" in w for w in r.rationale)


def test_po_and_material_without_invoice_is_strong():
    r = mt.match_item(mt.ItemIn(None, "4500000001", "M1", D("100"), D("2000")),
                      [cand("A", 10, tariff=D("2500")), cand("B", 10, po="4500000002", tariff=D("2500"))], NOTICE_DATE)
    assert r.status == mt.STRONG and r.chosen.invoice_no == "A" and r.accepted


def test_period_material_only_is_ambiguous_and_not_accepted():
    cs = [cand("A", 10, d=date(2025, 4, 20)), cand("B", 10, po="4500000002", d=date(2025, 5, 20))]
    r = mt.match_item(mt.ItemIn(None, None, "M1", None, D("1800")), cs, NOTICE_DATE, (date(2025, 4, 1), date(2025, 6, 30)))
    assert r.status == mt.AMBIGUOUS and not r.accepted and len(r.alternatives) >= 1


def test_no_evidence_is_no_match():
    r = mt.match_item(mt.ItemIn(), [cand("A", 10), cand("B", 20)], NOTICE_DATE)
    assert r.status == mt.NO_MATCH and r.chosen is None and not r.accepted


def test_wrong_material_excluded():
    assert mt.match_item(mt.ItemIn("A", None, "OTHER", None, None), [cand("A", 10)], NOTICE_DATE).status == mt.NO_MATCH


def test_conflicting_po_is_never_exact():
    r = mt.match_item(mt.ItemIn("A", "4500009999", "M1", D("100"), D("2000")), [cand("A", 10, tariff=D("2500"))], NOTICE_DATE)
    assert r.status not in (mt.EXACT, mt.STRONG) and not r.accepted


def test_refund_exceeding_tariff_is_flagged_not_exact():
    r = mt.match_item(mt.ItemIn("A", "4500000001", "M1", D("100"), D("9000")), [cand("A", 10, tariff=D("2500"))], NOTICE_DATE)
    assert r.status != mt.EXACT and any("exceeds" in w for w in r.rationale)
