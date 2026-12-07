import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from pharos.jobs import IdempotencyConflict, JobQueue, LostLease
from pharos.persistence import copy_snapshot, inspect_snapshot
from pharos.store import SCHEMA, SCHEMA_VERSION, Store


def test_idempotency_and_one_active_lease_under_concurrent_claims(tmp_path):
    database = str(tmp_path / "jobs.db")
    work = JobQueue(Store(database), clock=lambda: 100)
    job = work.submit("quotes", "run-1", {"location": "US", "count": 3})
    assert job == work.submit("quotes", "run-1", {"count": 3, "location": "US"})
    with pytest.raises(IdempotencyConflict):
        work.submit("quotes", "run-1", {"count": 4})
    with pytest.raises(IdempotencyConflict):
        work.submit("quotes", "run-1", {"count": 3, "location": "US"}, max_attempts=4)

    def claim(n):
        return JobQueue(Store(database), clock=lambda: 100).claim("quotes", str(n))

    with ThreadPoolExecutor(max_workers=9) as pool:
        leases = [lease for lease in pool.map(claim, range(20)) if lease]
    assert len(leases) == 1
    assert leases[0].job_id == job


def test_crashed_worker_reclaims_saved_checkpoint_and_fences_old_attempt(tmp_path):
    db = str(tmp_path / "worker.db")
    now = [100]
    work = JobQueue(Store(db), clock=lambda: now[0])
    job = work.submit("documents", "case-17", {"files": 7})
    broken_worker = """
import os
import sys
from pharos.jobs import JobQueue
from pharos.store import Store
q = JobQueue(Store(sys.argv[1]), clock=lambda: 100)
lease = q.claim('documents', 'worker', lease_seconds=10)
q.checkpoint(lease, {'completed': [1, 2, 3]})
os._exit(17)
"""
    child = subprocess.run([sys.executable, "-c", broken_worker, db], timeout=15, check=False)
    assert child.returncode == 17
    recovered = JobQueue(Store(db), clock=lambda: now[0])
    now[0] = 109
    assert recovered.claim("documents", "second") is None
    now[0] = 110
    # Reuse the worker ID: the persisted attempt counter also fences stale handles.
    second = recovered.claim("documents", "worker", lease_seconds=5)
    assert second.attempt == 2 and second.checkpoint == {"completed": [1, 2, 3]}
    from dataclasses import replace
    stale = replace(second, attempt=1)
    for action in (lambda: recovered.checkpoint(stale, {}), lambda: recovered.renew(stale),
                   lambda: recovered.complete(stale, {}), lambda: recovered.retry(stale, "stale")):
        with pytest.raises(LostLease):
            action()
    recovered.complete(second, {"ok": True})
    assert recovered.get(job)["result"] == {"ok": True}
    assert recovered.claim("documents", "third") is None


def test_retry_backoff_renewal_and_expired_last_attempt(tmp_path):
    now = [300]
    queue = JobQueue(Store(str(tmp_path / "retry.db")), clock=lambda: now[0])
    job_id = queue.submit("reports", "retry-1", {}, max_attempts=2)
    first = queue.claim("reports", "worker", lease_seconds=3)
    now[0] = 302
    renewed = queue.renew(first, lease_seconds=8)
    assert renewed.expires_at == 310
    assert queue.retry(renewed, "source-unavailable") == "queued"
    assert queue.claim("reports", "second") is None
    now[0] = 303
    final = queue.claim("reports", "second", lease_seconds=2)
    assert final.attempt == 2
    now[0] = 305
    with pytest.raises(LostLease):
        queue.complete(final, {})
    assert queue.claim("reports", "third") is None
    assert queue.get(job_id)["state"] == "failed"
    assert queue.get(job_id)["last_error"] == "lease expired"


def test_explicit_failure_at_max_attempts_is_not_requeued(tmp_path):
    work = JobQueue(Store(str(tmp_path / "final.db")))
    job = work.submit("quotes", "permanent", {}, max_attempts=1)
    assert work.retry(work.claim("quotes", "worker"), "permanent") == "failed"
    assert work.get(job)["last_error"] == "permanent"
    assert work.claim("quotes", "worker") is None


def test_rejects_non_json_oversized_or_unbounded_input(tmp_path):
    q = JobQueue(Store(str(tmp_path / "bounds.db")))
    for input_ in ({1: "bad key"}, {"data": b"binary"}, {"value": float("nan")}, {"x": "a" * 66_000}):
        with pytest.raises(ValueError):
            q.submit("quotes", "invalid", input_)
    with pytest.raises(ValueError):
        q.submit("quotes", "invalid", {}, max_attempts=500)
    assert q.claim("quotes", "worker") is None


def test_v1_migration_and_snapshot_keep_job_checkpoints(tmp_path):
    path = tmp_path / "legacy_v1.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO cases(id,created) VALUES('preserved','2026-01-01')")
        conn.execute("PRAGMA user_version=1")
    assert inspect_snapshot(path)["schema_version"] == 1
    q = JobQueue(Store(str(path)), clock=lambda: 11)
    job = q.submit("quotes", "migrated", {})
    lease = q.claim("quotes", "worker")
    q.checkpoint(lease, {"progress": 5})
    dest = tmp_path / "restored.db"
    copied = copy_snapshot(path, dest)
    assert copied["schema_version"] == SCHEMA_VERSION
    assert copied["job_row_count"] == 1
    restored = Store(str(dest))
    assert restored.case_exists("preserved")
    assert JobQueue(restored).get(job)["checkpoint"] == {"progress": 5}
