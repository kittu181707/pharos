"""Recovery options compared at the same milestone, the PO-line ranking, and 'keep the order'."""
import copy
from itertools import product
from random import Random

import pytest

from helpers import BASE_ALT, SCHEDULE, run
from pharos.recovery_options import ExpediteQuote, plan_quote_sets
from pharos.schedule import ReadyDate

ORIG = BASE_ALT.replace("TV-1", "OLD-1").replace("Lead time: 30 weeks ARO", "Lead time: 82 weeks ARO")
SPEC = "Rated power (ONAN): not less than 2,500 kVA\nImpedance 5.00 % (tolerance +/-7.5 %)\n"
LOG = "Freight elevator capacity: 3,600 kg\nRigging and handling equipment weight per lift: 300 kg\nGeneral notes: synthetic.\n"
EXPEDITE = {"id": "expedite-sg", "type": "expedite", "line": "SG", "new_week": 76, "description": "Expedite the switchgear",
            "premium": {"amount": 42000, "currency": "USD", "source": "Quote Q-9 p2"},
            "conditions": [{"description": "Factory slot confirmed", "source": "Quote Q-9 p2"}]}


def sched(**over):
    s = copy.deepcopy(SCHEDULE)
    s.update(over)
    return s


def go(**kw):
    kw.setdefault("original", ORIG)
    kw.setdefault("spec", SPEC)
    kw.setdefault("logistics", LOG)
    kw.setdefault("target", 4)
    res, _ = run(**kw)
    return res


def opt(res, oid):
    return next(o for o in res.options if o["id"] == oid)


def test_the_substitution_is_always_an_option_and_reports_its_recovery():
    res = go()
    s = opt(res, "substitute")
    assert s["recovery_weeks_best"] == 2 and s["meets_target"] is False
    assert s["incremental_cost"] is None and "request a quote" in s["cost_note"]
    assert "No option on the table reaches the target" in res.recommendation


def test_zero_recovery_target_keeps_the_existing_orders():
    res = go(target=0)
    assert res.answer == "yes"
    assert res.buyer_action == "keep" and res.buyer_plan_id == "keep"
    assert res.recommended_option_id is None
    assert res.next_call is None
    assert res.recommendation.startswith("Keep the existing orders")
    assert "Set a recovery target" not in res.recommendation
    assert res.headline.startswith("Keep the existing orders")
    keep = opt(res, "keep")
    assert keep["recovery_weeks_best"] == 0 and keep["meets_target"] is True
    assert keep["eligible_for_recommendation"] is True


def test_a_priced_expedite_alone_does_not_help_when_the_transformer_controls():
    res = go(schedule=sched(options=[EXPEDITE]))
    e = opt(res, "expedite-sg")
    assert e["recovery_weeks_best"] == 0 and e["meets_target"] is False
    assert e["incremental_cost"] == {"amount": 42000.0, "currency": "USD", "sources": ["Quote Q-9 p2"]}


def test_substitute_plus_expedite_reaches_the_target_and_is_recommended_with_its_documented_cost():
    res = go(schedule=sched(options=[EXPEDITE], substitution_cost={"amount": 15000, "currency": "USD", "source": "Alternate p3"}))
    c = opt(res, "substitute+expedite")
    assert c["recovery_weeks_best"] == 6 and c["meets_target"] is True       # handoff 82 -> max(30, 76) = 76
    assert "Factory slot confirmed" in c["conditions"]
    assert c["incremental_cost"]["amount"] == 57000.0
    assert set(c["incremental_cost"]["sources"]) == {"Alternate p3", "Quote Q-9 p2"}
    assert res.recommendation.startswith("Confirm outstanding conditions")
    assert "57,000.00 USD" in res.recommendation and "Quote Q-9 p2" in res.recommendation
    assert res.buyer_action == "ask"
    assert res.next_call["party"] == "Switchgear vendor"
    assert "Factory slot confirmed" in res.next_call["why"]


def test_two_week_target_prefers_the_cleared_lower_cost_substitution():
    premium = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    res = go(target=2, schedule=sched(options=[EXPEDITE], substitution_cost=premium))
    assert res.buyer_plan_id == "substitute" and res.recommended_option_id is None
    assert res.buyer_action == "switch"
    assert opt(res, "substitute+expedite")["meets_target"] is True
    assert "+42,000.00 USD" in res.recommendation
    assert "4 more weeks" in res.recommendation


