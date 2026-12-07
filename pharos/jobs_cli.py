"""One-shot local worker for a fixed set of deterministic procurement jobs."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3

from pydantic import ValidationError

from .jobs import JobQueue, LostLease
from .lead_time_forecast import Request as ForecastRequest, forecast
from .schedule_network import NetworkRequest, assess_network
from .schedule_leveling import LevelingRequest, level_resources
from .store import Store

# Bump a kind's version rather than silently replaying old inputs through new logic.
_OPERATIONS = {
    "schedule-network": ("schedule-network:v1", NetworkRequest, assess_network),
    "resource-leveling": ("resource-leveling:v1", LevelingRequest, level_resources),
    "lead-time-forecast": ("lead-time-forecast:v1", ForecastRequest, forecast),
}
_MAX_INPUT_BYTES = 65_536


def _unique_fields(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError("Request JSON must not contain duplicate object keys.")
        data[key] = value
    return data


def submit_request(queue: JobQueue, operation: str, key: str, path: Path, max_attempts: int) -> int:
    kind, schema, _ = _OPERATIONS[operation]
    with path.open("rb") as stream:
        raw = stream.read(_MAX_INPUT_BYTES + 1)
    if len(raw) > _MAX_INPUT_BYTES:
        raise ValueError("Request file exceeds 64 KiB.")
    try:
        request = json.loads(raw, object_pairs_hook=_unique_fields)
        schema.model_validate(request)
    except (UnicodeError, json.JSONDecodeError, ValidationError, RecursionError) as exc:
        raise ValueError("Request does not match the selected operation's input schema.") from exc
    # Preserve the input's array order. Pydantic sets may otherwise serialize in a different
    # process-dependent order, creating a false idempotency conflict on the same request.
    return queue.submit(kind, key, request, max_attempts=max_attempts)


def work_once(queue: JobQueue, operation: str, worker: str, lease_seconds: int) -> dict:
    kind, schema, calculate = _OPERATIONS[operation]
    lease = queue.claim(kind, worker, lease_seconds=lease_seconds)
    if lease is None:
        return {"status": "no_ready_job"}
    try:
        committed = lease.checkpoint
        if (committed and committed.get("stage") == "computed" and committed.get("kind") == kind
                and isinstance(committed.get("result"), dict)):
            result = committed["result"]
        else:
            try:
                result = {"status": "calculated", "output": calculate(schema.model_validate(lease.request))}
            except ValueError:
                # The input is deterministic; retrying a cycle or duplicate references cannot fix it.
                result = {"status": "input_rejected", "message": "The supplied data failed the calculator's validation."}
            try:
                queue.checkpoint(lease, {"kind": kind, "stage": "computed", "result": result})
            except ValueError:
                result = {"status": "output_not_stored", "message": "Calculator output exceeded the local checkpoint bounds."}
                queue.checkpoint(lease, {"kind": kind, "stage": "computed", "result": result})
        queue.complete(lease, result)
        return {"status": "finished", "job_id": lease.job_id, "operation_status": result.get("status")}
    except LostLease:
        return {"status": "lease_lost", "job_id": lease.job_id}
    except (OSError, sqlite3.OperationalError):
        # Another worker can reclaim a lost process. Do not expose the underlying case data or path.
        try:
            state = queue.retry(lease, "local-storage-unavailable")
        except (LostLease, OSError, sqlite3.OperationalError):
            return {"status": "retry_not_recorded", "job_id": lease.job_id}
        return {"status": state, "job_id": lease.job_id}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="Durable local SQLite database path.")
    commands = parser.add_subparsers(dest="command", required=True)
    enqueue = commands.add_parser("submit")
    enqueue.add_argument("operation", choices=sorted(_OPERATIONS))
    enqueue.add_argument("--key", required=True)
    enqueue.add_argument("--request", required=True, type=Path, help="Local JSON request file.")
    enqueue.add_argument("--max-attempts", default=3, type=int)
    execute = commands.add_parser("work-once")
    execute.add_argument("operation", choices=sorted(_OPERATIONS))
    execute.add_argument("--worker", required=True)
    execute.add_argument("--lease-seconds", default=300, type=int)
    show = commands.add_parser("show")
    show.add_argument("job_id", type=int)
    args = parser.parse_args(argv)
    try:
        queue = JobQueue(Store(str(args.db.expanduser().resolve())))
        if args.command == "submit":
            response = {"job_id": submit_request(queue, args.operation, args.key, args.request, args.max_attempts)}
        elif args.command == "work-once":
            response = work_once(queue, args.operation, args.worker, args.lease_seconds)
        else:
            data = queue.get(args.job_id)
            if not data:
                parser.exit(1, "No local job with that ID.\n")
            response = {key: data[key] for key in ("id", "kind", "state", "attempts", "last_error", "result")}
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Local job operation failed: {exc}\n")
    print(json.dumps(response, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
