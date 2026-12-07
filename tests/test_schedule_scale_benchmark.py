"""Small deterministic proof of the synthetic benchmark and its independent checks."""
import pytest

from eval import schedule_scale
from pharos.schedule_network import NetworkRequest, assess_network


def test_shuffled_multi_zone_benchmark_runs_at_actual_planner_boundary():
    result = schedule_scale.benchmark(lines=95, repeats=2, seed=2027)
    assert result["procurement_lines"] == 95
    assert result["activities"] == 95 * 4 + 3 * 2 + 2
    assert result["dependencies"] > result["activities"]
    assert result["resource_assignments"] > 95
    assert result["scenarios"] == 4
    assert result["baseline"]["overloaded_intervals"] > 0
    assert len(result["planner_ms_runs"]) == 2
    assert len(result["response_sha256"]) == 64


@pytest.mark.parametrize("corruption", ["dates", "capacity", "risk"])
def test_oracle_rejects_corrupted_planner_outputs(corruption):
    raw = schedule_scale.fixture(41, 602)
    result = assess_network(NetworkRequest.model_validate(raw))
    if corruption == "risk":
        result["risk_distribution"]["late_probability"] += 0.1
        with pytest.raises(ValueError, match="late weight"):
            schedule_scale._check_risks(result, raw)
    else:
        baseline = result["baseline"]
        if corruption == "dates":
            baseline["activities"][0]["start"] = "2099-12-31"
        else:
            baseline["resource_capacity"]["overloaded_intervals"] += 1
        with pytest.raises(ValueError, match="schedule for|overload interval count"):
            schedule_scale._check_scenario(baseline, schedule_scale._reference(raw, {}), raw["required_finish"])