@pytest.mark.parametrize("other_premium", [None, {"amount": 42000, "currency": "EUR", "source": "Quote Q-9 p2"}])
def test_ambiguous_prices_between_condition_free_options_are_a_procurement_question(other_premium):
    premium = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    quotes = [{**EXPEDITE, "premium": other_premium, "conditions": []}]
    res = go(target=2, schedule=sched(options=quotes, substitution_cost=premium))
    assert res.recommended_option_id is None and res.buyer_action == "ask"
    assert res.next_call["party"] == "Procurement team"
    assert "complete quotes on a common currency basis" in res.recommendation


def test_a_more_expensive_firm_option_is_not_preferred_for_surplus_weeks():
    premium = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    res = go(target=2, schedule=sched(options=[{**EXPEDITE, "conditions": []}], substitution_cost=premium))
    assert res.buyer_plan_id == "substitute" and res.recommended_option_id is None
    assert opt(res, "substitute+expedite")["target_status"] == "met_on_stated_dates"


def test_a_best_case_target_match_requires_a_binding_date():
    premium = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    res = go(target=2, schedule=sched(substitution_cost=premium),
             alt=BASE_ALT.replace("30 weeks ARO", "79-82 weeks ARO"))
    assert opt(res, "substitute")["target_status"] == "best_case_only"
    assert res.buyer_action == "ask" and res.recommendation.startswith("Confirm a binding delivery date")


def test_competing_quotes_only_buy_the_scope_needed_by_the_target():
    price = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    setup = sched(substitution_cost=price)
    setup["items"].append({"id": "CTRL", "name": "Controls", "arrival_week": 77, "vendor": "Controls vendor"})
    setup["options"] = [
        {**EXPEDITE, "conditions": []},
        {**EXPEDITE, "id": "switchgear-week-78", "new_week": 78, "conditions": [],
         "premium": {"amount": 9000, "currency": "USD", "source": "Quote Q-10 p1"}},
        {"id": "controls-week-75", "type": "expedite", "line": "CTRL", "new_week": 75,
         "premium": {"amount": 12000, "currency": "USD", "source": "Quote C-12 p1"}},
    ]
    four = go(target=4, schedule=setup)
    six = go(target=6, schedule=setup)
    selected = opt(four, four.recommended_option_id)
    assert selected["quote_ids"] == ["switchgear-week-78"]
    assert selected["incremental_cost"]["amount"] == 24000
    assert selected["handoff_week_conservative"] == 78
    faster = opt(six, six.recommended_option_id)
    assert faster["quote_ids"] == ["controls-week-75", "expedite-sg"]
    assert faster["incremental_cost"]["amount"] == 69000
    assert faster["handoff_week_conservative"] == 76
    assert all(len({q["line_id"] for q in option.get("quote_dates", [])}) == len(option.get("quote_ids", []))
               for option in four.options + six.options)


def test_expedite_range_can_make_the_combination_best_case_only():
    price = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    quote = {**EXPEDITE, "new_week_conservative": 81, "conditions": []}
    res = go(target=4, schedule=sched(options=[quote], substitution_cost=price))
    combined = opt(res, "substitute+expedite")
    assert combined["recovery_weeks_best"] == 6 and combined["recovery_weeks_conservative"] == 1
    assert combined["target_status"] == "best_case_only" and res.buyer_action == "ask"
    assert "week 76 to 81" in res.next_call["why"]


def test_two_original_order_expedites_can_hit_target_without_a_substitution():
    final_quote = {**EXPEDITE, "conditions": []}
    original_rush = {"id": "rush-original", "type": "expedite", "line": "T1", "new_week": 76,
                     "premium": {"amount": 3000, "currency": "USD", "source": "Original quote p4"}}
    res = go(target=6, schedule=sched(options=[final_quote, original_rush],
                                    substitution_cost={"amount": 15000, "currency": "USD", "source": "Alternate p3"}))
    selected = opt(res, res.recommended_option_id)
    assert res.buyer_action == "expedite"
    assert selected["quote_ids"] == ["expedite-sg", "rush-original"]
    assert selected["incremental_cost"]["amount"] == 45000


def test_unpriced_expedite_calls_the_supplier_for_the_premium():
    setup = sched(options=[{"id": "rush-original", "type": "expedite", "line": "T1", "new_week": 78,
                            "source": "Original quote p4"}])
    setup["items"][0]["vendor"] = "Transformer supplier"
    res = go(target=2, schedule=setup, alt=BASE_ALT.replace("30 weeks ARO", "110 weeks ARO"))

    assert res.schedule_answer == "met" and res.best_schedule_plan.option_id == "rush-original"
    assert res.buyer_action == "ask" and res.buyer_plan_id is None
    assert opt(res, "rush-original")["incremental_cost"] is None
    assert res.next_call["party"] == "Transformer supplier"
    assert "expedite premium" in res.next_call["why"] and "Original quote p4" in res.next_call["why"]
    assert res.best_schedule_plan.next_call["party"] == "Switchgear vendor"
    assert "week 80" in res.best_schedule_plan.next_call["why"]


