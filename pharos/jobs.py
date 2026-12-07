"""Local durable checkpoint/lease primitives. No worker or remote execution service."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from time import time
from typing import Callable

from .store import Store

_JSON_LIMIT = 65_536
_LEASE_LIMIT = 3600
_ATTEMPT_LIMIT = 10
_MAX_DEPTH = 32
_MAX_NODES = 10_000


class LostLease(RuntimeError):
    """The caller must stop writing: the lease expired, ended, or was reclaimed."""


class IdempotencyConflict(ValueError):
    """This idempotency key names different input or retry policy."""


@dataclass(frozen=True, slots=True)
class Lease:
    job_id: int
    owner: str
    attempt: int
    expires_at: float
    request: dict
    checkpoint: dict | None


def _label(value: str, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError(f"{name} must be a nonempty string of at most 128 characters.")
    return value


def _integer(value: int, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}.")
    return value


def _json(value: dict) -> str:
    if not isinstance(value, dict):
        raise ValueError("Job payloads and checkpoints must be JSON objects.")
    pending = [(value, 0)]
    visited = 0
    minimum_chars = 0
    while pending:
        item, depth = pending.pop()
        visited += 1
        if depth > _MAX_DEPTH or visited + len(pending) > _MAX_NODES:
            raise ValueError("Job payload exceeds its nesting or item bound.")
        if type(item) is dict:
            if len(item) + len(pending) + visited > _MAX_NODES or any(type(key) is not str for key in item):
                raise ValueError("Job object keys must be strings and the item bound must be respected.")
            minimum_chars += sum(len(key) for key in item)
            pending.extend((child, depth + 1) for child in item.values())
        elif type(item) is list:
            if len(item) + len(pending) + visited > _MAX_NODES:
                raise ValueError("Job payload exceeds its item bound.")
            pending.extend((child, depth + 1) for child in item)
        elif type(item) is str:
            minimum_chars += len(item)
        elif type(item) is int and item.bit_length() > 512:
            raise ValueError("Job payload integer exceeds its numeric bound.")
        elif item is not None and type(item) not in {int, float, bool}:
            raise ValueError("Job payload must contain only JSON values.")
        if minimum_chars > _JSON_LIMIT:
            raise ValueError("Job payload exceeds the 64 KiB serialized size limit.")
    try:
        encoded = json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Job payload is not finite, acyclic JSON.") from exc
    if len(encoded.encode("ascii")) > _JSON_LIMIT:
        raise ValueError("Job payload exceeds the 64 KiB serialized size limit.")
    return encoded


def _decode(data: str | None) -> dict | None:
    return json.loads(data) if data is not None else None


class JobQueue:
    """Atomic queue operations for trusted workers sharing one writable host and clock."""

    def __init__(self, store: Store, *, clock: Callable[[], float] = time):
        if store.path == ":memory:":
            raise ValueError("A durable local SQLite path is required for jobs.")
        self._store = store
        self._clock = clock

    def _now(self) -> float:
        now = self._clock()
        if not math.isfinite(now):
            raise ValueError("Job clock must return finite epoch seconds.")
        return now

    def submit(self, kind: str, key: str, request: dict, *, max_attempts: int = 3) -> int:
        """Return the same local job ID for the same kind/key/request/attempt limit."""
        _label(kind, "kind")
        _label(key, "idempotency key")
        _integer(max_attempts, "max attempts", 1, _ATTEMPT_LIMIT)
        payload = _json(request)
        with self._store._write_conn() as conn:
            conn.execute(
                "INSERT INTO jobs(kind, idempotency_key, request_json, state, max_attempts, ready_at) "
                "VALUES(?,?,?,'queued',?,?) ON CONFLICT(kind,idempotency_key) DO NOTHING",
                (kind, key, payload, max_attempts, self._now()),
            )
            record = conn.execute(
                "SELECT id, request_json, max_attempts FROM jobs WHERE kind=? AND idempotency_key=?", (kind, key),
            ).fetchone()
            if record["request_json"] != payload or record["max_attempts"] != max_attempts:
                raise IdempotencyConflict("The idempotency key already belongs to a different job.")
            return record["id"]

    def claim(self, kind: str, worker: str, *, lease_seconds: int = 60) -> Lease | None:
        """Claim one ready job. Expired attempts count toward the terminal retry bound."""
        _label(kind, "kind")
        _label(worker, "worker")
        _integer(lease_seconds, "lease duration", 1, _LEASE_LIMIT)
        with self._store._write_conn() as conn:
            now = self._now()
            conn.execute(
                "UPDATE jobs SET state='failed', owner=NULL, lease_until=NULL, last_error='lease expired' "
                "WHERE id IN (SELECT id FROM jobs WHERE kind=? AND state='leased' AND lease_until<=? "
                "AND attempts>=max_attempts ORDER BY lease_until, id LIMIT 64)", (kind, now),
            )
            row = conn.execute(
                "SELECT id, attempts, request_json, checkpoint_json FROM jobs WHERE kind=? AND attempts<max_attempts "
                "AND ((state='queued' AND ready_at<=?) OR (state='leased' AND lease_until<=?)) "
                "ORDER BY CASE WHEN state='leased' THEN lease_until ELSE ready_at END, id LIMIT 1", (kind, now, now),
            ).fetchone()
            if row is None:
                return None
            expires = now + lease_seconds
            attempt = row["attempts"] + 1
            conn.execute(
                "UPDATE jobs SET state='leased', attempts=?, owner=?, lease_until=? WHERE id=?",
                (attempt, worker, expires, row["id"]),
            )
            return Lease(row["id"], worker, attempt, expires,
                         json.loads(row["request_json"]), _decode(row["checkpoint_json"]))

    @staticmethod
    def _guard(conn, lease: Lease, now: float):
        row = conn.execute(
            "SELECT max_attempts, request_json, checkpoint_json FROM jobs "
            "WHERE id=? AND state='leased' AND owner=? AND attempts=? AND lease_until>?",
            (lease.job_id, lease.owner, lease.attempt, now),
        ).fetchone()
        if row is None:
            raise LostLease("The worker no longer owns this attempt.")
        return row

    def renew(self, lease: Lease, *, lease_seconds: int = 60) -> Lease:
        _integer(lease_seconds, "lease duration", 1, _LEASE_LIMIT)
        with self._store._write_conn() as conn:
            now = self._now()
            row = self._guard(conn, lease, now)
            until = now + lease_seconds
            conn.execute("UPDATE jobs SET lease_until=? WHERE id=?", (until, lease.job_id))
            return Lease(lease.job_id, lease.owner, lease.attempt, until,
                         json.loads(row["request_json"]), _decode(row["checkpoint_json"]))

    def checkpoint(self, lease: Lease, state: dict) -> None:
        content = _json(state)
        with self._store._write_conn() as conn:
            self._guard(conn, lease, self._now())
            conn.execute("UPDATE jobs SET checkpoint_json=? WHERE id=?", (content, lease.job_id))

    def complete(self, lease: Lease, result: dict) -> None:
        content = _json(result)
        with self._store._write_conn() as conn:
            self._guard(conn, lease, self._now())
            conn.execute(
                "UPDATE jobs SET state='succeeded', result_json=?, owner=NULL, lease_until=NULL, last_error=NULL WHERE id=?",
                (content, lease.job_id),
            )

    def retry(self, lease: Lease, error: str) -> str:
        """Delay retry exponentially, or mark failed when attempts are exhausted."""
        _label(error, "error code")
        with self._store._write_conn() as conn:
            now = self._now()
            row = self._guard(conn, lease, now)
            state = "queued" if lease.attempt < row["max_attempts"] else "failed"
            delay = min(2 ** (lease.attempt - 1), 300)
            conn.execute(
                "UPDATE jobs SET state=?, ready_at=?, owner=NULL, lease_until=NULL, last_error=? WHERE id=?",
                (state, now + delay if state == "queued" else now, error, lease.job_id),
            )
            return state

    def get(self, job_id: int) -> dict | None:
        with self._store._conn() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            return None
        public = dict(row)
        for field in ("request", "checkpoint", "result"):
            public[field] = _decode(public.pop(f"{field}_json"))
        return public
