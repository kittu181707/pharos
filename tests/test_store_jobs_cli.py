import json
import subprocess
import sys

from pharos.jobs import JobQueue
from pharos.schedule_network import NetworkRequest, assess_network
from pharos.store import Store


def cli(db, *args, expected=0):
    run = subprocess.run(
        [sys.executable, "-m", "pharos.jobs_cli", "--db", str(db), *map(str, args)],
        capture_output=True, text=True, timeout=12, check=False,
    )
    assert run.returncode == expected, (run.stdout, run.stderr)
    return json.loads(run.stdout) if expected == 0 else run.stderr


NETWORK = {
    "project_start": "2026-12-07", "calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": ["2026-12-09", "2026-12-08"]},
    "activities": [{"id": "pick", "duration": 1, "source": "supplier-confirmation"},
                   {"id": "deliver", "duration": 2, "predecessors": ["pick"], "source": "carrier-schedule"}],
}


def test_network_cli_submits_reuses_key_and_publishes_only_result(tmp_path):
    db, request = tmp_path / "local.db", tmp_path / "network.json"
    request.write_text(json.dumps(NETWORK), encoding="utf-8")
    first = cli(db, "submit", "schedule-network", "--key", "job-1", "--request", request)
    assert first == cli(db, "submit", "schedule-network", "--key", "job-1", "--request", request)
    assert cli(db, "work-once", "schedule-network", "--worker", "test") == {
        "status": "finished", "job_id": first["job_id"], "operation_status": "calculated",
    }
    job = cli(db, "show", first["job_id"])
    assert job["state"] == "succeeded"
    assert job["result"]["output"]["baseline"]["finish_boundary"] == "2026-12-14"
    assert "request" not in job and "idempotency_key" not in job
    assert cli(db, "work-once", "schedule-network", "--worker", "test") == {"status": "no_ready_job"}


def test_forecast_cli_preserves_insufficient_data_abstention(tmp_path):
    db, request = tmp_path / "standalone.db", tmp_path / "forecast.json"
    request.write_text(json.dumps({"family": "transformers", "region": "US", "supplier": "target",
                                   "as_of": "2026-12-07", "history": []}), encoding="utf-8")
    job = cli(db, "submit", "lead-time-forecast", "--key", "forecast-1", "--request", request)["job_id"]
    cli(db, "work-once", "lead-time-forecast", "--worker", "test")
    outcome = cli(db, "show", job)["result"]["output"]
    assert outcome["status"] == "insufficient_comparable_history" and outcome["estimate_days"] is None


def test_cli_reclaims_and_uses_post_calculation_checkpoint(tmp_path):
    db = tmp_path / "resume.db"
    queue = JobQueue(Store(str(db)), clock=lambda: 100)
    job = queue.submit("schedule-network:v1", "saved", NETWORK)
    original = queue.claim("schedule-network:v1", "old-worker", lease_seconds=1)
    result = {"status": "calculated", "output": assess_network(NetworkRequest.model_validate(NETWORK)),
              "checkpoint_marker": "the original attempt durably saved this output"}
    queue.checkpoint(original, {"stage": "computed", "kind": "schedule-network:v1", "result": result})

    resumed = cli(db, "work-once", "schedule-network", "--worker", "replacement")
    assert resumed["status"] == "finished"
    assert cli(db, "show", job)["attempts"] == 2
    assert cli(db, "show", job)["result"] == result


def test_cli_rejects_arbitrary_operations_and_duplicate_object_keys(tmp_path):
    db, request = tmp_path / "local.db", tmp_path / "invalid.json"
    request.write_text('{"project_start":"2026-12-07","project_start":"2026-12-08"}', encoding="utf-8")
    assert "duplicate object keys" in cli(db, "submit", "schedule-network", "--key", "x", "--request", request, expected=1)
    assert "invalid choice" in cli(db, "work-once", "arbitrary-module", "--worker", "local", expected=2)
    assert cli(db, "work-once", "schedule-network", "--worker", "local") == {"status": "no_ready_job"}


def test_resource_leveling_runs_as_a_fixed_resumable_operation(tmp_path):
    db, request = tmp_path / "level.db", tmp_path / "level.json"
    payload = {"project_start": "2026-12-07", "resources": [{"id": "crew", "units": 1, "source": "fixture"}],
               "activities": [{"id": "A", "duration": 1, "source": "fixture", "resource_demand": {"crew": 1}}]}
    request.write_text(json.dumps(payload), encoding="utf-8")
    job = cli(db, "submit", "resource-leveling", "--key", "leveling-fixture", "--request", request)["job_id"]
    assert cli(db, "work-once", "resource-leveling", "--worker", "test")["status"] == "finished"
    out = cli(db, "show", job)["result"]["output"]
    assert out["status"] == "scheduled" and out["finish_boundary"] == "2026-12-08"