def test_combined_plan_calls_the_supplier_whose_price_is_missing():
    setup = sched(substitution_cost={"amount": 15000, "currency": "USD", "source": "Alternate p3"})
    setup["items"].append({"id": "CTRL", "name": "Controls", "arrival_week": 77, "vendor": "Controls vendor"})
    setup["options"] = [
        {**EXPEDITE, "conditions": [], "source": "Switchgear quote p1"},
        {"id": "controls-week-75", "type": "expedite", "line": "CTRL", "new_week": 75, "source": "Controls quote p1"},
    ]
    res = go(target=6, schedule=setup)

    assert res.schedule_answer == "met" and res.buyer_action == "ask"
    selected = opt(res, res.recommended_option_id)
    assert selected["quote_ids"] == ["controls-week-75", "expedite-sg"]
    assert selected["incremental_cost"] is None
    assert res.next_call["party"] == "Controls vendor"
    assert "expedite premium" in res.next_call["why"] and "Controls quote p1" in res.next_call["why"]
    assert res.best_schedule_plan.next_call["party"] == "Switchgear vendor"


@pytest.mark.parametrize("change", [{"new_week_conservative": 75}, {"new_week": -1}, {"new_week": None}])
def test_invalid_quote_dates_fail_before_choosing_a_plan(change):
    with pytest.raises(ValueError, match="valid readiness week"):
        go(schedule=sched(options=[{**EXPEDITE, **change}]))


def test_duplicate_quote_ids_fail_before_choosing_a_plan():
    with pytest.raises(ValueError, match="unique option ID"):
        go(schedule=sched(options=[EXPEDITE, EXPEDITE]))


@pytest.mark.parametrize("as_of, status, action", [
    ("2026-12-05", "current", "switch_and_expedite"),
    ("2026-12-06", "expired", "ask"),
    (None, "needs_as_of", "ask"),
])
def test_validity_dates_gate_the_quote_without_using_the_host_clock(as_of, status, action):
    quote = {**EXPEDITE, "conditions": [], "valid_until": "2026-12-05", "validity_source": "Q-9 p3"}
    premium = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    res = go(schedule=sched(options=[quote], substitution_cost=premium, decision_as_of=as_of))
    standalone = opt(res, "expedite-sg")
    assert standalone["quote_validity"] == [{
        "status": status, "valid_until": "2026-12-05", "decision_as_of": as_of, "source": "Q-9 p3",
    }]
    assert res.buyer_action == action
    if status == "expired":
        assert standalone["target_status"] == "quote_expired" and res.recommended_option_id is None
        assert not any(o["type"] == "combined" for o in res.options)
        assert res.next_call["party"] == "Switchgear vendor" and "Q-9 p3" in res.next_call["why"]
    else:
        assert res.recommended_option_id == "substitute+expedite"
        assert bool(opt(res, "substitute+expedite")["conditions"]) == (status == "needs_as_of")


def test_invalid_calendar_quote_dates_are_rejected():
    with pytest.raises(ValueError, match="valid_until must be a calendar date"):
        go(schedule=sched(options=[{**EXPEDITE, "valid_until": "2026-02-30"}]))


def test_competing_unpriced_quote_prevents_a_firm_commercial_recommendation():
    price = {"amount": 15000, "currency": "USD", "source": "Alternate p3"}
    formal = {**EXPEDITE, "conditions": []}
    unpriced = {**formal, "id": "pending-price", "new_week": 78, "premium": None}
    res = go(target=4, schedule=sched(options=[formal, unpriced], substitution_cost=price))
    assert res.recommended_option_id is None and res.buyer_action == "ask"
    assert res.next_call["party"] == "Procurement team"


def test_quote_planner_matches_brute_force_on_reproducible_small_cases():
    rng = Random(8417)
    for scenario in range(50):
        baseline = {f"L{i}": rng.randint(84, 91) for i in range(4)}
        groups = []
        for line in baseline:
            group = []
            for j in range(3):
                ready = ReadyDate(week=rng.randint(68, 86), source=f"Quote {scenario}-{line}-{j}")
                group.append(ExpediteQuote(f"{line}-{j}", line, line, ready, ready,
                                           {"amount": rng.randint(1, 50), "currency": "USD", "source": ready.source}))
            groups.append(group)
        cutoff = 80
        feasible = [bundle for bundle in product(*groups) if all(q.conservative.week <= cutoff for q in bundle)]
        plans = plan_quote_sets(baseline, [q for group in groups for q in group], cutoff)
        target_plans = [bundle for bundle in plans if len(bundle) == len(baseline) and all(q.conservative.week <= cutoff for q in bundle)]
        actual = min((sum(q.price["amount"] for q in bundle) for bundle in target_plans), default=None)
        expected = min((sum(q.price["amount"] for q in bundle) for bundle in feasible), default=None)
        assert actual == expected, scenario


