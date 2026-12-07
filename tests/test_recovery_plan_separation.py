from pathlib import Path

from pharos import blind_eval
from pharos.core import decide_and_ask
from pharos.schemas import CaseInput
from pharos.store import Store

CASES = Path(__file__).parents[1] / "eval" / "sealed" / "independent-round1"


def brief(case, **kwargs):
    return decide_and_ask(CaseInput(package_dir=str(CASES / case), **kwargs), Store(":memory:"))


def lines(plan):
    return {row.line_id: row for row in plan.line_actions}


def test_ironwood_separates_slower_substitute_from_uneconomic_expedite():
    result = brief("ironwood-02")
    assert result.answer == "yes" and result.milestone.max_recoverable_weeks == 12
    assert result.substitute_answer == "no" and result.substitute_recovery_weeks == -20
    assert result.substitute_plan.recovery_weeks_best == -20
    assert result.schedule_answer == "met" and result.best_schedule_plan.option_id == "t1-rush"
    assert result.best_schedule_plan.recovery_weeks_conservative == 12
    assert "meets the schedule target" in result.headline and "$12,000 more" in result.headline
    assert result.buyer_action == "keep" and result.buyer_plan_id == "keep" and result.next_call is None
    assert lines(result.best_schedule_plan)["T1"].action == "confirm_date"


def test_granite_keeps_deadline_slack_separate_from_requested_recovery():
    result = brief("granite-01")
    baseline = result.baseline_plan
    assert baseline.hard_deadline_status == "met" and baseline.hard_deadline_slack_weeks == 14
    assert baseline.requested_target_status == "not_met"
    assert lines(baseline)["T1"].action == "keep_order"
    assert lines(baseline)["T1"].recovery_target_margin_weeks == -4
    assert result.best_schedule_plan.requested_target_status == "met" and result.buyer_action == "keep"
    assert result.answer == "yes" and result.milestone.max_recoverable_weeks == 8
    assert result.next_call is None


def test_proposed_plan_calls_switchgear_or_resolves_an_undated_approval():
    result = brief("granite-02")
    assert result.schedule_answer == "not_met"
    gear = lines(result.best_schedule_plan)["SG"]
    assert gear.action == "seek_earlier_date" and "week 66" in gear.instruction
    assert result.next_call["party"] == "Foxglove Switchgear"

    approval = brief("hollowbrook-02")
    assert approval.schedule_answer == "needs_data" and approval.best_schedule_plan is None
    assert lines(approval.substitute_plan)["T1"].action == "resolve_condition"
    assert approval.substitute_plan.next_call["party"] == "Alder Peak Electric"
    assert "drawing approval date" in approval.substitute_plan.next_call["why"]


def test_late_line_with_an_open_condition_calls_the_owner_before_seeking_a_date():
    import json

    schedule = json.loads((CASES / "granite-02" / "schedule.json").read_text())
    schedule["items"][1]["baseline_conditions"] = [{"description": "Confirm the drawing approval week", "source": "Drawing log"}]
    result = brief("granite-02", project_facts={"schedule": schedule})
    gear = lines(result.best_schedule_plan)["SG"]
    assert gear.recovery_target_margin_weeks == -8
    assert gear.action == "resolve_condition" and "drawing approval week" in gear.instruction
    assert result.next_call["party"] == "Foxglove Switchgear"


def test_independent_schedule_fields_keep_elevator_clearance_and_other_holds_separate():
    guarded = brief("hollowbrook-01")
    states = {f.key: f.label for f in guarded.findings}
    assert states["weight:elevator"] == "cleared"
    assert all(states[key] == "not_stated" for key in ("dims:door", "dims:ceiling", "weight:slab"))
    assert guarded.answer == "yes" and guarded.schedule_answer == "met"
    assert guarded.buyer_action == "switch" and guarded.buyer_plan_id == "substitute"
    assert any("dimensions" in condition.lower() for condition in guarded.conditions)
    route = brief("juniper-01")
    assert route.schedule_answer == "conditional"
    assert lines(route.best_schedule_plan)["T1"].action == "resolve_condition"
    assert route.best_schedule_plan.next_call["party"] == "Summit Rigging"


def test_evaluator_scores_the_new_axes_without_reinterpreting_legacy_labels():
    expected = {"answer": "yes", "max_recoverable_weeks": 12,
                "substitute_answer": "no", "substitute_recovery_weeks": -20, "schedule_answer": "met",
                "best_plan_id": "t1-rush", "best_plan_recovery_weeks": 12, "buyer_action": "keep",
                "buyer_plan_id": "keep", "proposed_line_actions": {"T1": "confirm_date"}, "next_call_party": None}
    label = {"kind": "decide", "expected": expected}
    checks = blind_eval.run_scenario(CASES / "ironwood-02", label)["checks"]
    assert checks.keys() == blind_eval._expected_checks(label).keys()
    assert all(check["ok"] for check in checks.values()), checks
    assert {blind_eval._decision_group(key) for key in checks} == {"schedule", "buying", "po_actions", "next_call"}


def test_evaluator_distinguishes_a_correct_contact_from_the_wrong_question():
    expected = {"next_call_party": "Summit Rigging", "next_call_contains": ["roof hatch", "week 3"],
                "plan_next_call_contains": ["ROOF  hatch", "week 38"]}
    label = {"kind": "decide", "expected": expected}
    checks = blind_eval.run_scenario(CASES / "juniper-01", label)["checks"]
    assert checks.keys() == blind_eval._expected_checks(label).keys()
    assert checks["next_call_party"]["ok"]
    assert not checks["next_call_contains"]["ok"]
    assert checks["plan_next_call_contains"]["ok"]
