"""Measure widened product discovery coverage against the frozen reference list."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pharos.context import build_context
from pharos.discovery import find_alternatives
from pharos.ingest import Page, ParsedDocument
from pharos.schemas import PublicCatalogueSearch

ROOT = Path(__file__).resolve().parent.parent
REF_DIR = ROOT / "eval" / "product_discovery_reference"
OUT = ROOT / "eval" / "results" / "product_discovery_coverage.json"


def _verify_reference() -> list[dict[str, Any]]:
    manifest = json.loads((REF_DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    ref_path = REF_DIR / "reference.json"
    digest = hashlib.sha256(ref_path.read_bytes()).hexdigest()
    if digest != manifest["files"]["reference.json"]["sha256"]:
        raise ValueError("Product discovery reference MANIFEST.json SHA-256 mismatch.")
    return json.loads(ref_path.read_text(encoding="utf-8"))


def run_coverage(*, out: Path | None = OUT) -> dict[str, Any]:
    needs = _verify_reference()
    rows = []
    for need in needs:
        spec_doc = ParsedDocument(
            role="spec",
            name=f"{need['id']}.txt",
            sha256=hashlib.sha256(need["spec_text"].encode("utf-8")).hexdigest(),
            kind="txt",
            pages=[Page(number=1, text=need["spec_text"])],
        )
        ctx = build_context(need["id"], {"spec": spec_doc}, {}, None)
        res = find_alternatives(ctx, max_candidates=25, public_catalogue=PublicCatalogueSearch())
        expected = set(need["expected_equivalents"])
        non_shortfall_models = {c.model for c in res.candidates if c.verdict != "falls_short" and c.model}
        supported_models = {c.model for c in res.candidates if c.verdict == "supported" and c.model}
        true_found = sorted(expected & non_shortfall_models)
        false_matches = sorted(supported_models - expected)
        share_human = (
            round(sum(1 for c in res.candidates if c.open_points or c.verdict != "supported") / len(res.candidates), 3)
            if res.candidates else 0.0
        )
        rows.append({
            "id": need["id"],
            "equipment_type": res.equipment_type,
            "candidates_returned": len(res.candidates),
            "expected_count": len(expected),
            "true_equivalents_found": true_found,
            "recall": round(len(true_found) / len(expected), 3) if expected else 0.0,
            "false_matches": len(false_matches),
            "false_match_models": false_matches,
            "share_needing_human": share_human,
        })

    summary = {
        "needs_count": len(rows),
        "total_candidates": sum(r["candidates_returned"] for r in rows),
        "total_expected": sum(r["expected_count"] for r in rows),
        "total_true_equivalents_found": sum(len(r["true_equivalents_found"]) for r in rows),
        "mean_recall": round(sum(r["recall"] for r in rows) / len(rows), 3),
        "total_false_matches": sum(r["false_matches"] for r in rows),
        "needs": rows,
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(run_coverage(), indent=2))
