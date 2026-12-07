"""Interrupt a real local CLI worker at controlled persistence boundaries."""
import json
import subprocess
import sys
import time
from contextlib import contextmanager

import pytest
from test_store_jobs_cli import cli

from pharos.jobs import JobQueue
from pharos.store import Store

# Test plumbing runs only in a disposable subprocess. Keep the production
# parser, job work loop, calculator and SQLite methods; wrap selected return
# boundaries and supply a logical clock to avoid real-time lease races.
DRIVER = r"""
import os
import sys
from pathlib import Path

from pharos import jobs_cli
from pharos.jobs import JobQueue

phase, clock, marker, calculate_marker, *argv = sys.argv[1:]


def pause_here():
    marker_path = Path(marker)
    temporary = marker_path.with_suffix(".pending")
    temporary.write_text(phase, encoding="utf-8")
    os.replace(temporary, marker_path)
    # Parent owns this pipe, keeps it open, and terminates this test process.
    sys.stdin.read()
    raise RuntimeError("Test controller did not terminate the paused worker")


class TestQueue(JobQueue):
    def __init__(self, store):
        super().__init__(store, clock=lambda: float(clock))

    def claim(self, *args, **kwargs):
        lease = super().claim(*args, **kwargs)
        if phase == "claimed" and lease is not None:
            pause_here()
        return lease

    def checkpoint(self, lease, state):
        super().checkpoint(lease, state)
        if phase == "checkpointed":
            pause_here()


kind, schema, calculator = jobs_cli._OPERATIONS["schedule-network"]


def marked_calculator(request):
    Path(calculate_marker).touch()
    return calculator(request)


jobs_cli.JobQueue = TestQueue
jobs_cli._OPERATIONS["schedule-network"] = (kind, schema, marked_calculator)
raise SystemExit(jobs_cli.main(argv))
"""

NETWORK = {
    "project_start": "2026-12-07",
    "calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": ["2026-12-10"]},
    "activities": [
        {"id": "approval", "duration": 2, "source": "Synthetic approved drawing sequence"},
        {"id": "factory", "duration": 3, "predecessors": ["approval"], "source": "Synthetic factory roster"},
        {"id": "controls", "duration": 4, "source": "Synthetic site control delivery"},
        {"id": "handoff", "duration": 1, "predecessors": ["factory", "controls"], "source": "Synthetic handoff plan"},
    ],
    "plans": [{"id": "shorter-production", "changes": [
        {"activity": "factory", "duration": 2, "source": "Synthetic reviewed expedite scenario"},
    ]}],
    "required_finish": "2026-12-15",
}


def _command(db, phase, clock, marker, calculate_marker):
    return [sys.executable, "-c", DRIVER, phase, str(clock), str(marker), str(calculate_marker),
            "--db", str(db), "work-once", "schedule-network", "--worker", "test-worker", "--lease-seconds", "10"]


@contextmanager
def _paused_worker(command, marker, phase):
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            deadline = time.monotonic() + 15
            while not marker.exists():
                if process.poll() is not None:
                    error = process.communicate(timeout=5)[1].decode(errors="replace")
                    pytest.fail(f"Controlled worker exited before {phase}: {error}")
                if time.monotonic() > deadline:
                    pytest.fail(f"Controlled worker did not reach {phase}.")
                time.sleep(0.02)
            assert marker.read_text(encoding="utf-8") == phase
            assert process.poll() is None
            yield process
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def _worker(command):
    process = subprocess.run(command, capture_output=True, text=True, timeout=12, check=False)
    assert process.returncode == 0, process.stderr
    return json.loads(process.stdout)


@pytest.mark.parametrize("phase", ["claimed", "checkpointed"])
def test_interrupted_worker_recovers_at_lease_expiry_and_matches_uninterrupted_cli(tmp_path, phase):
    db, request = tmp_path / "queue.db", tmp_path / "network.json"
    request.write_text(json.dumps(NETWORK), encoding="utf-8")
    submission = cli(db, "submit", "schedule-network", "--key", "interrupt", "--request", request, "--max-attempts", 2)
    job_id = submission["job_id"]
    queue = JobQueue(Store(str(db)))
    clock = queue.get(job_id)["ready_at"] + 1
    marker, original_compute = tmp_path / "progress", tmp_path / "compute-original"
    original = _command(db, phase, clock, marker, original_compute)
    with _paused_worker(original, marker, phase) as proc:
        leased = queue.get(job_id)
        assert leased["state"] == "leased" and leased["attempts"] == 1
        assert leased["lease_until"] == clock + 10
        assert leased["result"] is None
        assert bool(leased["checkpoint"]) == (phase == "checkpointed")
        assert original_compute.exists() == (phase == "checkpointed")
        if leased["checkpoint"]:
            assert leased["checkpoint"]["stage"] == "computed"
        proc.kill()
        assert proc.wait(timeout=5) != 0
    assert queue.get(job_id)["attempts"] == 1

    recovered_compute = tmp_path / "compute-replacement"
    before_expiry = _command(db, "run", clock + 9.75, marker, recovered_compute)
    assert _worker(before_expiry) == {"status": "no_ready_job"}
    assert queue.get(job_id)["attempts"] == 1 and not recovered_compute.exists()

    recovered = _command(db, "run", clock + 10, marker, recovered_compute)
    assert _worker(recovered) == {"status": "finished", "job_id": job_id, "operation_status": "calculated"}
    assert recovered_compute.exists() == (phase == "claimed")
    result = cli(db, "show", job_id)
    assert result["state"] == "succeeded" and result["attempts"] == 2 and result["last_error"] is None
    assert queue.get(job_id)["lease_until"] is None and queue.get(job_id)["owner"] is None
    assert result["result"]["output"]["baseline"]["finish_boundary"] == "2026-12-16"
    assert result["result"]["output"]["plans"][0]["finish_boundary"] == "2026-12-15"
    if leased["checkpoint"]:
        assert leased["checkpoint"]["result"] == result["result"]

    # A normal CLI invocation on a clean job is our full-output reference,
    # without test clock injections or scheduling hooks.
    control_id = cli(db, "submit", "schedule-network", "--key", "reference", "--request", request)["job_id"]
    assert cli(db, "work-once", "schedule-network", "--worker", "ordinary-worker")["status"] == "finished"
    reference = cli(db, "show", control_id)
    assert reference["attempts"] == 1
    assert reference["result"] == result["result"]


def test_interruption_at_last_allowed_attempt_is_terminal_even_with_unpublished_checkpoint(tmp_path):
    db, request = tmp_path / "final.db", tmp_path / "network.json"
    request.write_text(json.dumps(NETWORK), encoding="utf-8")
    job_id = cli(db, "submit", "schedule-network", "--key", "only-once", "--request", request,
                 "--max-attempts", 1)["job_id"]
    queue = JobQueue(Store(str(db)))
    clock = queue.get(job_id)["ready_at"] + 1
    marker, compute = tmp_path / "progress", tmp_path / "worker-ran"
    original = _command(db, "checkpointed", clock, marker, compute)
    with _paused_worker(original, marker, "checkpointed") as proc:
        assert queue.get(job_id)["checkpoint"]["stage"] == "computed"
        proc.kill()
        assert proc.wait(timeout=5) != 0
    replacement_compute = tmp_path / "replacement-ran"
    assert _worker(_command(db, "run", clock + 10, marker, replacement_compute)) == {"status": "no_ready_job"}
    terminal = cli(db, "show", job_id)
    assert (terminal["state"], terminal["attempts"], terminal["last_error"]) == ("failed", 1, "lease expired")
    assert terminal["result"] is None and not replacement_compute.exists()
