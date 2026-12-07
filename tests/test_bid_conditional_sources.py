import pytest

from test_bid_volume_pricing import ev, evaluate, example


@pytest.mark.parametrize(("field", "quote"), [
    ("pricing_evidence", "Firm pricing subject to final factory approval."),
    ("subtotal_evidence", "Subtotal 950.00, USD; pricing subject to change without notice."),
    ("validity_evidence", "Valid through Dec 31; subject to prior sale."),
    ("line", "Quoted extension 950.00 if all equipment packages are awarded together."),
    ("fixed_charge", "Commissioning 50; price is contingent on supplier approval."),
    ("volume_discount", "All-units discount applies only if the full package is purchased."),
    ("inactive_tier", "5+: 95 per unit, subject to prior sale"),
    ("active_tier", "10+: 10% discount; budgetary pricing only"),
])
def test_literal_source_qualifier_prevents_firm_comparison(field, quote):
    raw = example()
    vendor = raw["bids"][0]
    line = vendor["lines"][0]
    if field == "pricing_evidence":
        vendor["terms"][field] = ev(quote)
    elif field in {"subtotal_evidence", "validity_evidence"}:
        vendor[field] = ev(quote)
    elif field == "line":
        line["evidence"] = ev(quote)
    elif field in {"fixed_charge", "volume_discount"}:
        line[field]["evidence"] = ev(quote)
    else:
        line["volume_discount"]["thresholds"][int(field == "active_tier")]["evidence"] = ev(quote)
    result = evaluate(raw)
    assert result.comparable_vendors_by_price == ["Lump"]
    assert result.reviews[0].comparable_subtotal is None
    assert result.reviews[0].rows["motors"].pricing_audit.status == "reconciled"
    assert any(quote in hold for hold in result.reviews[0].holds)


def test_conditional_price_cannot_supply_or_receive_a_peer_planning_plug():
    from copy import deepcopy

    raw = example()
    first, clean = raw["bids"]
    first["terms"]["pricing_evidence"] = ev("Pricing subject to final approval")
    missing = deepcopy(clean)
    missing.update(vendor="Missing", quoted_subtotal="0", lines=[], subtotal_evidence=ev("Subtotal 0"))  # excerpt matches the figure
    raw["bids"].append(missing)
    assert evaluate(raw).reviews[2].planning_total is None  # only one eligible priced peer

    first["terms"]["pricing_evidence"] = ev("Firm scoped price")
    assert evaluate(raw).reviews[2].planning_total is not None
    missing["validity_evidence"] = ev("Valid to Dec 31, subject to prior sale")
    assert evaluate(raw).reviews[2].planning_total is None


@pytest.mark.parametrize("clause", [
    "Package-award price applies.",
    "Pricing assumes award of the main equipment package.",
    "Subject to award of all lots.",
    "Valid only if the customer orders spares.",
    "Pricing assumes buyer-furnished materials.",
    "Delivery and price subject to factory slot.",
])
def test_separate_bid_clause_withholds_price_and_cites_condition(clause):
    raw = example()
    raw["bids"][0]["clauses"] = [{**ev(clause), "page": 8, "line": 14}]
    result = evaluate(raw)
    assert result.comparable_vendors_by_price == ["Lump"]
    assert result.reviews[0].comparable_subtotal is None
    assert any(clause in hold for hold in result.reviews[0].holds)
    finding = next(f for f in result.award.findings if f.blocking and f.evidence[0].quote == clause)
    assert "p. 8, l. 14" in finding.citations[0]
