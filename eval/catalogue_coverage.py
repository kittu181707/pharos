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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("discovery_report", type=Path)
    parser.add_argument("reference_roster", type=Path)
    args = parser.parse_args(argv)
    result = score(json.loads(args.discovery_report.read_text(encoding="utf-8")),
                   json.loads(args.reference_roster.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
