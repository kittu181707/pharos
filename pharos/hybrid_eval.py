"""Local, field-level deterministic/model-only/hybrid ablation.

Runs only on an explicit local model; model-only output is a deliberately untrusted benchmark
control and is never routed into a procurement decision.
"""
from __future__ import annotations

import argparse
import json
import platform
from hashlib import sha256
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from . import llm_extract as L
from .extract import extract_document
from .ingest import parse_bytes
from .telemetry import measurement

_MODES = ("deterministic", "model_only_untrusted", "hybrid")
_MAX_CASES = 512
_MAX_MANIFEST_BYTES = 32_000_000


def _clock():
    return perf_counter_ns(), process_time_ns()


def _elapsed(start) -> tuple[int, int]:
    end = _clock()
    return end[0] - start[0], end[1] - start[1]


def _duration(elapsed) -> dict:
    return {"wall_ms": round(elapsed[0] / 1e6, 6), "process_cpu_ms": round(elapsed[1] / 1e6, 6)}


def _sum_known(values):
    values = list(values)
    return sum(values) if all(v is not None for v in values) else None


def _token(value):
    return value if type(value) is int and value >= 0 else None


class _MeasuredClient:
    """Measure client calls; default to no review cache for independent trials."""

    def __init__(self, client: L.LLMClient, cache_namespace: str | None = None):
        self.client = client
        self.selective_review_routing = getattr(client, "selective_review_routing", False)
        self.review_cache_namespace = cache_namespace
        self.calls = 0
        self.tokens: int | None = 0
        self.prompt_tokens: int | None = 0
        self.completion_tokens: int | None = 0
        self.fees_usd: float | None = 0.0
        self.elapsed = (0, 0)
        self.failed = False

    def complete(self, system, user):
        self.calls += 1
        start = _clock()
        completed = False
        try:
            answer = self.client.complete(system, user)
            completed = True
            return answer
        except Exception:
            self.failed = True
            raise
        finally:
            wall, cpu = _elapsed(start)
            self.elapsed = self.elapsed[0] + wall, self.elapsed[1] + cpu
            # Some clients keep the previous call's metadata after a failure.
            # Never attribute stale token or fee data to this failed call.
            usage = getattr(self.client, "last_usage", None) if completed else None
            usage = usage if isinstance(usage, dict) else {}
            prompt = _token(usage.get("prompt_tokens"))
            completion = _token(usage.get("completion_tokens"))
            tokens = _token(usage.get("total_tokens"))
            if tokens is None:
                tokens = _sum_known((prompt, completion))
            fee = usage.get("cost_usd")
            fee = fee if type(fee) in (int, float) and isfinite(fee) and fee >= 0 else None
            self.tokens = _sum_known((self.tokens, tokens))
            self.prompt_tokens = _sum_known((self.prompt_tokens, prompt))
            self.completion_tokens = _sum_known((self.completion_tokens, completion))
            self.fees_usd = _sum_known((self.fees_usd, fee))


def _raw_proposal(doc, field, client):
    pages = [p for p in doc.pages if p.status == "ok"]
    windows = L._windows(pages, [field])
    if not windows:
        return None
    parsed = L._parse(client.complete(L.SYSTEM, L._ask(windows, [field])), {field})
    item = parsed.get(field)
    if not isinstance(item, dict) or set(item) != {"value", "unit", "page", "quote"}:
        return None
    value, unit = item["value"], item["unit"]
    if field in L.SUPPORTED:
        if type(value) not in (float, int) or not isfinite(value) or value < 0 or not isinstance(unit, str):
            return None
        result = L.SUPPORTED[field][1](value, unit)
        return result if result is not None and isfinite(result) else None
    if field == "winding_config":
        return value if isinstance(value, str) else None
    return value if isinstance(value, (str, dict)) else None


def _matches(expected: Any, result: Any) -> bool:
    if result is None or expected is None:
        return result is expected
    if isinstance(expected, str) and isinstance(result, str):
        return expected.casefold() == result.casefold()
    if type(expected) in (int, float) and type(result) in (int, float):
        return abs(expected - result) <= max(1e-9, abs(expected) * 1e-7)
    return expected == result


