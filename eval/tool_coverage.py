"""Summarize retained procurement label reports without relabeling or pooling runs."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path

from eval.issue_taxonomy import classify

MAX_REPORT_BYTES = 16_000_000
TOOL_ALIASES = {"decide": "recovery_brief"}
AUDITED_KINDS = {"check_submittal", "find_alternatives", "decide", "assess_delivery_risk"}
ABSTAIN_BY_CHECK = {
    ("check_submittal", "verdict"): {"missing", "unreadable", "conflicting", "needs_review"},
    ("decide", "answer"): {"needs_data", "no_target"},
    ("decide", "substitute_answer"): {"needs_data", "no_target"},
    ("decide", "schedule_answer"): {"needs_data", "not_set"},
    ("decide", "buyer_action"): {"ask"},
    ("decide", "baseline_deadline_status"): {"needs_data", "not_set"},
    ("decide", "baseline_target_status"): {"needs_data", "not_set"},
    ("assess_delivery_risk", "scenario_status"): {"needs_dates"},
}
SET_CHECKS = {"supported", "falls_short", "needs_confirmation", "controlling_lines"}
NUMERIC_CHECKS = {
    "max_recoverable_weeks", "selected_recovery_weeks", "best_plan_recovery_weeks",
    "substitute_recovery_weeks", "baseline_slack_weeks", "potential_recovery_weeks", "handoff_week", "margin",
}
PHRASE_CHECKS = {"next_call_contains", "plan_next_call_contains"}


async def _live_inventory() -> list[str]:
    from pharos.server import mcp

    return sorted(tool.name for tool in await mcp.list_tools())


def _number(value):
    if type(value) not in {int, float}:
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False


def _strings(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _outcome(value):
    if value is None:
        return "<null>"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if type(value) is bool:
        return str(value).lower()
    return "<invalid type>"


def _slot(kind, check, expected):
    if kind == "check_submittal":
        return "verdict", "categorical"
    field = check.partition(":")[0]
    if field in NUMERIC_CHECKS or _number(expected):
        return field, "numeric"
    if field in PHRASE_CHECKS:
        return field, "phrase"
    if field in SET_CHECKS or isinstance(expected, list):
        return field, "set"
    return field, "categorical"


def _tool():
    return {
        "scenarios": 0, "source_packages": 0, "scenarios_passing": 0, "scenarios_with_execution_error": 0,
        "checks": 0, "checks_passing": 0, "check_pass_fraction": None,
        "unlabeled_reported_outputs": 0, "error_categories": Counter(), "checks_by_field": {},
    }


def _field(ctype):
    return {
        "type": ctype, "labeled": 0, "passing": 0, "no_result_execution_error": 0,
        "expected_null": 0, "observed_null": 0,
    }


def _abstentions(field, labels, expected, observed, errored):
    counts = field.setdefault("explicit_deferrals", {
        "expected": 0, "observed": 0, "matched_class": 0, "both_explicit_other_class": 0,
        "unexpected_deferral": 0, "omitted_expected_deferral": 0, "substantive_when_deferral_expected": 0,
    })
    expected_deferred = isinstance(expected, str) and expected in labels
    observed_deferred = not errored and isinstance(observed, str) and observed in labels
    counts["expected"] += expected_deferred
    counts["observed"] += observed_deferred
    if expected_deferred and observed_deferred:
        counts["matched_class" if expected == observed else "both_explicit_other_class"] += 1
    elif observed_deferred:
        counts["unexpected_deferral"] += 1
    elif expected_deferred:
        key = ("omitted_expected_deferral" if observed is None or errored or type(observed) is not str
               else "substantive_when_deferral_expected")
        counts[key] += 1


def _record(field, kind, key, ctype, expected, observed, ok, errored):
    field["labeled"] += 1
    field["passing"] += ok
    field["no_result_execution_error"] += errored
    field["expected_null"] += expected is None
    field["observed_null"] += not errored and observed is None
    if ctype == "categorical":
        outcomes = field.setdefault("expected_to_observed", {})
        row = outcomes.setdefault(_outcome(expected), Counter())
        row["<execution error>" if errored else _outcome(observed)] += 1
        labels = ABSTAIN_BY_CHECK.get((kind, key))
        if labels:
            _abstentions(field, labels, expected, observed, errored)
    elif ctype == "set" and _strings(expected):
        counts = field.setdefault("string_set_membership", Counter())
        if not errored and _strings(observed):
            want, got = set(expected), set(observed)
            counts.update(comparable_checks=1, matched_members=len(want & got),
                          unexpected_members=len(got - want), missed_members=len(want - got))
        else:
            counts["unavailable_or_non_string_results"] += 1
    elif ctype == "numeric" and _number(expected) and _number(observed) and not errored:
        field.setdefault("_absolute_errors", []).append(abs(observed - expected))


def summarize(data: bytes, inventory: list[str]) -> dict:
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError("Input report exceeds byte limit.")
    raw = json.loads(data)
    if not isinstance(raw, dict) or not isinstance(raw.get("scenarios"), list) or not raw["scenarios"]:
        raise ValueError("Expected a nonempty retained scenario report.")
    if not inventory or len(set(inventory)) != len(inventory) or not all(isinstance(t, str) and t for t in inventory):
        raise ValueError("Expected a nonempty unique MCP tool inventory.")
    by_tool = {name: _tool() for name in sorted(inventory)}
    seen = set()
    packages = defaultdict(set)
    mismatches = []
    for scenario in raw["scenarios"]:
        sid, kind, package, checks = (scenario.get(k) for k in ("id", "kind", "package", "checks"))
        if (not all(isinstance(v, str) and v for v in (sid, kind, package))
                or (sid, kind) in seen or kind not in AUDITED_KINDS
                or not isinstance(checks, dict) or not checks):
            raise ValueError("Invalid, duplicate, or unrecognized labeled scenario.")
        seen.add((sid, kind))
        name = TOOL_ALIASES.get(kind, kind)
        if name not in by_tool:
            raise ValueError(f"Retained report kind no longer maps to the MCP inventory: {kind}")
        tool = by_tool[name]
        errored = bool(scenario.get("error"))
        tool["scenarios"] += 1
        tool["scenarios_with_execution_error"] += errored
        packages[name].add(package)
        unlabeled = scenario.get("unlabeled_fields_reported", [])
        if not _strings(unlabeled):
            raise ValueError("Unlabeled field list must be a list of strings.")
        tool["unlabeled_reported_outputs"] += len(unlabeled)
        scenario_ok = not errored
        for check, value in checks.items():
            if not isinstance(value, dict) or type(value.get("ok")) is not bool or not {"expected", "got"} <= value.keys():
                raise ValueError("Checks require retained expected, got and Boolean ok fields.")
            want, got, ok = value["expected"], value["got"], value["ok"]
            ok = ok and not errored
            scenario_ok &= ok
            tool["checks"] += 1
            tool["checks_passing"] += ok
            field_key, ctype = _slot(kind, check, want)
            field = tool["checks_by_field"].setdefault(field_key, _field(ctype))
            if field["type"] != ctype:
                raise ValueError("Inconsistent label field type.")
            _record(field, kind, field_key, ctype, want, got, ok, errored)
            if not ok:
                label = "execution_error" if errored else classify(kind, check, want, got)
                tool["error_categories"][label] += 1
                mismatches.append({"scenario": sid, "tool": name, "check": check, "symptom": label})
        tool["scenarios_passing"] += scenario_ok
    for name, tool in by_tool.items():
        tool["source_packages"] = len(packages[name])
        tool["coverage"] = "retained_labeled_checks" if tool["checks"] else "zero_retained_labels"
        tool["check_pass_fraction"] = tool["checks_passing"] / tool["checks"] if tool["checks"] else None
        for field in tool["checks_by_field"].values():
            values = field.pop("_absolute_errors", [])
            if field["type"] == "numeric":
                field["numeric_pairs"] = len(values)
                field["mean_absolute_error_on_pairs"] = sum(values) / len(values) if values else None
    fingerprint = raw.get("fingerprint") or {}
    files = fingerprint.get("files")
    canonical_files = json.dumps(files, sort_keys=True, separators=(",", ":")).encode() if isinstance(files, dict) else None
    return {
        "label": raw.get("label"), "dataset_sha256": raw.get("dataset_sha256"),
        "report_sha256": hashlib.sha256(data).hexdigest(),
        "reported_run_time": raw.get("ran_at"),
        "reported_checkout_head": fingerprint.get("commit"),
        "reported_source_clean": fingerprint.get("source_clean"),
        "source_fingerprint_list_sha256": hashlib.sha256(canonical_files).hexdigest() if canonical_files is not None else None,
        "reported_source_changed_during_run": raw.get("source_changed_during_run"),
        "reported_dataset_changed_during_run": raw.get("dataset_changed_during_run"),
        "labeled_tools": sum(x["checks"] > 0 for x in by_tool.values()),
        "labeled_scenarios": len(seen),
        "by_tool": by_tool, "mismatches": mismatches,
    }


def bundle(paths: list[Path], inventory: list[str]) -> dict:
    summaries, seen = [], set()
    for path in paths:
        with path.open("rb") as source:
            summary = summarize(source.read(MAX_REPORT_BYTES + 1), inventory)
        digest = summary["report_sha256"]
        if digest in seen:
            raise ValueError("The same source report was supplied twice.")
        seen.add(digest)
        summaries.append({"report": path.name, **summary})
    return {
        "evaluation": "nonblind descriptive audit of retained labeled reports",
        "live_mcp_tool_inventory": inventory,
        "covered_by_any_supplied_report": sorted({
            t for run in summaries for t, row in run["by_tool"].items() if row["checks"]
        }),
        "runs_not_pooled": summaries,
        "limitations": [
            "No labels were added, current outputs were not all rerun, and results are not new independent or blind accuracy evidence.",
            "A dirty source checkout HEAD identifies its base only; the report's source fingerprint list identifies inspected files.",
            "The historical decide kind is mapped to the recovery_brief MCP tool's shared core, not to a new protocol verification.",
            "Check counts are not independent outcomes. Reports can reuse records, cases and labels and are deliberately not pooled.",
            "Null, explicit deferral and tool execution failure are distinct; phrase checks retain the source report's Boolean comparison.",
            "Set membership lacks a true-negative universe; numeric MAE excludes unavailable outputs and never replaces pass or failure counts.",
            "Error categories are observed symptoms, not root causes, and coverage gaps cannot imply pass or fail.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        report = bundle(args.reports, asyncio.run(_live_inventory()))
        data = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as target:
                target.write(data)
        else:
            print(data, end="")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
