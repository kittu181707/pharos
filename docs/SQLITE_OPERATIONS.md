# Private SQLite operations

For a persistent single-host deployment set `PHAROS_DB` to an absolute path on a durable, writable local disk or container volume. Confirm the volume outlives container replacement; changing the environment variable alone does not make an ephemeral hosted disk durable. SQLite is suitable for this deployment shape, not separate serverless instances with independent files, or an unvalidated network file share. PostgreSQL and multi-host failover are not provided.

Use a versioned snapshot before an upgrade. Schema migration from an unversioned database preserves existing rows and updates SQLite's `user_version` inside a write transaction. A newer schema or missing required columns is rejected rather than silently initialized. Writes that merge project inputs or check duplicate document revisions are serialized across processes sharing the same file; request-level transactions still roll back as a unit.

```sh
uv run --locked python -m pharos.persistence backup /durable/pharos.db /backups/pharos-2026-12-07.db
uv run --locked python -m pharos.persistence verify /backups/pharos-2026-12-07.db
uv run --locked python -m pharos.persistence restore /backups/pharos-2026-12-07.db /durable/pharos-restored.db
```

The verify and restore commands also accept an optional `--sha256` argument for checking against a digest stored separately. The snapshot command verifies the SQLite structure and checks it using `PRAGMA quick_check`. It writes a consistent copy using SQLite's backup API, not a raw copy of a database file that might still have WAL writes. It reports schema version, row counts and a SHA-256 digest of the resulting copy. Backups and restores require a new destination in an existing directory that supports hard links. They do not overwrite a live database. A backup made during a write captures committed state, not uncommitted records.

**Restore drill:** stop private deployment workers, verify the backup, restore to a different durable path, point a test deployment at the restored file, and check a known case, historical decision and cited document page. Restart the production deployment pointed at the restored copy only after those checks; keep the original until the rollback window passes. Operator-controlled scheduling, external off-host backups, documented recovery objectives, and operational alerting are deployment responsibilities, not implemented by this command.

A snapshot contains uploaded private documents, decisions and case data. Keep it in an access-controlled directory or encrypted volume and transfer it only through an authorized channel. The CLI does not upload, encrypt or publish snapshots.

## Durable checkpoints for local workers

Schema version 2 adds a local job queue. The migration from version 1 is additive and keeps cases and historical decisions. Backups include the queue and report its row count separately. A pre-upgrade snapshot is required before downgrading to code that does not understand version 2.

Trusted application workers may use the Python API below; there is no HTTP route, daemon, or production workflow wired to it. Use a stable key for one intended job, not a new key for every network retry.

```python
from pharos.jobs import JobQueue, LostLease
from pharos.store import Store

queue = JobQueue(Store("/durable/pharos.db"))
job_id = queue.submit("case-review", "case-42-revision-3", {"document_ids": [11, 12]})
lease = queue.claim("case-review", "worker-1", lease_seconds=60)
if lease:
    try:
        # Do one replay-safe unit of work outside the database transaction.
        # After a crash, the next lease exposes the last committed checkpoint.
        prior = lease.checkpoint or {}
        queue.checkpoint(lease, {**prior, "last_document": 11})
    except LostLease:
        pass  # Stop this attempt; do not publish its result.
```

- Workers claim one job via a short transaction. A lease, at most one hour, can be renewed only while the attempt owns it. Use the same local UTC clock; wall-clock jumps or cross-host skew have not been validated.
- Save a checkpoint only after finishing a replay-safe unit. After a worker exits, the next claim after expiry can recover that checkpoint. Old attempts cannot write it or publish a result, even if a worker name is reused.
- `retry(lease, error_code)` retries with bounded exponential backoff up to the original attempt limit (one to ten). A later claim sweeps expired final attempts for that job kind. Use a brief error code, not sensitive stack traces. Leases and individual JSON payload/result/checkpoint objects are bounded, but disk quotas, retention, worker shutdown hooks and service monitoring are not provided.
- Same kind, idempotency key, input and policy return the same job ID. Changed inputs under an existing key are rejected. This is local queue deduplication and at-least-once processing, not exactly-once execution of writes outside SQLite. Use external idempotency keys for any authorized external side effect.
- Restore with workers for the original database stopped. A restored older snapshot can replay work whose newer completion was not part of the snapshot; do not run both queues and do not assume restoring undoes external actions.

### Run a job from the command line

The one-shot worker accepts only `schedule-network` and `lead-time-forecast`. It reads a local JSON file; it does not fetch external links, send messages, read paths mentioned by the input, execute commands from the request, or invoke a model. Inputs use the same schemas as the corresponding deterministic functions; the CLI limits each JSON request and result to 64 KiB.

```sh
uv run --locked python -m pharos.jobs_cli --db /durable/pharos.db submit schedule-network \
  --key project-42-rev-3 --request network.json
uv run --locked python -m pharos.jobs_cli --db /durable/pharos.db work-once schedule-network --worker host1
uv run --locked python -m pharos.jobs_cli --db /durable/pharos.db show 1
```

Use the ID reported by `submit` in place of `1`. Rerunning the same submission (same operation, key, JSON values and retry policy) returns the same ID. JSON key order and whitespace do not alter a job's identity; array order does. `work-once` claims at most one ready job for its named operation, and exits. Run it again after retry backoff or after an expired worker attempt. Choose a lease longer than the expected calculation; the CLI does not heartbeat during the calculation. If the worker crashes **after** committing its computed checkpoint, the reclaiming worker publishes that saved output without redoing the calculation. If it crashes earlier, the pure computation restarts. An expired or replaced attempt cannot publish.

`succeeded` means the worker recorded an outcome, not that the input supported an estimate or that the work is approved. Inspect `result.status` and the calculator outcome. Invalid calculation data and results exceeding the checkpoint bound are explicit terminal outcomes, not automatically retried. Local storage interruptions may trigger queue backoff; when the worker cannot record a retry, normal lease expiry remains the recovery path. An interactive shell or independently supervised local worker is still required.

Do not expose local job IDs or returned source excerpts on a hosted route without separate authenticated tenant and case authorization, retention rules and quotas.

For a resource-aware planning case, submit the fixed `resource-leveling` operation. A bounded candidate plan is checkpointed; no external side effects or optimization proof are implied. See [Resource leveling](RESOURCE_LEVELING.md).

## Local restore drill

The integration test below submits a new synthetic case through the authenticated
MCP endpoint, makes a live SQLite backup, commits a later revision, and then
terminates the server process. A second server boots from a checksum-verified
copy of the backup in a different state directory. The test verifies that it
serves the uploaded documents and decision history, returns the original
response for a keyed retry and accepts a new revision. It also checks that the
revision committed **after** the snapshot is not present in the restored history.

```sh
uv run --locked pytest -q tests/test_mcp_disaster_recovery.py
```

This is local recovery at a point in time, not a guarantee against loss since
the last snapshot, an off-host storage drill, or a production recovery time test.
Back up and restore every required tenant database and manage the credentials
separately under your deployment's approved policy.
