from datetime import date
from decimal import Decimal as D

from backend.app.services.recovery_calculation import engine as ce


def clause(pct="80", cat="EXPLICIT_REFUND_SHARING", conf=0.95, conds=(), excl=(), eff=None):
    return ce.ClauseIn(1, "CT-1", cat, None if pct is None else D(pct), conf, eff, list(conds), list(excl), "q", "9.3", 3)


def inp(**kw):
    base = dict(match_accepted=True, clause=clause(), refund_amount=D("2000"), invoice_qty=D("100"),
                notice_qty=D("100"), gr_qty=D("100"), confirmed_tariff=D("2500"), prior_credits=[("CN-1", D("200"))])
    base.update(kw)
    return ce.CalcInput(**base)


def test_demo_calculation_exact():
    r = ce.calculate(inp())
    assert r.status == ce.CALCULATED
    assert (r.supplier_refund_amount, r.eligible_pct, r.entitlement_amount, r.previous_credit, r.potential_recovery) == \
        (D("2000"), D("80"), D("1600.00"), D("200"), D("1400.00"))
    assert r.steps and "1,600.00" in r.formula


def test_partial_refund_prorated_by_quantity():
    r = ce.calculate(inp(invoice_qty=D("50"), gr_qty=D("50"), confirmed_tariff=D("1250"), prior_credits=[]))
    assert r.eligible_qty == D("50") and r.refund_base == D("1000.00") and r.potential_recovery == D("800.00")


def test_previous_credit_deducted_and_floor_zero():
    r = ce.calculate(inp(prior_credits=[("CN-1", D("1700"))]))
    assert r.potential_recovery == D("0.00") and r.status == ce.NOTHING
    assert any("exceed entitlement" in w for w in r.warnings)


def test_duplicate_credit_never_counted_twice():
    r = ce.calculate(inp(prior_credits=[("CN-1", D("200")), ("CN-1", D("200"))]))
    assert r.previous_credit == D("200") and r.potential_recovery == D("1400.00")


def test_refund_capped_at_tariff_charged():
    r = ce.calculate(inp(refund_amount=D("4000"), confirmed_tariff=D("2500"), prior_credits=[]))
    assert r.refund_base == D("2500.00") and r.entitlement_amount == D("2000.00")
    assert any("capped" in w for w in r.warnings)


def test_no_clause_means_no_entitlement_no_amount():
    r = ce.calculate(inp(clause=clause(pct=None, cat="NO_REFUND_SHARING_FOUND")))
    assert r.status == ce.NO_ENTITLEMENT and r.potential_recovery is None


def test_price_adjustment_and_ambiguous_clause_never_get_a_percentage():
    for cat in ("PRICE_ADJUSTMENT", "AMBIGUOUS"):
        r = ce.calculate(inp(clause=clause(pct=None, cat=cat, conf=0.6)))
        assert r.status == ce.UNKNOWN and r.potential_recovery is None


def test_pct_missing_on_refund_clause_is_unknown_not_assumed():
    assert ce.calculate(inp(clause=clause(pct=None))).status == ce.UNKNOWN


def test_unaccepted_match_blocks_calculation():
    r = ce.calculate(inp(match_accepted=False))
    assert r.status == ce.UNMATCHED and r.potential_recovery is None


def test_low_confidence_clause_blocks():
    assert ce.calculate(inp(clause=clause(conf=0.5))).status == ce.UNKNOWN


def test_invalid_amounts_rejected():
    assert ce.calculate(inp(refund_amount=D("-5"))).status == ce.MISSING
    assert ce.calculate(inp(refund_amount=None)).status == ce.MISSING


def test_unconfirmed_tariff_computes_but_flags_assumption():
    r = ce.calculate(inp(confirmed_tariff=None, prior_credits=[]))
    assert r.status == ce.PENDING and r.potential_recovery == D("1600.00")
    assert any("NOT confirmed" in w for w in r.warnings)


def test_spare_parts_exclusion():
    c = clause(cat="CONDITIONAL_REFUND_SHARING", excl=["Refunds relating to spare parts are excluded."])
    assert ce.calculate(inp(clause=c, material_category="SPARE_PARTS")).status == ce.EXCLUDED
    assert ce.calculate(inp(clause=c, material_category="STEEL")).calculated


def test_unpaid_invoice_condition():
    c = clause(cat="CONDITIONAL_REFUND_SHARING", conds=["provided that Buyer has paid the related invoice in full"])
    assert ce.calculate(inp(clause=c, invoice_paid=False)).status == ce.COND_UNMET
    assert ce.calculate(inp(clause=c, invoice_paid=True)).calculated
    assert ce.calculate(inp(clause=c, invoice_paid=None)).status == ce.PENDING


def test_amendment_supersedes_base_by_date():
    base = ce.ClauseIn(1, "C", "EXPLICIT_REFUND_SHARING", D("40"), 0.95, date(2024, 1, 1))
    amend = ce.ClauseIn(2, "C-A1", "CONDITIONAL_REFUND_SHARING", D("50"), 0.88, date(2025, 4, 1))
    assert ce.select_clause([base, amend], date(2025, 6, 1)).refund_pct == D("50")
    assert ce.select_clause([base, amend], date(2025, 2, 1)).refund_pct == D("40")


def test_rounding_half_up():
    r = ce.calculate(inp(refund_amount=D("100.05"), confirmed_tariff=D("500"), notice_qty=None, prior_credits=[],
                         clause=clause(pct="33.333")))
    assert r.entitlement_amount == (D("100.05") * D("33.333") / 100).quantize(D("0.01"), rounding="ROUND_HALF_UP")
