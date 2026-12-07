"""Classify observed evaluation mismatches without changing the report or guessing their causes."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

ABSTENTIONS = {None, "missing", "unreadable", "conflicting", "not_stated", "could_not_read", "needs_confirmation"}


def classify(kind: str, check: str, expected, observed) -> str:
    if kind == "check_submittal" and observed == "complies" and expected != "complies":
        return "unexpected_compliance"
    if kind == "decide" and check == "answer" and observed == "yes" and expected != "yes":
        return "unexpected_unconditional_recovery"
    if kind == "find_alternatives" and check == "supported" and isinstance(expected, list) and isinstance(observed, list):
        expected_values = set(map(str, expected))
        actual_values = set(map(str, observed))
        extra, missed = actual_values - expected_values, expected_values - actual_values
        if extra:
            return "unexpected_supported_candidate"
        if missed:
            return "missed_supported_candidate"
    if (observed is None or isinstance(observed, str) and observed in ABSTENTIONS) and expected != observed:
        return "abstention_mismatch"
    if type(expected) in {int, float} and type(observed) in {int, float}:
        return "numeric_mismatch"
    if isinstance(expected, list) and isinstance(observed, list):
        return "set_or_order_mismatch"
    return "classification_or_contract_mismatch"


def audit(data: bytes) -> dict:
    raw = json.loads(data)
    if not isinstance(raw, dict) or not isinstance(raw.get("scenarios"), list) or not raw["scenarios"]:
        raise ValueError("Expected a report with a nonempty scenarios list.")
    counts: dict[str, Counter] = defaultdict(Counter)
    failures = []
    seen = set()
    for row in raw["scenarios"]:
        scenario, kind, checks = row["id"], row["kind"], row["checks"]
        key = (scenario, kind)
        if key in seen or not isinstance(checks, dict) or not checks:
            raise ValueError("Duplicate scenario or missing checks in report.")
        seen.add(key)
        for name, value in checks.items():
            if type(value.get("ok")) is not bool or "expected" not in value or "got" not in value:
                raise ValueError("A check must contain an explicit Boolean outcome, expected and observed values.")
            counts[kind]["checks"] += 1
            if value["ok"]:
                counts[kind]["correct"] += 1
            else:
                symptom = classify(kind, name, value["expected"], value["got"])
                counts[kind][symptom] += 1
                failures.append({"scenario": scenario, "tool": kind, "check": name, "observed_symptom": symptom})
    return {
        "evaluation": "error taxonomy of an existing report",
        "input_report_sha256": hashlib.sha256(data).hexdigest(),
        "label": raw.get("label"), "scenarios": len(seen),
        "by_tool": {k: dict(v) for k, v in sorted(counts.items())},
        "mismatches": failures,
        "limitations": [
            "Categories describe observed symptoms, not root causes or safety certifications.",
            "Includes only tools and checks in the given report; absence is not evidence of zero error.",
            "The audit does not relabel cases or constitute new blind evaluation.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(args.report.read_bytes()), indent=2))


if __name__ == "__main__":
    main()
