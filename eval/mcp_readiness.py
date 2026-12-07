"""Probe a disposable authenticated loopback MCP worker across one controlled restart."""
from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import socket
import subprocess
import sys
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from eval.mcp_workload import ROOT, CallFailure, _call, _client, _initialize, _rpc, _submittal_expected, fixture

CASE = "synthetic-readiness-probe"
PRINCIPAL = "readiness-project"
RATING = 1500
PER_REQUEST_SECONDS = 0.3
DEFAULT_STARTUP_SECONDS = 20.0 if sys.platform == "win32" else 6.0
MAX_STARTUP_SECONDS = 24 if sys.platform == "win32" else 8
# Winsock can take about two seconds to report a refused loopback connection.
STOP_CONNECT_SECONDS = 3.0 if sys.platform == "win32" else PER_REQUEST_SECONDS
POLL_SECONDS = 0.07


def _elapsed_ms(start):
    return round((time.perf_counter() - start) * 1000, 3)


@contextmanager
def _worker(port, state, key):
    inherited = {"PATH", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR"}
    env = {name: val for name, val in os.environ.items() if name in inherited}
    env.update(PHAROS_MCP_STATE_DIR=str(state), PHAROS_MCP_BEARER_KEYS=json.dumps({PRINCIPAL: key}),
               PHAROS_MCP_ALLOWED_HOSTS=f"127.0.0.1:{port}")
    process = subprocess.Popen(
        [sys.executable, "-m", "pharos.server", "--http", "--authenticated", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
                raise CallFailure("stop_timeout") from None


def _probe(client, ready_case):
    if not ready_case:
        candidate = _call(client, "check_elevator_load", {
            "section_kg": {"value": 1600, "source": "Synthetic manufacturer's shipping sheet, page 1"},
            "limit_kg": {"value": 2000, "source": "Synthetic rated lift sticker, page 1"},
            "additional_load_kg": {"value": 100, "source": "Synthetic rigging plan, section 2"},
        })
        if candidate.get("status") != "within_weight_limit" or candidate.get("gross_kg") != "1700":
            raise CallFailure("fixture_result_mismatch")
    else:
        candidate = _call(client, "check_submittal", {"case_id": CASE})
        _submittal_expected(candidate, CASE, RATING)
    if candidate.get("meta", {}).get("model_calls") != 0:
        raise CallFailure("unexpected_model_metadata")


def _handshake(client, ready_case):
    _initialize(client)
    listing = _rpc(client, "tools/list", {})
    by_name = {item.get("name"): item for item in listing.get("tools", [])}
    for name in ("check_elevator_load", "check_submittal"):
        if by_name.get(name, {}).get("_meta", {}).get("pharos/contractVersion") != "1.0":
            raise CallFailure("unexpected_tool_contract")
    _probe(client, ready_case)


def _observe(action):
    start = time.perf_counter()
    try:
        action()
    except CallFailure as exc:
        return {"ms": _elapsed_ms(start), "error": exc.kind}
    return {"ms": _elapsed_ms(start), "error": None}


def _rollup(rows):
    failures = Counter(row["error"] for row in rows if row["error"])
    successful = sum(row["error"] is None for row in rows)
    return {
        "attempted": len(rows), "successful": successful, "failure_taxonomy": dict(sorted(failures.items())),
        "sample_success_fraction": successful / len(rows) if rows else None,
        "max_attempt_ms": max((row["ms"] for row in rows), default=None),
    }


def _wait_ready(worker, client, deadline, elapsed_from, *, reopened_case):
    rows = []
    while time.perf_counter() < deadline:
        if worker.poll() is not None:
            rows.append({"ms": 0.0, "error": "worker_exited"})
            break
        observation = _observe(lambda: _handshake(client, reopened_case))
        if observation["error"] is None and time.perf_counter() >= deadline:
            observation["error"] = "startup_budget_exceeded"
        rows.append(observation)
        if observation["error"] is None:
            return {**_rollup(rows), "first_ready_ms_since_phase_start": _elapsed_ms(elapsed_from)}
        if observation["error"] not in {"transport", "timeout"}:
            break
        time.sleep(min(POLL_SECONDS, max(0.0, deadline - time.perf_counter())))
    return {**_rollup(rows), "first_ready_ms_since_phase_start": None}


def _sample(client, attempts):
    events = []
    for index in range(attempts):
        if index:
            time.sleep(0.02)
        events.append(_observe(lambda: _probe(client, True)))
    return _rollup(events)


def run(samples: int = 6, startup_seconds: float = DEFAULT_STARTUP_SECONDS) -> dict:
    if type(samples) is not int or not 1 <= samples <= 12 or not 1 <= startup_seconds <= MAX_STARTUP_SECONDS:
        raise ValueError(f"Use 1–12 samples per phase and a 1–{MAX_STARTUP_SECONDS} second startup budget per worker.")
    aggregate_start = time.perf_counter()
    with TemporaryDirectory(prefix="pharos-readiness-") as temp:
        state = Path(temp) / "private-state"
        key = secrets.token_urlsafe(36)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        cold_start = time.perf_counter()
        seed_check = None
        with _worker(port, state, key) as worker, _client(url, key, PER_REQUEST_SECONDS) as client:
            cold = _wait_ready(worker, client, cold_start + startup_seconds, cold_start, reopened_case=False)
            if cold["first_ready_ms_since_phase_start"] is not None:
                def seed():
                    output = _call(client, "check_submittal", {"case_id": CASE, "documents": fixture(0, "text")})
                    _submittal_expected(output, CASE, RATING)
                seed_check = _observe(seed)
                steady = _sample(client, samples) if seed_check["error"] is None else _rollup([])
            else:
                steady = _rollup([])
        stop_complete = time.perf_counter()
        outage, restored = _rollup([]), _rollup([])
        recovery = {**_rollup([]), "first_ready_ms_since_phase_start": None}
        recovery_start = None
        if seed_check is not None and seed_check["error"] is None:
            with socket.socket() as ownership, _client(url, key, PER_REQUEST_SECONDS) as client:
                # Reserve our own stopped endpoint without listening so no other local
                # service can receive these synthetic negative probes during this phase.
                if sys.platform != "win32":
                    ownership.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                ownership.bind(("127.0.0.1", port))
                client.timeout = httpx.Timeout(PER_REQUEST_SECONDS, connect=STOP_CONNECT_SECONDS)
                outage = _sample(client, samples)
            recovery_start = time.perf_counter()
            with _worker(port, state, key) as worker, _client(url, key, PER_REQUEST_SECONDS) as client:
                recovery = _wait_ready(worker, client, recovery_start + startup_seconds, recovery_start,
                                       reopened_case=True)
                if recovery["first_ready_ms_since_phase_start"] is not None:
                    restored = _sample(client, samples)
    recovery_first = recovery["first_ready_ms_since_phase_start"]
    ok = (cold["first_ready_ms_since_phase_start"] is not None and steady["successful"] == samples
          and outage["successful"] == 0 and outage["failure_taxonomy"] == {"transport": samples}
          and recovery_first is not None and restored["successful"] == samples)
    return {
        "kind": "local_authenticated_loopback_controlled_restart",
        "status": "scenario_passed" if ok else "scenario_failed",
        "environment": {"python": platform.python_version(), "os": platform.system(),
                        "machine": platform.machine(), "model_enabled": False},
        "parameters": {"samples_per_stable_phase": samples, "startup_budget_seconds": startup_seconds,
                       "per_http_request_timeout_seconds": PER_REQUEST_SECONDS,
                       "planned_stop_connect_timeout_seconds": STOP_CONNECT_SECONDS, "poll_interval_seconds": POLL_SECONDS},
        "phases": {"cold_start": cold, "seed": seed_check, "steady": steady, "planned_stop": outage,
                   "recovery_start": recovery, "recovered_steady": restored},
        "elapsed_ms": _elapsed_ms(aggregate_start),
        "first_restored_case_ms_since_observed_stop": (
            round((recovery_start - stop_complete) * 1000 + recovery_first, 3) if recovery_first is not None and recovery_start is not None else None
        ),
        "limitations": [
            "Only this finite synthetic run; sampled results are not an uptime estimate, SLO or SLA.",
            "Planned stop failures are deliberate and are not mixed into steady-phase counters.",
            "Recovery uses the same machine, bind address and local durable file; no hosted, cross-host, or OS-failure claim.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=6)
    parser.add_argument("--startup-seconds", type=float, default=DEFAULT_STARTUP_SECONDS)
    args = parser.parse_args()
    try:
        result = run(args.samples, args.startup_seconds)
    except (ValueError, OSError, CallFailure):
        parser.exit(2, "Local readiness drill did not complete under the supplied bounds.\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(result["status"] != "scenario_passed")


if __name__ == "__main__":
    raise SystemExit(main())
