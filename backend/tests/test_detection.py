from datetime import date
from decimal import Decimal as D

from backend.app.services.tariff_detection import detector as det


def L(inv, no, desc, typ="CHARGE", mat="M1", price="100", qty="1", amt=None, d=date(2025, 5, 1), inc="FCA", ref=10,
      sup="S1"):
    return det.LineIn(inv, sup, d, inc, no, typ, mat, desc, D(qty), D(price), D(amt or price), ref if typ == "CHARGE" else None)


def status(dets, inv, line):
    return {d.status for d in dets if d.invoice_no == inv and d.line_no == line}


def test_explicit_tariff_detected_and_confirmed():
    r = det.detect([L("I1", 10, "Widget", "MATERIAL", price="50", qty="10", amt="500"),
                    L("I1", 30, "Import Tariff Surcharge on item 10", amt="75")])
    d = next(x for x in r if x.line_no == 30)
    assert d.status == det.EXPLICIT and d.confirmed and d.identified_amount == D("75") and d.related_line_no == 10


def test_hidden_surcharge_is_possible_not_confirmed():
    d = det.detect([L("I1", 30, "Special surcharge - market adjustment", amt="40")])[0]
    assert d.status == det.HIDDEN and not d.confirmed and d.confidence < 0.8


def test_freight_is_not_flagged():
    assert det.detect([L("I1", 30, "Freight and insurance charges")])[0].status == det.NONE


def test_ddp_flagged_for_review_not_assumed_tariff():
    d = det.detect([L("I1", 10, "Resin", "MATERIAL", inc="DDP")])[0]
    assert d.status == det.DDP and d.identified_amount is None and not d.confirmed


def test_ddp_from_contract_flag():
    assert det.detect([L("I1", 10, "Resin", "MATERIAL", inc="FCA")], ddp_suppliers={"S1"})[0].status == det.DDP


def test_sudden_price_increase_detected_with_indicator_only():
    lines = [L("I1", 10, "W", "MATERIAL", price="100", d=date(2025, 1, 1)),
             L("I2", 10, "W", "MATERIAL", price="112", qty="10", d=date(2025, 3, 1))]
    d = next(x for x in det.detect(lines, threshold_pct=5) if x.invoice_no == "I2")
    assert d.status == det.ANOMALY and d.identified_amount is None and d.indicator_amount == D("120")
    assert d.details["pct_vs_previous"] == 12.0


def test_small_drift_not_flagged():
    lines = [L("I1", 10, "W", "MATERIAL", price="100", d=date(2025, 1, 1)),
             L("I2", 10, "W", "MATERIAL", price="101", d=date(2025, 3, 1))]
    assert status(det.detect(lines, threshold_pct=5), "I2", 10) == {det.NONE}


def test_elevated_price_stays_flagged_baseline_not_polluted():
    lines = [L(f"I{i}", 10, "W", "MATERIAL", price=p, d=date(2025, i, 1))
             for i, p in enumerate(["100", "100", "112", "112", "113"], start=1)]
    r = det.detect(lines, threshold_pct=5)
    assert [bool(status(r, f"I{i}", 10) & {det.ANOMALY}) for i in range(1, 6)] == [False, False, True, True, True]


def test_explicit_tariff_on_ddp_needs_review():
    d = det.detect([L("I1", 30, "Customs duty recovery", inc="DDP")])[0]
    assert d.status == det.REVIEW and not d.confirmed


def test_first_purchase_has_no_price_history():
    assert det.detect([L("I1", 10, "W", "MATERIAL")])[0].status == det.NONE
