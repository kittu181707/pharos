from pharos.exposure import add_delay_exposure

import pytest

from test_exposure import TERM
from test_options_ranking import EXPEDITE, go, opt, sched


def quote(amount, source="Supplier Q-18 p3: conditional trade-in credit"):
    return {"amount": amount, "currency": "USD", "source": source}


def test_negative_substitution_price_is_retained_as_evidence_not_net_benefit():
    res = go(target=2, schedule=sched(substitution_cost=quote(-40_000), delay_cost_per_week=TERM))
    sub = opt(res, "substitute")
    assert sub["recovery_weeks_best"] == 2 and sub["meets_target"]
    assert sub["incremental_cost"] is None and sub["known_cost_components"] == []
    assert "-40000.0 USD" in sub["cost_note"] and "Supplier Q-18 p3" in sub["cost_note"]
    assert any("negative amount" in condition for condition in sub["conditions"])
    assert sub["delay_exposure"]["best"]["gross_avoided"] == 25000
    assert sub["delay_exposure"]["best"]["net_benefit"] is None
    assert sub["delay_exposure"]["best"]["roi_percent"] is None
    assert res.buyer_action in {"ask", "keep"}


def test_negative_expedite_never_displaces_a_firm_priced_competitor():
    pricier_quote = {**EXPEDITE, "id": "firm", "conditions": [], "premium": quote(42_000, "Signed base service p2")}
    negative_quote = {**EXPEDITE, "id": "rebate", "conditions": [], "premium": quote(-85_000)}
    res = go(target=4, schedule=sched(options=[negative_quote, pricier_quote],
                                      substitution_cost=quote(15_000, "Substitution p2")))
    cheap = opt(res, "rebate")
    assert cheap["incremental_cost"] is None
    assert "not applied" in cheap["cost_note"]
    assert any("negative amount" in condition for condition in cheap["conditions"])
    assert res.buyer_action == "switch_and_expedite"
    recommended = opt(res, res.recommended_option_id)
    assert recommended["quote_ids"] == ["firm"]
    assert recommended["incremental_cost"]["amount"] == 57_000


def test_combined_cost_cannot_hide_credit_against_other_signed_charge():
    res = go(target=4, schedule=sched(
        options=[{**EXPEDITE, "conditions": [], "premium": quote(42_000, "Expedite p2")}],
        substitution_cost=quote(-20_000), delay_cost_per_week=TERM,
    ))
    combined = opt(res, "substitute+expedite")
    assert combined["incremental_cost"] is None
    assert [item["amount"] for item in combined["known_cost_components"]] == [42_000]
    assert "Supplier Q-18 p3" in combined["cost_note"] and "-20000.0 USD" in combined["cost_note"]
    assert combined["delay_exposure"]["best"]["net_benefit"] is None
    assert res.buyer_action in {"ask", "keep"}


@pytest.mark.parametrize("amount", [0, 15_000])
def test_explicit_zero_and_positive_quotes_preserve_existing_arithmetic(amount):
    res = go(target=2, schedule=sched(substitution_cost=quote(amount, "Full signed price"), delay_cost_per_week=TERM))
    sub = opt(res, "substitute")
    assert sub["incremental_cost"]["amount"] == amount
    assert sub["delay_exposure"]["best"]["net_benefit"] == 25_000 - amount
    assert "negative amount" not in sub["cost_note"]


def test_legacy_option_cost_credit_cannot_inflate_standalone_exposure():
    [option] = [{
        "incremental_cost": quote(-100_000), "recovery_weeks_best": 2, "recovery_weeks_conservative": 1,
    }]
    add_delay_exposure([option], TERM, "Energization", 92, True)
    exposure = option["delay_exposure"]
    assert exposure["best"]["gross_avoided"] == 25_000
    assert exposure["best"]["net_benefit"] is None and exposure["best"]["roi_percent"] is None


def test_remediation_credit_is_not_listed_as_a_normal_cost_or_applied():
    result = go(target=2, schedule=sched(
        substitution_cost=quote(18_000, "Signed base supply p2"),
        remediation=[{"description": "Site load-out allowance", "weeks": 1,
                      "cost": quote(-3000, "Supplier load-out credit p4")}],
        delay_cost_per_week=TERM,
    ))
    substitute = opt(result, "substitute")
    assert substitute["incremental_cost"] is None
    assert "-3000.0 USD" in substitute["cost_note"] and "Supplier load-out credit p4" in substitute["cost_note"]
    assert [component["amount"] for component in substitute["known_cost_components"]] == [18_000]
    assert all(item.amount >= 0 for item in result.costs)
