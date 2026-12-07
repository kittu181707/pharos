import pytest

from eval.mcp_workload import Observation, fixture, run, summarize


def test_nearest_rank_reports_known_sample_limits_and_excludes_failures():
    samples = [Observation("stage", i) for i in range(1, 101)] + [Observation("stage", 350, "timeout")]
    stats = summarize(samples)
    assert stats == {
        "attempted": 101, "successful": 100, "failures": {"timeout": 1},
        "success_latency_ms": {"p50": 50, "p95": 95, "p99": 99, "max": 100}, "attempt_max_ms": 350,
    }
    under = summarize(samples[:19])
    assert under["success_latency_ms"] == {"p50": 10, "p95": None, "p99": None, "max": 19}
    assert summarize([])["success_latency_ms"]["p50"] is None


def test_pdf_fixture_is_deterministic_and_tenant_specs_differ():
    assert fixture(0, "pdf") == fixture(0, "pdf")
    assert fixture(1, "pdf")[0] != fixture(0, "pdf")[0]
    assert fixture(0, "pdf")[-1]["content_base64"] == fixture(1, "pdf")[-1]["content_base64"]


def test_out_of_bounds_rejected_before_start():
    with pytest.raises(ValueError, match="bounded"):
        run([16], 200, 4, 15)
    with pytest.raises(ValueError, match="bounded"):
        run([2, 2], 2, 4, 15)


def test_measured_loopback_smoke_covers_both_tenants_and_formats():
    result = run([2], 2, 4, 15)
    assert result["config"]["model_enabled"] is False
    tier = result["tiers"][0]
    assert tier["startup_through_initialize_and_list_ms"] > 0
    assert tier["tools_advertised"] == 18
    assert tier["flows_completed"] == tier["flows_planned"] == 4
    assert tier["flows_aborted"] == 0
    assert tier["calls"]["successful"] == tier["calls"]["attempted"] == 12
    assert tier["client_initialize"]["successful"] == 2
    assert tier["end_to_end"]["successful"] == 4
    assert tier["end_to_end"]["success_latency_ms"]["p50"] > 0
    assert tier["end_to_end"]["success_latency_ms"]["p99"] is None
    assert tier["end_to_end_by_format"]["pdf"]["attempted"] == 2
    assert set(tier["stages"]) == {
        f"{fmt}/{stage}" for fmt in ("text", "pdf")
        for stage in ("upload_submittal", "reopen_submittal", "recovery_brief")
    }
    assert tier["isolation_validation"] == {
        "expected_cross_tenant_case_collisions": 2, "checks_attempted": 12, "checks_passed": 12, "mismatches": 0,
    }