def _measure(mode, doc, field, expected, client, cache_namespace=None):
    start = _clock()
    runner = _MeasuredClient(client, cache_namespace) if client is not None and mode != "deterministic" else None
    status = "not_evaluated"
    candidate = authoritative = None
    deterministic_time = review_time = (0, 0)
    metadata = SimpleNamespace(meta=None)
    with measurement() as finish:
        try:
            if mode == "model_only_untrusted":
                if runner is not None:
                    candidate = _raw_proposal(doc, field, runner)
            else:
                deterministic_start = _clock()
                fields = extract_document(doc)
                deterministic_time = _elapsed(deterministic_start)
                if runner is not None:
                    # Single-field coverage is held fixed across the two model arms.
                    review_start = _clock()
                    notes = L.augment(doc, {field: fields[field]}, runner)
                    review_time = _elapsed(review_start)
                    runner.failed |= any(note.startswith("model extraction skipped") for note in notes)
                actual = fields[field]
                status = actual.status
                if actual.status == "documented":
                    candidate = authoritative = actual.value
                else:
                    candidate = (actual.detail or {}).get("review_candidate", {}).get("value")
                    if field == "winding_config" and isinstance(candidate, dict):
                        candidate = candidate.get("connection")
        except (ValueError, TypeError, OverflowError, KeyError, RecursionError, OSError):
            if mode != "model_only_untrusted":
                raise
            if runner is not None:
                runner.failed = True
        finish(metadata)
    elapsed = _elapsed(start)
    model_time = runner.elapsed if runner is not None else (0, 0)
    non_provider_review = tuple(max(0, a - b) for a, b in zip(review_time, model_time, strict=True))
    guardrails = metadata.meta.guardrail_log if metadata.meta is not None else {}
    return {
        "expected": expected, "candidate": candidate, "authoritative_value": authoritative,
        "authoritative_status": status, "elapsed_ms": round(elapsed[0] / 1e6, 6),
        "process_cpu_ms": round(elapsed[1] / 1e6, 6),
        "stages": {
            "deterministic_extraction": _duration(deterministic_time) if mode != "model_only_untrusted" else None,
            "model_client_round_trip": _duration(model_time) if runner and runner.calls else None,
            "hybrid_routing_and_review_excluding_provider": _duration(non_provider_review) if mode == "hybrid" else None,
        },
        "model_calls": runner.calls if runner else 0, "tokens": runner.tokens if runner else 0,
        "prompt_tokens": runner.prompt_tokens if runner else 0,
        "completion_tokens": runner.completion_tokens if runner else 0,
        "model_api_fees_usd": runner.fees_usd if runner else 0.0,
        "provider_or_contract_error": runner.failed if runner else False,
        "verified_review_cache_hit": bool(guardrails.get("model_verified_cache_hit")),
    }


def _timings(samples):
    sorted_ms = sorted(samples)
    n = len(sorted_ms)
    return {
        "n": n,
        "median_ms": median(sorted_ms) if n else None,
        "p95_ms": sorted_ms[ceil(0.95 * n) - 1] if n >= 20 else None,
        "p99_ms": sorted_ms[ceil(0.99 * n) - 1] if n >= 100 else None,
        "total_ms": round(sum(sorted_ms), 6),
    }


def _summarize(rows):
    stated = [r for r in rows if r["expected"] is not None]
    proposed = [r for r in rows if r["candidate"] is not None]
    timings = _timings(r["elapsed_ms"] for r in rows)
    correct = sum(_matches(r["expected"], r["candidate"]) for r in proposed)
    metrics = {
        "cases": len(rows), "labeled_values": len(stated), "proposed_values": len(proposed),
        "precision": correct / len(proposed) if proposed else None,
        "recall": correct / len(stated) if stated else None,
        "correct_abstentions": sum(r["candidate"] is None and r["expected"] is None for r in rows),
        "wrong_abstentions": sum(r["candidate"] is None and r["expected"] is not None for r in rows),
        "wrong_or_unsupported_authoritative_values": sum(
            r["authoritative_value"] is not None and not _matches(r["expected"], r["authoritative_value"]) for r in rows
        ),
        "model_calls": sum(r["model_calls"] for r in rows),
        "cases_using_inference": sum(r["model_calls"] > 0 for r in rows),
        "provider_or_contract_errors": sum(r["provider_or_contract_error"] for r in rows),
        "median_ms": timings["median_ms"],
        "p95_ms": timings["p95_ms"],
        "p99_ms": timings["p99_ms"],
        "timed_cases": timings["n"],
        "client_process_cpu": _timings(r["process_cpu_ms"] for r in rows),
        "verified_review_cache_hits": sum(r["verified_review_cache_hit"] for r in rows),
        "stages": {
            stage: {metric: _timings(r["stages"][stage][metric] for r in rows if r["stages"][stage] is not None)
                    for metric in ("wall_ms", "process_cpu_ms")}
            for stage in ("deterministic_extraction", "model_client_round_trip", "hybrid_routing_and_review_excluding_provider")
        },
    }
    for key in ("model_api_fees_usd", "tokens", "prompt_tokens", "completion_tokens"):
        metrics[key] = _sum_known(r[key] for r in rows)
    client_wall_ms = metrics["stages"]["model_client_round_trip"]["wall_ms"]["total_ms"]
    metrics["reported_tokens_per_client_round_trip_second"] = (
        round(metrics["tokens"] * 1000 / client_wall_ms, 3)
        if client_wall_ms and metrics["tokens"] is not None else None
    )
    return metrics


