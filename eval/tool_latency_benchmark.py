"""Measure registered Pharos MCP tools in-process with local sample inputs."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import platform
import socket
from collections import Counter
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP

from eval.kaya_rc_mcp import _forecast_history, _png, baseline_inputs, load_json
from pharos import core, hybrid, llm_extract, local_vision, server, video_pipeline
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
ITERATIONS = 20
MEDIA_TOOL = "ingest_jobsite_media"
COST_NOTE = "Local compute and infrastructure costs are outside this measurement."


def sample_payloads() -> dict[str, dict]:
    payloads = baseline_inputs(ROOT)
    package = ROOT / "samples/buyer/target-tradeoff"
    manifest = load_json(package / "manifest.json")
    documents = [
        {"role": source["role"], "name": source["path"],
         "text": (package / source["path"]).read_text(encoding="utf-8")}
        for source in manifest["documents"]
    ]
    case = {"documents": documents}
    for name in ("compare_substitution", "screen_consequences", "check_submittal"):
        payloads[name] = case
    payloads["recovery_brief"] = {**case, "recovery_target_weeks": manifest["recovery_target_weeks"]}
    by_role = {document["role"]: document for document in documents}
    spec = by_role["spec"]
    payloads["find_alternatives"] = {"documents": [spec, by_role["alternate"] | {"role": "library"}]}

    # Match the typed release inputs exercised by tests/test_kaya_rc_mcp.py.
    history = _forecast_history()
    for index, row in enumerate(history, start=2):
        row.update(supplier="Riverway Electrical", source=f"Sample outcome ledger, row {index}")
    schedule = ROOT / "tests/fixtures/procurement_synthetic_unstarted.xml"
    spec_source = {"document": spec["name"], "page": 1, "quote": spec["text"].splitlines()[0]}
    return payloads | {
        "forecast_lead_time": {"request": {
            "family": "static transfer switch", "region": "midlands", "supplier": "Riverway Electrical",
            "as_of": "2025-08-01", "history": history,
        }},
        "import_project_schedule": {"request": {
            "filename": "procurement-unstarted.xml",
            "content_base64": base64.b64encode(schedule.read_bytes()).decode("ascii"),
            "reviewed_calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": []},
            "calendar_source": "Sample scheduling calendar C1, reviewed weekdays",
        }},
        "simulate_schedule_risk": {"request": {
            "tasks": [
                {"task_id": "ship", "duration_weeks": 3, "source": "Sample PO 97, row 2"},
                {"task_id": "finish", "predecessors": ["ship"], "is_milestone": True,
                 "source": "Sample schedule, row 8"},
            ],
            "n_simulations": 8, "deadline_week": 2, "deadline_source": "Sample buyer requirement 1",
        }},
        "link_procurement_records": {"request": {
            "scope": "Riverway sample case",
            "records": [
                {"record_id": "RK-113", "system": "erp", "equipment_tag": "AHU-X94",
                 "serial_number": "A122840", "source": "Sample ERP, row 113"},
                {"record_id": "RK-114", "system": "submittal", "equipment_tag": "AHU-X94",
                 "serial_number": "A122840", "source": "Sample submittal, p3"},
            ],
        }},
        # The extended MCP contract accepts a payload and source list.
        "evaluate_bid_tco_npv": {"payload": {"tco_bids": [
            {"vendor": "Sample supplier", "capex_price": "900000", "currency": "USD"},
        ]}},
        "check_standards_and_multilingual": {"payload": {"documents": [spec]}, "sources": [spec_source]},
        "trace_decision_provenance": {"payload": {
            "decision": {"case_id": manifest["id"], "requirement_checks": [
                {"label": "Equipment specification", "requirement_evidence": [spec_source]},
            ]},
            "source_texts": {spec["name"]: spec["text"]},
        }, "sources": [spec_source]},
        "create_adjudication_packet": {
            "payload": {"case_id": manifest["id"], "target_role": "planner", "decision_payload": case},
            "sources": [spec_source],
        },
        "discover_public_vendors": {"request": {"category": "transformer", "offline": True}},
        "track_site_video": {"path": "sample.mp4"},
        "ingest_site_media": {"request": {"transcripts": [
            {"file": "site.txt", "text": "The doorway is 900 mm wide."},
        ]}},
        MEDIA_TOOL: {"request": {"media": {
            "kind": "photo", "filename": "sample.png", "content_base64": base64.b64encode(_png()).decode("ascii"),
            "analyze_objects_and_pose": False,
        }}},
    }


@dataclass
class OfflineGuard:
    model_attempts: int = 0
    network_attempts: int = 0

    def block_model(self, *_args, **_kwargs):
        self.model_attempts += 1
        raise RuntimeError("Model invocation attempted on the offline benchmark path")

    def block_network(self, *_args, **_kwargs):
        self.network_attempts += 1
        raise OSError("Network access is disabled for this benchmark")


@contextmanager
def offline_run():
    guard = OfflineGuard()
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ))
        for setting in list(os.environ):
            if setting.startswith("PHAROS_"):
                del os.environ[setting]
        for method in ("connect", "connect_ex", "sendto"):
            stack.enter_context(patch.object(socket.socket, method, guard.block_network))
        stack.enter_context(patch.object(socket, "getaddrinfo", guard.block_network))
        for adapter in (llm_extract.HTTPClient, hybrid.OllamaAdapter, hybrid.OpenAICompatAdapter,
                        hybrid.LlamaCppAdapter, hybrid.OfflineMockAdapter):
            stack.enter_context(patch.object(adapter, "complete", guard.block_model))
        for method in ("analyze_local_vision", "analyze_local_vision_batch"):
            stack.enter_context(patch.object(local_vision, method, guard.block_model))
        media_root = Path(stack.enter_context(TemporaryDirectory(prefix="pharos-latency-media-")))
        (media_root / "sample.mp4").touch()
        os.environ["PHAROS_MEDIA_ROOT"] = str(media_root)
        stack.enter_context(patch.object(video_pipeline, "_import_optional", return_value=None))
        store = Store(":memory:")
        stack.callback(store.close)
        stack.enter_context(core.request_store(store))
        yield guard


@dataclass
class ToolCase:
    name: str
    mcp: FastMCP
    arguments: dict
    output_validator: Draft202012Validator


async def registered_cases(payloads: dict[str, dict]) -> dict[str, ToolCase]:
    with patch.dict(os.environ, {"PHAROS_NATIVE_MEDIA": "local", "PHAROS_MCP_EXTENDED": "1"}):
        media_server = server._make_mcp(local_stdio=True)
    registry = {tool.name: (server.mcp, tool) for tool in await server.mcp.list_tools()}
    for tool in await media_server.list_tools():
        registry.setdefault(tool.name, (media_server, tool))
    missing = registry.keys() - payloads.keys()
    extra = payloads.keys() - registry.keys()
    if missing or extra:
        raise ValueError(f"Sample payload inventory mismatch (missing={sorted(missing)}, extra={sorted(extra)})")
    cases = {}
    for name, (mcp, tool) in sorted(registry.items()):
        arguments = payloads[name]
        Draft202012Validator(tool.inputSchema).validate(arguments)
        if tool.outputSchema is None:
            raise ValueError(f"{name} has no structured output schema")
        cases[name] = ToolCase(name, mcp, arguments, Draft202012Validator(tool.outputSchema))
    return cases


@dataclass
class Observation:
    latency_ms: float
    output_bytes: int = 0
    model_calls: int = 0
    network_attempts: int = 0
    model_api_cost_usd: float | None = 0.0
    status: str | None = None
    error: str | None = None


async def measure(case: ToolCase, guard: OfflineGuard) -> Observation:
    environment = {"PHAROS_NATIVE_MEDIA": "local"} if case.name == MEDIA_TOOL else {}
    prior_models, prior_network = guard.model_attempts, guard.network_attempts
    with patch.dict(os.environ, environment):
        started = perf_counter_ns()
        try:
            result = await case.mcp.call_tool(case.name, case.arguments)
        except Exception as exc:
            observation = Observation((perf_counter_ns() - started) / 1e6, error=str(exc))
        else:
            observation = Observation((perf_counter_ns() - started) / 1e6)
            try:
                _, output = result
                case.output_validator.validate(output)
                observation.output_bytes = len(json.dumps(output, ensure_ascii=False, separators=(",", ":"))
                                               .encode("utf-8"))
                usage = output.get("meta") or output.get("telemetry") or {}
                observation.model_calls = usage.get("model_calls", 0)
                observation.model_api_cost_usd = usage.get("cost_usd", 0.0)
                status = output.get("status")
                observation.status = status if isinstance(status, str) else None
                if status == "error" or "error" in output:
                    observation.error = "Tool returned an error result"
            except Exception as exc:
                observation.error = f"Invalid structured output: {exc}"
    if guard.model_attempts > prior_models:
        observation.model_calls += guard.model_attempts - prior_models
        observation.model_api_cost_usd = None
    observation.network_attempts = guard.network_attempts - prior_network
    return observation


def summarize(rows: list[Observation]) -> dict:
    successful = [row for row in rows if row.error is None]
    latencies = sorted(row.latency_ms for row in successful)
    fees = [row.model_api_cost_usd for row in rows]
    sizes = sorted({row.output_bytes for row in successful})
    return {
        "iterations": len(rows),
        "successful_calls": len(successful),
        "p50_ms": round(latencies[ceil(0.50 * len(latencies)) - 1], 3) if latencies else None,
        "p95_ms": round(latencies[ceil(0.95 * len(latencies)) - 1], 3) if latencies else None,
        "min_output_bytes": sizes[0] if sizes else None,
        "max_output_bytes": sizes[-1] if sizes else None,
        "model_calls": sum(row.model_calls for row in rows),
        "model_api_cost_usd": None if None in fees else sum(fees),
        "network_attempts": sum(row.network_attempts for row in rows),
        "statuses": dict(sorted(Counter(row.status for row in successful if row.status is not None).items())),
        "errors": dict(Counter(row.error for row in rows if row.error is not None)),
    }


async def benchmark() -> dict:
    with offline_run() as guard:
        cases = await registered_cases(sample_payloads())
        results = {}
        for name, case in cases.items():
            results[name] = summarize([await measure(case, guard) for _ in range(ITERATIONS)])
    return {
        "iterations_per_tool": ITERATIONS,
        "host": {"cpu": "Intel i7-1355U", "ram_gb": 16, "os": "Windows 11",
                 "runtime_platform": platform.platform(), "python": platform.python_version()},
        "cost_scope": COST_NOTE,
        "opt_in_tools": [MEDIA_TOOL],
        "tools": results,
    }


def markdown(report: dict) -> str:
    host = report["host"]
    lines = [
        "# MCP tool performance",
        "",
        f"The reported host was an {host['cpu']} with {host['ram_gb']} GB RAM. "
        f"The runtime was {host['os']} ({host['runtime_platform']}) with Python {host['python']}.",
        "",
        f"Each tool received {report['iterations_per_tool']} sequential calls with its sample payload "
        "through FastMCP's in-process dispatcher. Timing includes argument handling, tool execution, "
        "and FastMCP output conversion. Registry setup, payload preparation, output schema validation, "
        "and transport are outside the timed interval. The first call is included. Case state uses in-memory SQLite.",
        "",
        "Latency uses nearest-rank percentiles over successful calls. Output size is the range of compact "
        "UTF-8 structured JSON sizes. A successful call returns a schema-valid result without an execution error. "
        "The result status records application outcomes such as human review or an unavailable specialist.",
        "",
        "Model API fees and model calls are totals across the measured calls. " + COST_NOTE
        + " The run checks returned usage telemetry and guards model entry points against unexpected inference.",
        "",
        "The media row uses the opt-in local stdio registry in-process. Its photo request disables object "
        "detection and pose analysis. All other rows use the default registry. "
        "Public vendor discovery uses its offline response. Video tracking measures the missing-backend response "
        "with a file under a temporary media root and optional imports disabled.",
        "",
        "The document-tool rows use text and schedule JSON from the buyer sample package.",
        "",
        "| Tool | p50 (ms) | p95 (ms) | Output (B) | Model calls | Model API (USD) | Successful | Result status |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for name, row in report["tools"].items():
        low, high = row["min_output_bytes"], row["max_output_bytes"]
        size = str(low) if low == high else f"{low}–{high}"
        statuses = ", ".join(f"{status} ({count})" for status, count in row["statuses"].items()) or "—"
        p50, p95 = (f"{row[key]:.3f}" if row[key] is not None else "—" for key in ("p50_ms", "p95_ms"))
        fee = row["model_api_cost_usd"]
        cost = f"{fee:.2f}" if fee is not None else "—"
        lines.append(f"| `{name}` | {p50} | {p95} | {size if low is not None else '—'} | "
                     f"{row['model_calls']} | {cost} | {row['successful_calls']}/{row['iterations']} | {statuses} |")
    lines.extend(["", "Run from the repository root with `python -m eval.tool_latency_benchmark`."
                  " See [the JSON results](../eval/results/tool_latency.json) for machine-readable measurements.", ""])
    return "\n".join(lines)


def main() -> int:
    report = asyncio.run(benchmark())
    (ROOT / "eval/results/tool_latency.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (ROOT / "docs/PERFORMANCE.md").write_text(markdown(report), encoding="utf-8")
    rows = report["tools"].values()
    completed = sum(row["successful_calls"] for row in rows)
    attempts = len(rows) * ITERATIONS
    model_calls = sum(row["model_calls"] for row in rows)
    network_attempts = sum(row["network_attempts"] for row in rows)
    print(f"{len(rows)} tools, {completed}/{attempts} successful calls, "
          f"{model_calls} model calls, {network_attempts} network attempts")
    return int(completed != attempts or model_calls != 0 or network_attempts != 0)


if __name__ == "__main__":
    raise SystemExit(main())
