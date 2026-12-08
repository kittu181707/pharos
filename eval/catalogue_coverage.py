"""Evaluate product-discovery JSON against an independently assembled source roster.

The denominator is explicitly this roster, never the wider market.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def _identity(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Model identifiers must be nonempty strings.")
    return value.strip().casefold()


def score(report: dict, reference: dict) -> dict:
    scope = ("publisher", "market", "category")
    if any(not reference.get(key) or report.get(key) != reference[key] for key in scope):
        raise ValueError("Discovery and reference publisher, market, and category must match.")
    if not reference.get("provenance") or not reference.get("models"):
        raise ValueError("An independently prepared, nonempty roster and its provenance are required.")
    expected = {_identity(value) for value in reference["models"]}
    matches = [_identity(row["model"]) for row in report["products"]]
    unique = set(matches)
    true = unique & expected
    return {
        **{key: reference[key] for key in scope},
        "reference_provenance": reference["provenance"],
        "reference_count": len(expected),
        "unique_results": len(unique),
        "duplicate_results": len(matches) - len(unique),
        "true_positives": len(true),
        "out_of_reference": sorted(unique - expected),
        "missed_reference": sorted(expected - unique),
        "precision_against_reference": len(true) / len(unique) if unique else None,
        "recall_against_reference": len(true) / len(expected),
        "pages_attempted": report["pages_attempted"],
        "skipped_pages": len(report["skipped"]),
        "qualification": "Only against the supplied roster; out-of-reference models may be real when the roster is incomplete.",
    }


def combine_reports(reports: list[dict]) -> dict:
    if not reports:
        raise ValueError("At least one discovery report is required.")
    if len(reports) == 1:
        return reports[0]
    first = reports[0]
    scope = ("publisher", "market", "category")
    if any(any(row.get(key) != first.get(key) for key in scope) for row in reports):
        raise ValueError("All discovery window scopes must match.")
    rosters = [(row.get("manufacturer_index") or {}).get("ordered_roster_sha256") for row in reports]
    if not rosters[0] or len(set(rosters)) != 1:
        raise ValueError("Combined windows require a common ordered catalogue roster hash.")
    return {
        **first,
        "products": [item for row in reports for item in row["products"]],
        "pages_attempted": sum(row["pages_attempted"] for row in reports),
        "skipped": [item for row in reports for item in row["skipped"]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("discovery_report", type=Path)
    parser.add_argument("reference_roster", type=Path)
    parser.add_argument("--additional-report", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in [args.discovery_report, *args.additional_report]]
    try:
        result = score(combine_reports(reports), json.loads(args.reference_roster.read_text(encoding="utf-8")))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
