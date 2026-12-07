import pytest

from test_options_ranking import go, opt, sched


TERM = {"basis": "flat_uncapped_per_late_week", "milestone": "Energization", "due_week": 91,
        "amount": 25000, "currency": "USD", "source": "Example clause 8.2"}
PREMIUM = {"amount": 30000, "currency": "USD", "source": "Example quote Q1 p2"}


def exposure(terms=TERM, premium=PREMIUM, **overrides):
    schedule = sched(delay_cost_per_week=terms, substitution_cost=premium, **overrides)
    return opt(go(schedule=schedule), "substitute")["delay_exposure"]


def test_actual_late_weeks_not_all_recovered_weeks():
    e = exposure()
    assert e["term"]["source"] == TERM["source"]
    assert e["baseline_completion_week"] == 92 and e["best"]["completion_week"] == 90
    assert e["best"]["avoided_late_weeks"] == 1
    assert e["best"]["gross_avoided"] == 25000 and e["best"]["net_benefit"] == -5000
    assert e["best"]["roi_percent"] == -16.67


def test_on_time_and_cost_unknown_or_different_currency():
    assert exposure({**TERM, "due_week": 95})["best"]["gross_avoided"] == 0
    for cost in (None, {**PREMIUM, "currency": "INR"}):
        b = exposure(premium=cost)["best"]
        assert b["gross_avoided"] == 25000 and b["net_benefit"] is None and b["roi_percent"] is None
    free = exposure(premium={**PREMIUM, "amount": 0})["best"]
    assert free["net_benefit"] == 25000 and free["roi_percent"] is None


def test_financial_shortfall_changes_the_buyers_next_step_not_schedule_math():
    res = go(target=2, schedule=sched(delay_cost_per_week=TERM, substitution_cost=PREMIUM))
    assert res.answer == "yes" and res.best_schedule_plan.option_id == "substitute"
    assert res.schedule_answer == "met" and res.buyer_action == "keep"
    assert res.buyer_plan_id == "keep" and "$5,000 more" in res.headline


@pytest.mark.parametrize('change', [{"source": " "}, {"cap": 10000}, {"milestone": "Delivery"}, {"amount": -1}])
def test_inapplicable_terms_never_produce_values(change):
    e = exposure({**TERM, **change})
    assert e["status"] == "needs_data" and "best" not in e


def test_no_duration_or_no_evidence():
    assert exposure(milestone={"name": "Energization"})["status"] == "needs_data"
    assert "delay_exposure" not in opt(go(), "substitute")


def test_late_option_increases_exposure_and_range_is_preserved():
    from helpers import BASE_ALT
    res = go(alt=BASE_ALT.replace("30 weeks ARO", "80-84 weeks ARO"),
             schedule=sched(delay_cost_per_week=TERM, substitution_cost=PREMIUM))
    e = opt(res, 'substitute')['delay_exposure']
    assert e['best']['gross_avoided'] == 25000 and e['conservative']['gross_avoided'] == -50000


def test_cap_applies_to_total_penalty_before_subtracting_cost():
    e = exposure({**TERM, "basis": "flat_capped_per_late_week", "due_week": 88, "cap": 60000})
    assert e["baseline_exposure"] == 60000
    assert e["best"]["option_exposure"] == 50000
    assert e["best"]["gross_avoided"] == 10000 and e["best"]["net_benefit"] == -20000


def test_tiered_costs_are_marginal_and_lateness_may_cross_tiers():
    terms = {k: v for k, v in TERM.items() if k != "amount"} | {
        "basis": "tiered_per_late_week", "due_week": 88,
        "tiers": [{"through_late_week": 2, "amount_per_week": 1000},
                  {"through_late_week": None, "amount_per_week": 5000}],
    }
    e = exposure(terms)
    assert e["baseline_exposure"] == 12000
    assert e["best"]["option_exposure"] == 2000
    assert e["best"]["gross_avoided"] == 10000
    assert exposure({**terms, "tiers": list(reversed(terms["tiers"]))})["status"] == "needs_data"
