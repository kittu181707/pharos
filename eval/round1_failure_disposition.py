"""Compare Round 1 reports without assuming their input digests match."""
import argparse
import json
from pathlib import Path


def read_report(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    checks = {}
    for row in raw["scenarios"]:
        for field, check in row["checks"].items():
            key = (row["id"], field)
            if key in checks:
                raise ValueError(f"{path}: duplicate check: {key}")
            checks[key] = check
    return raw, checks


def disposition(first_path, retained_path, replay_path):
    first, old = read_report(first_path)
    retained, previous = read_report(retained_path)
    replay, current = read_report(replay_path)
    if old.keys() != previous.keys() or old.keys() != current.keys():
        raise ValueError("Reports do not have identical scenario/check keys")
    digest_match = (
        first["dataset_sha256"] == retained["dataset_sha256"] == replay["dataset_sha256"]
    )
    misses = []
    for (scenario, field), original in sorted(old.items()):
        key = (scenario, field)
        before, after = previous[key], current[key]
        if original["expected"] != before["expected"] or original["expected"] != after["expected"]:
            raise ValueError(f"Changed expected value for {key}")
        if original["ok"] and before["ok"] and after["ok"]:
            continue
        if after["ok"]:
            state = "passes_in_replay"
        elif before["ok"]:
            state = "mismatch_not_in_retained_regression"
        else:
            state = "mismatch_also_in_retained_regression"
        misses.append(
            {
                "scenario": scenario,
                "field": field,
                "state": state,
                "first": original,
                "retained": before,
                "replay": after,
            }
        )
    return {
        "comparable_same_dataset": digest_match,
        "dataset_sha256": {
            "first": first["dataset_sha256"],
            "retained": retained["dataset_sha256"],
            "replay": replay["dataset_sha256"],
        },
        "totals": {label: report["totals"] for label, report in (
            ("first", first), ("retained", retained), ("replay", replay)
        )},
        "checks": misses,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("first", "retained", "replay"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(disposition(args.first, args.retained, args.replay), indent=2))
