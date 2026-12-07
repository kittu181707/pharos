"""Split a check_submittal result into answered, abstained and not-found items.

The headline "items correct" mixes two different behaviours: refusing to judge (safe, but not an answer) and
answering wrongly (unsafe). This script separates them so the docs can quote a precision when answering
without hiding the abstention rate.

    uv run --locked python eval/accuracy_split.py eval/results/blind-first-run.json
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

DEFINITE = {"complies", "deviates"}
ABSTAIN = {"needs_review", "conflicting", "unreadable", None}


def classify(expected, got):
    if got == expected:
        return "correct"
    if got in ABSTAIN:
        return "abstained"
    if got == "missing":
        return "not_found"
    if got in DEFINITE:
        return "wrong_definite"
    return "other"


def main(argv: list[str]) -> int:
    for name in argv:
        data = json.loads(Path(name).read_text(encoding="utf-8"))
        tally: Counter[str] = Counter()
        by_kind: dict[str, Counter[str]] = defaultdict(Counter)
        for row in data["scenarios"]:
            if row["kind"] != "check_submittal":
                continue
            for check in row["checks"].values():
                kind = classify(check["expected"], check["got"])
                tally[kind] += 1
                by_kind[row["package"]][kind] += 1
        total = sum(tally.values())
        answered = sum(1 for row in data["scenarios"] if row["kind"] == "check_submittal"
                       for check in row["checks"].values() if check["got"] in DEFINITE)
        answered_ok = sum(1 for row in data["scenarios"] if row["kind"] == "check_submittal"
                          for check in row["checks"].values()
                          if check["got"] in DEFINITE and check["ok"])
        print(f"{Path(name).name}: {total} labelled submittal items")
        print(f"  correct {tally['correct']}  answered-with-a-verdict {answered} "
              f"(of which correct {answered_ok}, wrong {answered - answered_ok})")
        if answered:
            print(f"  precision when answering: {answered_ok / answered:.1%}")
        print(f"  abstained/refused {tally['abstained']}  reported-not-found {tally['not_found']} "
              f"  other {tally['other']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
