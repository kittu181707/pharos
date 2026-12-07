"""Local, field-level deterministic/model-only/hybrid ablation.

Runs only on an explicit local model; model-only output is a deliberately untrusted benchmark
control and is never routed into a procurement decision.
"""
from __future__ import annotations

import argparse
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any

from . import llm_extract as L
from .extract import extract_document
from .ingest import parse_bytes

_MODES = ("deterministic", "model_only_untrusted", "hybrid")
_MAX_CASES = 512
_MAX_MANIFEST_BYTES = 32_000_000


class _MeasuredClient:
    """Don't reuse cached candidates across architecture runs."""

    def __init__(self, client: L.LLMClient):
        self.client = client
        self.calls = 0
        self.selective_review_routing = getattr(client, "selective_review_routing", False)
        self.tokens: int | None = 0
        self.fees_usd: float | None = 0.0
        self.failed = False

    def complete(self, system, user):
        self.calls += 1
        try:
            return self.client.complete(system, user)
        except Exception:
            self.failed = True
            raise
        finally:
            usage = getattr(self.client, "last_usage", None) or {}
            tokens = usage.get("total_tokens")
            if tokens is None:
                prompt, completion = usage.get("prompt_tokens"), usage.get("completion_tokens")
                if type(prompt) is int and type(completion) is int and prompt >= 0 and completion >= 0:
                    tokens = prompt + completion
            fee = usage.get("cost_usd")
            self.tokens = (self.tokens + tokens
                           if self.tokens is not None and type(tokens) is int and tokens >= 0 else None)
            self.fees_usd = (self.fees_usd + fee
                             if self.fees_usd is not None and type(fee) in (int, float) and isfinite(fee) and fee >= 0 else None)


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


def _measure(mode, doc, field, expected, client):
    start = perf_counter()
    runner = _MeasuredClient(client) if client is not None and mode != "deterministic" else None
    status = "not_evaluated"
    candidate = authoritative = None
    try:
        if mode == "model_only_untrusted":
            if runner is not None:
                candidate = _raw_proposal(doc, field, runner)
        else:
            fields = extract_document(doc)
            if runner is not None:
                # Evaluate a single target field against the same target as the model-only arm.
                notes = L.augment(doc, {field: fields[field]}, runner)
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
    return {
        "expected": expected, "candidate": candidate, "authoritative_value": authoritative,
        "authoritative_status": status, "elapsed_ms": round((perf_counter() - start) * 1000, 3),
        "model_calls": runner.calls if runner else 0, "tokens": runner.tokens if runner else 0,
        "model_api_fees_usd": runner.fees_usd if runner else 0.0,
        "provider_or_contract_error": runner.failed if runner else False,
    }


def _summarize(rows):
    stated = [r for r in rows if r["expected"] is not None]
    proposed = [r for r in rows if r["candidate"] is not None]
    timings = sorted(r["elapsed_ms"] for r in rows)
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
        "median_ms": median(timings),
        "p95_ms": timings[ceil(0.95 * len(timings)) - 1],
        "p99_ms": timings[ceil(0.99 * len(timings)) - 1],
    }
    for key in ("model_api_fees_usd", "tokens"):
        parts = [r[key] for r in rows]
        metrics[key] = sum(parts) if all(v is not None for v in parts) else None
    return metrics


def evaluate(manifest: dict, client: L.LLMClient | None) -> dict:
    provenance = manifest.get("provenance")
    if not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("Record dataset and label provenance before evaluation.")
    cases = manifest.get("cases")
    if not isinstance(cases, list) or not 1 <= len(cases) <= _MAX_CASES:
        raise ValueError(f"Supply 1–{_MAX_CASES} cases.")
    seen = set()
    modes = _MODES if client is not None else _MODES[:1]
    results = {name: [] for name in modes}
    for case in cases:
        if not isinstance(case, dict) or not {"id", "text", "field", "expected"} <= set(case):
            raise ValueError("Each case needs id, text, field, and expected (null for abstention).")
        case_id, text, field, expected = (case[k] for k in ("id", "text", "field", "expected"))
        if (not isinstance(case_id, str) or not case_id.strip() or case_id in seen or not isinstance(text, str)
                or not isinstance(field, str) or field not in (L.SUPPORTED.keys() | L.STRUCTURED.keys())):
            raise ValueError("Invalid case ID, missing text, or unsupported field.")
        seen.add(case_id)
        doc = parse_bytes("candidate.txt", text.encode(), "alternate")
        for mode in modes:
            results[mode].append({"id": case_id, "field": field, **_measure(mode, doc, field, expected, client)})
    return {
        "reference_provenance": provenance,
        "architectures": {mode: _summarize(rows) for mode, rows in results.items()},
        "cases_by_architecture": results,
        "limitations": [
            "Field-level references only; no estimate of critical compliance approval rates.",
            "Hybrid review leads count as proposals, not engineering facts or automatic approvals.",
            "The model-only arm is an untrusted diagnostic, not an operational feature.",
            "Run costs are model API fees only; energy, hardware, memory, and deployment cost are not measured.",
            "Timings measure local process elapsed time and exclude model provisioning.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--local", action="store_true", help="Compare all architectures with the explicitly configured local model.")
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
        result = evaluate(manifest, client)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    result["configured_model"] = client.model if client is not None else None
    result["configured_response_format"] = client.response_format if client is not None else None
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
