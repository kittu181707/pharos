"""Bounded synthetic local benchmark for authenticated MCP, not a production load test."""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import platform
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
from reportlab.pdfgen import canvas


ROOT = Path(__file__).resolve().parents[1]
TENANTS = ("project-a", "project-b")
PROTOCOL = "2025-03-26"
MAX_CALLS_PER_RUN = 4096
RATINGS = (1500, 2000)
SCHEDULE = {
    "milestone": {"name": "Energization", "install_test_weeks": 4},
    "order_release_week": 0,
    "submittal_approval_weeks": 2,
    "substituted_item": "TX",
    "items": [
        {"id": "TX", "name": "Transformer", "baseline_arrival_week": 58},
        {"id": "SG", "name": "Switchgear", "arrival_week": 54},
    ],
}


class CallFailure(Exception):
    """Classified failure without retaining response or authorization material."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class Observation:
    stage: str
    elapsed_ms: float
    error: str | None = None


def _duration(start: float) -> float:
    return 1000 * (time.perf_counter() - start)


def summarize(observations: list[Observation]) -> dict:
    all_latencies = [x.elapsed_ms for x in observations]
    ok = sorted(x.elapsed_ms for x in observations if not x.error)
    failures = Counter(x.error for x in observations if x.error)

    def percentile(q: float, minimum: int) -> float | None:
        return round(ok[math.ceil(q * len(ok)) - 1], 3) if len(ok) >= minimum else None

    return {
        "attempted": len(all_latencies), "successful": len(ok), "failures": dict(sorted(failures.items())),
        "success_latency_ms": {
            "p50": percentile(0.50, 1), "p95": percentile(0.95, 20), "p99": percentile(0.99, 100),
            "max": round(ok[-1], 3) if ok else None,
        },
        "attempt_max_ms": round(max(all_latencies), 3) if all_latencies else None,
    }


def _pdf(lines: list[str]) -> str:
    output = io.BytesIO()
    pdf = canvas.Canvas(output, invariant=1)
    for index, line in enumerate(lines):
        pdf.drawString(48, 755 - 22 * index, line)
    pdf.showPage()
    pdf.save()
    return base64.b64encode(output.getvalue()).decode("ascii")


def fixture(tenant_index: int, document_type: str) -> list[dict]:
    documents = []
    for role, rating, model in (("spec", RATINGS[tenant_index], "BUYER SPEC"),
                                ("original", RATINGS[tenant_index], "BASELINE"),
                                ("alternate", 1250, "OFFER-1250")):
        lines = ["Transformer", f"Model: {model}", f"Rated capacity: {rating} kVA", "Primary voltage: 480 V",
                  "Secondary voltage: 208 V", "Frequency: 60 Hz"]
        if role == "alternate":
            lines.append("Lead time: 32 weeks ARO")
        if document_type == "pdf":
            doc = {"name": f"{role}.pdf", "content_base64": _pdf(lines)}
        elif document_type == "text":
            doc = {"name": f"{role}.txt", "text": "\n".join(lines) + "\n"}
        else:
            raise ValueError("Unsupported fixture type")
        documents.append({"role": role, **doc})
    return documents


def _rpc(client: httpx.Client, method: str, params: dict, request_id: int | None = 1) -> dict:
    envelope = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        envelope["id"] = request_id
    try:
        response = client.post("/mcp", json=envelope)
    except httpx.TimeoutException as exc:
        raise CallFailure("timeout") from exc
    except httpx.RequestError as exc:
        raise CallFailure("transport") from exc
    if request_id is None:
        if response.status_code != 202:
            raise CallFailure(f"http_{response.status_code}")
        return {}
    if response.status_code != 200:
        raise CallFailure(f"http_{response.status_code}")
    if response.headers.get("cache-control") != "no-store":
        raise CallFailure("missing_no_store")
    try:
        body = response.json()
        if body.get("jsonrpc") != "2.0" or body.get("id") != request_id:
            raise CallFailure("invalid_envelope")
        if "error" in body:
            raise CallFailure("rpc_error")
        result = body["result"]
        if not isinstance(result, dict):
            raise CallFailure("invalid_result")
        return result
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        raise CallFailure("invalid_envelope") from exc


def _call(client: httpx.Client, name: str, arguments: dict, request_id: int = 1) -> dict:
    result = _rpc(client, "tools/call", {"name": name, "arguments": arguments}, request_id)
    if result.get("isError"):
        code = result.get("_meta", {}).get("pharos/error", {}).get("code")
        # Only emit stable known codes, never raw errors, data or credentials.
        safe_codes = {"MCP_BUSY", "INVALID_ARGUMENTS", "STORAGE_UNAVAILABLE", "CASE_VERSION_CONFLICT", "INVALID_INPUT",
                      "DOCUMENT_LIMIT", "TOOL_FAILED", "IDEMPOTENCY_CONFLICT", "IDEMPOTENCY_LIMIT"}
        raise CallFailure(code if isinstance(code, str) and code in safe_codes else "tool_error")
    try:
        payload = result.get("structuredContent") or json.loads(result["content"][0]["text"])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise CallFailure("invalid_tool_payload") from exc
    if not isinstance(payload, dict):
        raise CallFailure("invalid_tool_payload")
    return payload


def _client(url: str, key: str, timeout: float) -> httpx.Client:
    return httpx.Client(base_url=url, timeout=timeout, trust_env=False,
                        headers={"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream",
                                 "MCP-Protocol-Version": PROTOCOL})


def _initialize(client: httpx.Client) -> None:
    hello = _rpc(client, "initialize", {
        "protocolVersion": PROTOCOL, "capabilities": {},
        "clientInfo": {"name": "pharos-local-workload", "version": "1"},
    })
    if hello.get("serverInfo", {}).get("name") != "Pharos" or hello.get("protocolVersion") != PROTOCOL:
        raise CallFailure("unexpected_server")
    _rpc(client, "notifications/initialized", {}, request_id=None)


def _submittal_expected(payload: dict, case_id: str, rating: int) -> None:
    if payload.get("case_id") != case_id:
        raise CallFailure("isolation_mismatch")
    checks = [r for r in payload.get("requirements", []) if r.get("field") == "rated_kva"]
    if len(checks) != 1 or checks[0].get("requirement") != rating:
        raise CallFailure("isolation_mismatch")
    check = checks[0]
    if check.get("submittal_value") != 1250 or check.get("verdict") != "deviates":
        raise CallFailure("submittal_regression")
    ev = check.get("requirement_evidence", [])
    if not any(item.get("page") == 1 and f"{rating} kVA" in item.get("quote", "") for item in ev):
        raise CallFailure("evidence_regression")


def _recovery_expected(payload: dict, case_id: str, rating: int) -> None:
    if payload.get("case_id") != case_id:
        raise CallFailure("isolation_mismatch")
    checks = [r for r in payload.get("requirement_checks", []) if r.get("field") == "rated_kva"]
    if len(checks) != 1 or checks[0].get("requirement") != rating:
        raise CallFailure("isolation_mismatch")
    milestone = payload.get("milestone") or {}
    if (payload.get("version") != 1 or not payload.get("headline") or not payload.get("inputs_hash")
            or milestone.get("baseline_week") != 58 or milestone.get("alternate_week_best") != 54
            or payload.get("answer") != "only_if" or payload.get("buyer_action") != "ask"):
        raise CallFailure("recovery_regression")


@contextmanager
def _server(state: Path, worker_slots: int, timeout: float):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    keys = [secrets.token_urlsafe(32) for _ in TENANTS]
    # Intentional allowlist: never inherit a model provider, proxy or credential.
    inherited = {"PATH", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR"}
    env = {k: v for k, v in os.environ.items() if k in inherited}
    env.update(PHAROS_MCP_STATE_DIR=str(state), PHAROS_MCP_BEARER_KEYS=json.dumps(dict(zip(TENANTS, keys, strict=True))),
               PHAROS_MCP_ALLOWED_HOSTS=f"127.0.0.1:{port}", PHAROS_MCP_CONCURRENT_CASES=str(worker_slots),
               PHAROS_MCP_ADMISSION_SECONDS="5")
    url = f"http://127.0.0.1:{port}"
    start = time.perf_counter()
    proc = subprocess.Popen([sys.executable, "-m", "pharos.server", "--http", "--authenticated", "--host",
                             "127.0.0.1", "--port", str(port)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while time.perf_counter() < start + timeout:
            if proc.poll() is not None:
                raise CallFailure("server_exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.015)
        else:
            raise CallFailure("startup_timeout")
        with _client(url, keys[0], timeout) as client:
            _initialize(client)
            result = _rpc(client, "tools/list", {})
            names = {t.get("name") for t in result.get("tools", [])}
            if not {"check_submittal", "recovery_brief"} <= names:
                raise CallFailure("missing_tools")
        yield SimpleNamespace(url=url, keys=keys, startup_ms=round(_duration(start), 3), tools=len(names))
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def _record(records: list[Observation], stage: str, action) -> bool:
    start = time.perf_counter()
    try:
        action()
    except CallFailure as exc:
        records.append(Observation(stage, _duration(start), exc.kind))
        return False
    records.append(Observation(stage, _duration(start)))
    return True


def _tier(server, clients: int, flows: int, timeout: float) -> dict:
    # Shared synthetic case IDs per adjacent client pair. Distinct ratings must
    # survive the initial writes and every reopen despite the deliberate collision.
    docs = {(idx, fmt): fixture(idx, fmt) for idx in range(2) for fmt in ("text", "pdf")}
    barrier = threading.Barrier(clients)

    def worker(index: int):
        results: list[Observation] = []
        tenant = index % 2
        rating = RATINGS[tenant]
        completed = 0
        with _client(server.url, server.keys[tenant], timeout) as client:
            initialized = _record(results, "client_initialize", lambda: _initialize(client))
            barrier.wait(timeout=timeout + 5)
            started = time.perf_counter()
            if not initialized:
                return results, completed, started, started
            for step in range(flows):
                fmt = "pdf" if step % 2 else "text"
                case_id = f"benchmark-{index // 2}-{step}"
                stages = (
                    ("upload_submittal", "check_submittal",
                     {"documents": docs[tenant, fmt], "project_facts": {"schedule": SCHEDULE}}, _submittal_expected),
                    ("reopen_submittal", "check_submittal", {}, _submittal_expected),
                    ("recovery_brief", "recovery_brief",
                     {"expected_version": 0, "recovery_target_weeks": 4}, _recovery_expected),
                )
                flow_started = time.perf_counter()
                for stage, tool, options, validate in stages:
                    def invoke():
                        result = _call(client, tool, {"case_id": case_id, **options})
                        validate(result, case_id, rating)

                    if not _record(results, f"{fmt}/{stage}", invoke):
                        results.append(Observation(f"{fmt}/end_to_end", _duration(flow_started), results[-1].error))
                        break
                else:
                    completed += 1
                    results.append(Observation(f"{fmt}/end_to_end", _duration(flow_started)))
        return results, completed, started, time.perf_counter()

    with ThreadPoolExecutor(max_workers=clients) as pool:
        workers = list(pool.map(worker, range(clients)))
    records = [r for worker_records, _, _, _ in workers for r in worker_records]
    active_seconds = max(x[3] for x in workers) - min(x[2] for x in workers)
    e2e = [r for r in records if r.stage.endswith("/end_to_end")]
    calls = [r for r in records if r.stage != "client_initialize" and not r.stage.endswith("/end_to_end")]
    completed = sum(x[1] for x in workers)
    isolation = calls
    return {
        "clients": clients, "flows_planned": clients * flows, "flows_completed": completed,
        "flows_aborted": clients * flows - completed,
        "workload_seconds": round(active_seconds, 3),
        "completed_flows_per_second": round(completed / active_seconds, 3) if active_seconds > 0 else None,
        "client_initialize": summarize([r for r in records if r.stage == "client_initialize"]),
        "end_to_end": summarize(e2e),
        "end_to_end_by_format": {fmt: summarize([r for r in e2e if r.stage.startswith(f"{fmt}/")])
                                 for fmt in ("text", "pdf")},
        "calls": summarize(calls),
        "stages": {
            f"{fmt}/{stage}": summarize([r for r in calls if r.stage == f"{fmt}/{stage}"])
            for fmt in ("pdf", "text") for stage in ("upload_submittal", "reopen_submittal", "recovery_brief")
        },
        "isolation_validation": {"expected_cross_tenant_case_collisions": (clients // 2) * flows,
                                 "checks_attempted": len(isolation), "checks_passed": sum(not r.error for r in isolation),
                                 "mismatches": sum(r.error == "isolation_mismatch" for r in isolation)},
    }


def run(clients: list[int], flows: int, worker_slots: int, timeout: float) -> dict:
    if (not clients or len(clients) > 8 or len(set(clients)) != len(clients)
            or any(n < 1 or n > 16 for n in clients) or not 1 <= flows <= 200
            or not 1 <= worker_slots <= 16 or not 1 <= timeout <= 30
            or 3 * sum(clients) * flows > MAX_CALLS_PER_RUN):
        raise ValueError("Workload exceeds bounded parameters.")
    tiers = []
    with TemporaryDirectory(prefix="pharos-mcp-benchmark-") as raw:
        for i, count in enumerate(clients):
            with _server(Path(raw) / f"tier-{i}", worker_slots, timeout) as server:
                tier = _tier(server, count, flows, timeout)
                tiers.append({"startup_through_initialize_and_list_ms": server.startup_ms,
                              "tools_advertised": server.tools, **tier})
    return {
        "kind": "local_authenticated_loopback_synthetic_only",
        "environment": {"python": platform.python_version(), "os": platform.system(),
                        "machine": platform.machine(),
                        "affinity_logical_cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
                        "dependencies": {pkg: version(pkg) for pkg in ("mcp", "httpx", "reportlab", "uvicorn")}},
        "config": {"clients": clients, "flows_per_client": flows, "server_worker_slots": worker_slots,
                   "client_timeout_seconds": timeout, "max_queue_seconds": 5,
                   "model_enabled": False, "document_types": ["text", "generated_one_page_pdf"],
                   "percentiles": "Nearest rank of successful calls only; p95 requires 20, p99 requires 100."},
        "tiers": tiers,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--clients", nargs="+", type=int, default=[1, 4, 8])
    p.add_argument("--flows", type=int, default=24, help="Per client per tier; stages run sequentially per flow.")
    p.add_argument("--worker-slots", type=int, default=4)
    p.add_argument("--timeout", type=float, default=15)
    p.add_argument("--output", type=Path)
    opts = p.parse_args()
    try:
        result = run(opts.clients, opts.flows, opts.worker_slots, opts.timeout)
    except (CallFailure, ValueError) as exc:
        p.exit(2, f"Benchmark did not complete: {exc}\n")
    output = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if opts.output:
        with opts.output.open("x", encoding="utf-8") as out:
            out.write(output)
    else:
        print(output, end="")
    return int(not all(t["flows_aborted"] == 0 for t in result["tiers"]))


if __name__ == "__main__":
    raise SystemExit(main())
