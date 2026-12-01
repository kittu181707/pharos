"""Reclassify the preserved blind report. This changes neither its scores nor its labels."""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

SUBMITTAL_ABSTENTIONS = (None, "missing", "unreadable", "conflicting")
DEFAULT = Path(__file__).parent / "results" / "blind-first-run.json"


def audit(report: dict) -> dict:
    total: Counter = Counter()
    by_kind: dict[str, Counter] = defaultdict(Counter)
    contradicted_catalog_candidates = []
    for row in report["scenarios"]:
        kind = row["kind"]
        for name, check in row["checks"].items():
            result = "correct" if check["ok"] else "mismatch"
            if not check["ok"] and kind == "check_submittal" and check["got"] in SUBMITTAL_ABSTENTIONS:
                result = "abstained"
            if not check["ok"] and kind == "check_submittal" and check["got"] == "complies":
                total["false_compliance"] += 1
            if not check["ok"] and kind == "decide" and name == "answer" and check["got"] == "yes":
                total["unexpected_unconditional_date_answer"] += 1
            total[result] += 1
            by_kind[kind][result] += 1
        if kind == "find_alternatives":
            checks = row["checks"]
            supported = set(checks["supported"]["got"] or [])
            for name in ("falls_short", "needs_confirmation"):
                for model in sorted(supported.intersection(checks[name]["expected"])):
                    contradicted_catalog_candidates.append({"scenario": row["id"], "model": model, "expected": name})
    breakdown = ("correct", "abstained", "mismatch")
    return {
        "label": report["label"],
        "totals": {key: total[key] for key in breakdown},
        "by_kind": {kind: {key: count[key] for key in breakdown} for kind, count in by_kind.items()},
        "false_compliance": total["false_compliance"],
        "unexpected_unconditional_date_answer": total["unexpected_unconditional_date_answer"],
        "catalog_support_contradicted_by_explicit_label": contradicted_catalog_candidates,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?", default=DEFAULT)
    args = parser.parse_args()
    print(json.dumps(audit(json.loads(args.report.read_text(encoding="utf-8"))), indent=2))