def evaluate(manifest: dict, client: L.LLMClient | None, *, cache_replays: int = 0) -> dict:
    if type(cache_replays) is not int or not 0 <= cache_replays <= 4:
        raise ValueError("Use 0–4 cache replays per case.")
    configured_namespace = getattr(client, "review_cache_namespace", None)
    if cache_replays and not configured_namespace:
        raise ValueError("Cache profiling requires a configured local model fingerprint.")
    cache_run_id = uuid4().hex if cache_replays else None
    provenance = manifest.get("provenance")
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("Record dataset and label provenance before evaluation.")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= _MAX_CASES:
        raise ValueError(f"Supply 1–{_MAX_CASES} cases.")
    seen = set()
    modes = _MODES if client is not None else _MODES[:1]
    results = {name: [] for name in modes}
    parse_times = []
    cache_rows = []
    for case in cases:
        if not isinstance(case, dict) or not {"id", "text", "field", "expected"} <= set(case):
            raise ValueError("Each case needs id, text, field, and expected (null for abstention).")
        case_id, text, field, expected = (case[k] for k in ("id", "text", "field", "expected"))
        if (not isinstance(case_id, str) or not case_id.strip() or case_id in seen or not isinstance(text, str)
                or not isinstance(field, str) or field not in (L.SUPPORTED.keys() | L.STRUCTURED.keys())):
            raise ValueError("Invalid case ID, missing text, or unsupported field.")
        seen.add(case_id)
        parse_start = _clock()
        doc = parse_bytes("candidate.txt", text.encode(), "alternate")
        parse_times.append({"id": case_id, **_duration(_elapsed(parse_start))})
        for mode in modes:
            # Case identity prevents cross-case cache carryover, even for duplicate documents.
            namespace = f"{configured_namespace}:eval:{cache_run_id}:{case_id}" if mode == "hybrid" and cache_replays else None
            row = {"id": case_id, "field": field, **_measure(mode, doc, field, expected, client, namespace)}
            results[mode].append(row)
            if namespace is not None:
                for attempt in range(1, cache_replays + 1):
                    replay = _measure(mode, doc, field, expected, client, namespace)
                    cache_rows.append({"id": case_id, "field": field, "replay": attempt, **replay})
    return {
        "reference_provenance": provenance,
        "architectures": {mode: _summarize(rows) for mode, rows in results.items()},
        "cases_by_architecture": results,
        "input_parsing": {
            "samples": parse_times,
            **{metric: _timings(r[metric] for r in parse_times) for metric in ("wall_ms", "process_cpu_ms")},
        },
        "review_cache_profile": {
            "replays_per_case": cache_replays,
            "hits": _summarize([r for r in cache_rows if r["verified_review_cache_hit"]]),
            "misses_or_not_routed": _summarize([r for r in cache_rows if not r["verified_review_cache_hit"]]),
            "replays_with_provider_call": sum(r["model_calls"] > 0 for r in cache_rows),
            "replays_without_provider_or_cache": sum(
                not r["model_calls"] and not r["verified_review_cache_hit"] for r in cache_rows
            ),
            "replays": cache_rows,
        } if cache_replays else None,
        "limitations": [
            "Field-level references only; no estimate of critical compliance approval rates.",
            "Hybrid review leads count as proposals, not engineering facts or automatic approvals.",
            "The model-only arm is an untrusted diagnostic, not an operational feature.",
            "Run costs are model API fees only; energy, hardware, memory, and deployment cost are not measured.",
            "Wall time excludes model provisioning and is not server compute time.",
            "CPU time belongs to this evaluator process only, excluding model server CPU, GPU, energy and operating cost.",
            "Provider round trip includes transport, queueing and both prompt and generation; token rate is not decode speed.",
            "p95 requires at least 20 samples and p99 at least 100; few eligible samples still give unstable tails.",
            "A cache-cold case starts with no Pharos review-cache entry, not necessarily a cold model or operating system.",
            "Default ablation does not enable the review cache; optional replays are reported separately from accuracy.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--local", action="store_true", help="Compare all architectures with the explicitly configured local model.")
    parser.add_argument("--cache-replays", type=int, default=0,
                        help="Replay the hybrid review up to four times; requires the local model fingerprint.")
    args = parser.parse_args(argv)
    client = L.client_from_env() if args.local else None
    if args.local and (not isinstance(client, L.HTTPClient) or client.provider != "local"):
        parser.error("Set PHAROS_LLM_PROVIDER=local and a configured PHAROS_LLM_MODEL.")
    try:
        with args.manifest.open("rb") as infile:
            data = infile.read(_MAX_MANIFEST_BYTES + 1)
        if len(data) > _MAX_MANIFEST_BYTES:
            raise ValueError("Evaluation manifest exceeds the byte limit.")
        manifest = json.loads(data)
        if not isinstance(manifest, dict):
            raise ValueError("Evaluation manifest must be a JSON object.")
        result = evaluate(manifest, client, cache_replays=args.cache_replays)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result["evaluation_environment"] = {
        "python": platform.python_version(),
        "os": platform.system(),
        "machine": platform.machine(),
        "manifest_sha256": sha256(data).hexdigest(),
        "inference_mode": "provisioned_local_endpoint" if client is not None else "deterministic_only",
    }
    result["configured_model"] = client.model if client is not None else None
    result["configured_response_format"] = client.response_format if client is not None else None
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
