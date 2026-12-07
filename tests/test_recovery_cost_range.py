from copy import deepcopy

import pytest

from test_exposure import TERM
from test_options_ranking import EXPEDITE, go, opt, sched

QUOTE = {
    **EXPEDITE,
    "id": "expedite-t1",
    "description": "Expedite the transformer",
    "line": "T1",
    "new_week_conservative": 82,
    "premium": None,
    "source": EXPEDITE["premium"]["source"],
    "conditions": [],
    "valid_until": "2026-12-20",
}
COST_RANGE = {
    "quote_id": QUOTE["id"],
    "source": QUOTE["source"],
    "currency": "USD",
    "scope": "full_incremental_cost",
    "assumption": "Includes freight and both expedited production and shipping; assumes standard handling.",
    "low": "9000.01",
    "high": "25000.02",
}


def scenario(quote=QUOTE, costs=COST_RANGE, term=TERM, **overrides):
    return go(schedule=sched(**{
        "options": [dict(quote, cost_range=costs)],
        "decision_as_of": "2026-12-01",
        "delay_cost_per_week": term,
        **overrides,
    }))


def test_exact_endpoints_do_not_price_rank_or_change_the_action():
    res = scenario()
    unchanged = scenario(costs=None)
    new, old = opt(res, QUOTE["id"]), opt(unchanged, QUOTE["id"])
    assert new["incremental_cost"] is None
    diagnostic = new["delay_exposure"]["cost_range_scenario"]
    assert diagnostic["status"] == "conditional_scenario"
    assert diagnostic["source_verification"] == "caller_supplied"
    assert diagnostic["range"] == COST_RANGE
    assert diagnostic["best"] == {"net_benefit_low": "-0.02", "net_benefit_high": "15999.99"}
    assert diagnostic["conservative"] == {"net_benefit_low": "-25000.02", "net_benefit_high": "-9000.01"}
    treated = deepcopy(new)
    treated["delay_exposure"].pop("cost_range_scenario")
    assert treated == old  # scalar result, eligibility and commercial terms unchanged
    assert res.recommended_option_id == unchanged.recommended_option_id
    assert res.buyer_action == unchanged.buyer_action
    assert res.buyer_plan_id == unchanged.buyer_plan_id
    assert res.ranking == unchanged.ranking
    assert res.recommendation == unchanged.recommendation
    assert [o["id"] for o in res.options] == [o["id"] for o in unchanged.options]
    assert all("cost_range_scenario" not in o.get("delay_exposure", {})
               for o in res.options if o["id"] != QUOTE["id"])


@pytest.mark.parametrize("change", [
    {"low": "25000.03"},
    {"low": "-0.01"},
    {"low": "0.001"},
    {"high": "1000000000000"},
    {"high": "Infinity"},
    {"currency": "EUR"},
    {"quote_id": "different"},
    {"source": "Quote Q-9 p3"},
    {"scope": "shipping_only"},
    {"assumption": "   "},
])
def test_malformed_or_mismatched_bounds_do_not_generate_interval(change):
    exposure = opt(scenario(costs={**COST_RANGE, **change}), QUOTE["id"])["delay_exposure"]
    result = exposure["cost_range_scenario"]
    assert result["status"] == "needs_data"
    assert "best" not in result
    assert exposure["best"]["net_benefit"] is None


@pytest.mark.parametrize("change", [
    {"source": None},
    {"premium": EXPEDITE["premium"]},
    {"premium": {**EXPEDITE["premium"], "amount": -2}},
    {"premium": "unparsed"},
    {"valid_until": None},
    {"validity_source": "unmatched source"},
    {"conditions": ["Freight may cost more"]},
])
def test_existing_ambiguity_or_fixed_price_prevents_range_scenario(change):
    option = opt(scenario(quote={**QUOTE, **change}), QUOTE["id"])
    result = option["delay_exposure"]["cost_range_scenario"]
    assert result["status"] == "needs_data"
    assert "best" not in result


def test_unconfirmed_validity_and_structured_required_scope_prevent_range():
    result = scenario(decision_as_of=None)
    assert opt(result, QUOTE["id"])["delay_exposure"]["cost_range_scenario"]["status"] == "needs_data"
    result = scenario(scope_requirements={QUOTE["line"]: [
        {"id": "freight", "item": "Freight", "source": "Buyer PO line"},
    ]})
    assert opt(result, QUOTE["id"])["delay_exposure"]["cost_range_scenario"]["status"] == "needs_data"


def test_never_models_against_an_expired_quote_or_unknown_milestone():
    result = scenario(decision_as_of="2026-12-21")
    assert "delay_exposure" not in opt(result, QUOTE["id"])
    result = scenario(term={**TERM, "milestone": "Wrong milestone"})
    exposure = opt(result, QUOTE["id"])["delay_exposure"]
    assert exposure["status"] == "needs_data"
    assert "cost_range_scenario" not in exposure


def test_range_is_not_propagated_to_a_bundle():
    result = scenario(options=[dict(QUOTE, cost_range=COST_RANGE), EXPEDITE])
    assert opt(result, QUOTE["id"])["delay_exposure"]["cost_range_scenario"]["status"] == "conditional_scenario"
    bundles = [o for o in result.options if o["type"] == "combined" or len(o.get("quote_ids", [])) > 1]
    assert bundles
    assert all("cost_range_scenario" not in o.get("delay_exposure", {}) for o in bundles)
    for option in bundles:
        if QUOTE["id"] in option["quote_ids"]:
            assert option["incremental_cost"] is None
