"""Coverage for synthetic local readiness reporting and failure accounting."""
import pytest

from eval.mcp_readiness import MAX_STARTUP_SECONDS, CallFailure, _observe, _rollup, run


@pytest.mark.parametrize(("samples", "startup"), [(0, 4), (13, 4), (3, 0), (3, MAX_STARTUP_SECONDS + 1), (True, 2)])
def test_probe_input_is_bounded(samples, startup):
    with pytest.raises(ValueError, match="samples"):
        run(samples, startup)


def test_unattempted_samples_and_distinct_failures_cannot_look_healthy():
    def fail(kind):
        raise CallFailure(kind)

    assert _rollup([])["sample_success_fraction"] is None
    summary = _rollup([_observe(lambda: fail("transport")), _observe(lambda: fail("timeout")),
                       _observe(lambda: fail("STORAGE_UNAVAILABLE")), _observe(lambda: None)])
    assert summary["attempted"] == 4 and summary["successful"] == 1
    assert summary["sample_success_fraction"] == 0.25
    assert summary["failure_taxonomy"] == {"transport": 1, "timeout": 1, "STORAGE_UNAVAILABLE": 1}


def test_actual_auth_service_stays_healthy_reopens_case_and_separates_planned_stop():
    report = run(samples=2)
    assert report["status"] == "scenario_passed", report
    assert report["kind"] == "local_authenticated_loopback_controlled_restart"
    assert report["environment"]["model_enabled"] is False
    phases = report["phases"]
    assert phases["cold_start"]["first_ready_ms_since_phase_start"] > 0
    assert phases["recovery_start"]["first_ready_ms_since_phase_start"] > 0
    assert phases["seed"]["error"] is None
    for name in ("steady", "recovered_steady"):
        phase = phases[name]
        assert phase["successful"] == phase["attempted"] == 2
        assert phase["failure_taxonomy"] == {} and phase["sample_success_fraction"] == 1
    planned = phases["planned_stop"]
    assert planned["attempted"] == 2 and planned["sample_success_fraction"] == 0
    assert planned["successful"] == 0 and planned["failure_taxonomy"] == {"transport": 2}
    assert report["first_restored_case_ms_since_observed_stop"] > phases["recovery_start"]["first_ready_ms_since_phase_start"]
