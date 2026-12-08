"""Ground-truth checks on generated schedule scenarios, not observed project outcomes."""

import pytest
from pydantic import ValidationError

from pharos.schedule_sim import (
    ScheduleSimulationRequest, SimTask, schedule_deterministic, simulate_schedule_risk,
)


def solve(tasks, **kwargs):
    return simulate_schedule_risk(ScheduleSimulationRequest.model_validate({
        "tasks": [{"source": f"Fixture scenario row {i + 2}", **t} for i, t in enumerate(tasks)],
        "n_simulations": 12, **kwargs,
    }))


def test_discrete_duration_percentiles_probability_sources_and_upstream_criticality():
    result = solve([
        {"task_id": "press", "duration_dist": {"kind": "empirical", "samples": [2, 8]}},
        {"task_id": "signed", "duration_weeks": 1, "predecessors": ["press"]},
        {"task_id": "ready", "is_milestone": True, "predecessors": ["signed"]},
        {"task_id": "parallel", "duration_weeks": 1},
    ], n_simulations=1000, seed=82, deadline_week=4, deadline_source="Fixture dated commitment")
    assert (result.completion.p10, result.completion.p50, result.completion.p90) == (3, 9, 9)
    assert result.prob_on_time == pytest.approx(.5, abs=.05)
    assert result.milestones["ready"] == result.completion
    assert result.criticality_index == {"press": 1.0, "signed": 1.0, "ready": 1.0}
    assert result.task_sources["signed"] == "Fixture scenario row 3"
    assert result.deadline_source == "Fixture dated commitment"
    assert result.status == "needs_human" and result.confidence == 0 and result.decision_confidence is None
    assert len(result.needs_human) == 2 and result.confidence_basis
    assert result.meta and result.meta.cost_usd == 0 and not result.meta.models_used


@pytest.mark.parametrize(("rel_type", "lag", "expected_finish"), [
    ("FS", 2, 10),
    ("SS", 2, 5),
    ("FF", 2, 9),
    ("SF", 2, 4),
])
def test_every_relation_honors_offsets_and_reports_milestone_separately(rel_type, lag, expected_finish):
    result = solve([
        {"task_id": "A", "duration_weeks": 5, "earliest_start_week": 2},
        {"task_id": "B", "duration_weeks": 1, "is_milestone": True,
         "dependencies": [{"predecessor_id": "A", "rel_type": rel_type, "lag_weeks": lag}]},
    ])
    # B has its own one-week duration; the total project still waits for A.
    assert result.milestones["B"].p50 == expected_finish
    assert result.completion.p50 == max(7, expected_finish)


def test_parallel_capacity_and_split_lots_guard_both_arrivals_and_handoff():
    result = solve([
        {"task_id": "release", "duration_weeks": 5},
        {"task_id": "panels", "predecessors": ["release"], "split_lots": [
            {"lot_id": "red", "quantity_fraction": .6, "ready_week": 1, "install_duration_weeks": 2, "resource_id": "crew"},
            {"lot_id": "blue", "quantity_fraction": .4, "ready_week": 2, "install_duration_weeks": 2, "resource_id": "crew"},
        ]},
        {"task_id": "handoff", "predecessors": ["panels"], "is_milestone": True},
    ], resources=[{"resource_id": "crew", "capacity": 1, "source": "Fixture crew roster line 1"}])
    assert result.completion.p50 == 9
    assert result.milestones["handoff"].max == 9
    assert result.criticality_index == {}
    assert result.resource_sources["crew"] == "Fixture crew roster line 1"


@pytest.mark.parametrize(("tasks", "phrase"), [
    ([{"task_id": "x", "predecessors": ["other"]}], "unknown predecessor"),
    ([{"task_id": "x", "predecessors": ["y"]}, {"task_id": "y", "predecessors": ["x"]}], "Cycle"),
    ([{"task_id": "x"}, {"task_id": "x"}], "Duplicate"),
    ([{"task_id": "x", "resource_requirements": {"missing": 1}}], "undeclared finite resource"),
    ([{"task_id": "x", "mfg_group": "missing"}], "Declare sourced capacity"),
])
def test_incomplete_or_inconsistent_graphs_explicitly_reject(tasks, phrase):
    with pytest.raises(ValueError, match=phrase):
        solve(tasks)


def test_unsupported_observations_and_input_limits_fail_closed():
    with pytest.raises(ValidationError, match="needs a source|need a source"):
        ScheduleSimulationRequest(tasks=[SimTask(task_id="no-source")])
    with pytest.raises(ValidationError, match="100%"):
        SimTask.model_validate({"task_id": "bad-lots", "split_lots": [
            {"lot_id": "one", "quantity_fraction": .5, "ready_week": 0},
        ]})
    with pytest.raises(ValidationError):
        solve([{"task_id": "x", "duration_weeks": float("nan")}])
    with pytest.raises(ValueError, match="explicitly declared milestones"):
        solve([{"task_id": "x"}], target_milestone_ids=["x"])
    tasks = [{"task_id": str(i), "duration_weeks": 1} for i in range(102)]
    with pytest.raises(ValueError, match="simulation-work budget"):
        solve(tasks, n_simulations=2000)


def test_5000_line_deterministic_chain_with_exact_finish_and_zero_float():
    tasks = [SimTask(task_id=str(i), duration_weeks=.25, predecessors=[str(i - 1)] if i else [])
             for i in range(5000)]
    result = schedule_deterministic(tasks)
    assert result.completion_week == 1250
    assert result.tasks["2500"].start_week == 625
    assert result.tasks["2500"].total_float_weeks == 0
    assert len(result.critical_path_ids) == 5000