def test_quote_planner_stays_bounded_with_many_exclusive_offers():
    baseline = {f"L{i:02}": 92 for i in range(24)}
    quotes = []
    for line in baseline:
        for i in range(6):
            date = ReadyDate(week=76 + i, source=f"{line} quote {i}")
            quotes.append(ExpediteQuote(f"{line}-{i}", line, "Expedite", date, date,
                                        {"amount": 6000 - i * 1000, "currency": "USD", "source": date.source}))
    plans = plan_quote_sets(baseline, quotes, 80)
    assert len(plans) == 2
    assert plans == plan_quote_sets(baseline, list(reversed(quotes)), 80)
    assert any(all(q.id.endswith("-4") for q in plan) for plan in plans)


def test_known_expedite_premium_does_not_price_the_unknown_substitution():
    res = go(schedule=sched(options=[EXPEDITE]))
    combined = opt(res, "substitute+expedite")
    assert combined["incremental_cost"] is None
    assert "42,000.00 USD" in combined["cost_note"] and "Total unknown" in res.recommendation
    assert res.next_call["party"] == "Test Vendor (synthetic)"
    assert "priced quote for the alternate transformer" in res.next_call["why"]
    assert "Factory slot confirmed" in res.best_schedule_plan.next_call["why"]


def test_cost_is_only_what_a_quote_supports():
    unpriced = {k: v for k, v in EXPEDITE.items() if k != "premium"}
    res = go(schedule=sched(options=[unpriced]))
    e = opt(res, "expedite-sg")
    assert e["incremental_cost"] is None and "No price is assumed" in e["cost_note"]


def test_a_sourced_substitution_price_difference_is_reported():
    res = go(schedule=sched(substitution_cost={"amount": 15000, "currency": "USD", "source": "Alternate quote p3"}))
    assert opt(res, "substitute")["incremental_cost"]["amount"] == 15000.0


def test_late_but_with_slack_is_keep_the_order():
    s = sched(items=[{"id": "T1", "name": "Transformer T1", "baseline_arrival_week": 75},
                     {"id": "SG", "name": "Switchgear", "arrival_week": 82, "vendor": "Switchgear vendor"}])
    res = go(schedule=s, target=None)
    rows = {r["line_id"]: r for r in res.ranking}
    assert rows["T1"]["action"] == "keep_order" and rows["T1"]["float_to_handoff_weeks"] == 7
    assert res.ranking[0]["line_id"] == "SG"   # the controlling line is ranked first
    assert rows["SG"]["float_to_handoff_weeks"] == 0


def test_the_ranking_marks_what_must_be_earlier_to_reach_a_target():
    res = go(target=4)
    rows = {r["line_id"]: r for r in res.ranking}
    assert rows["SG"]["action"] == "seek_earlier_date" and rows["SG"]["margin_to_deadline_weeks"] == -2   # due 80, needed by 78: negative margin means earlier
    # The substitute replaces T1, so the old order does not need a new date even though the baseline is late.
    assert res.best_schedule_plan.option_id == "substitute"
    assert rows["T1"]["action"] == "keep_order" and rows["T1"]["margin_to_deadline_weeks"] == -4


def test_the_arrival_window_is_part_of_the_brief():
    res = go()
    assert res.arrival["status"] == "conditional_on_quoted_terms" and res.arrival["start"] == "order"
    assert res.arrival["onsite_week_range"] == [30, 30]


def test_fractional_lead_times_round_up():
    res = go(alt=BASE_ALT.replace("30 weeks ARO", "7 months ARO"))
    assert res.arrival["onsite_week_range"] == [31, 31]          # 7 months = 30.33 weeks, rounded up
    assert res.milestone.weeks_earlier_alternate_ships == 51


def test_unstructured_quote_conditions_cannot_be_silently_discarded():
    quote = {**EXPEDITE, "conditions": "Factory slot is still pending"}
    res = go(schedule=sched(options=[quote], substitution_cost={"amount": 15000, "currency": "USD", "source": "Quote Q-7 p1"}))
    combined = opt(res, "substitute+expedite")
    assert "Factory slot is still pending" in combined["conditions"]
    assert res.buyer_action == "ask"
