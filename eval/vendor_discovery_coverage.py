"""Measure widened public vendor discovery coverage against the frozen reference list."""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from pathlib import Path
from typing import Any

from pharos.public_vendor_discovery import PublicVendorRequest, discover_public_vendors
from pharos.record_linking import normalize_vendor

ROOT = Path(__file__).resolve().parent.parent
REF_DIR = ROOT / "eval" / "vendor_discovery_reference"
FIXTURES = ROOT / "tests" / "fixtures" / "public_vendor"
OUT = ROOT / "eval" / "results" / "vendor_discovery_coverage.json"


def _verify_reference_manifest() -> list[dict[str, Any]]:
    manifest = json.loads((REF_DIR / "MANIFEST.json").read_text(encoding="utf-8"))
    ref_path = REF_DIR / "reference.json"
    digest = hashlib.sha256(ref_path.read_bytes()).hexdigest()
    if digest != manifest["files"]["reference.json"]["sha256"]:
        raise ValueError("Reference MANIFEST.json SHA-256 mismatch.")
    return json.loads(ref_path.read_text(encoding="utf-8"))


def _offline_fetch(url: str) -> tuple[bytes, str]:
    for path in FIXTURES.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("source_url") == url:
            return json.dumps(data["response"]).encode("utf-8"), data["retrieved_at"]
    raise OSError(f"No recorded fixture for {url}")


def _offline_catalogue(category: str, _publisher: str | None) -> dict[str, Any]:
    mapping = {
        "transformer": "catalogue_schneider_transformer.json",
        "generator": "catalogue_generac_generator.json",
    }
    fname = mapping.get(category)
    if not fname:
        raise OSError(f"No catalogue fixture for {category}")
    return json.loads((FIXTURES / fname).read_text(encoding="utf-8"))["response"]


def _matches_ref(cand_name: str, ref_item: dict[str, Any]) -> bool:
    cand_norm = normalize_vendor(cand_name)
    targets = [ref_item["name"], *ref_item.get("aliases", [])]
    for t in targets:
        tn = normalize_vendor(t)
        if tn and (tn == cand_norm or tn in cand_norm or cand_norm in tn):
            return True
    return False


def run_coverage(*, live: bool = False, out: Path | None = OUT) -> dict[str, Any]:
    needs = _verify_reference_manifest()
    rows = []
    for need in needs:
        req = PublicVendorRequest(
            category=need["category"],
            region=need.get("subregion") or need["region"],
            ratings=need.get("ratings") or {},
            max_candidates=25,
        )
        if live:
            res = discover_public_vendors(req)
        else:
            res = discover_public_vendors(req, fetch=_offline_fetch, catalogue=_offline_catalogue)
        cands = res.candidates
        verified_real = sum(
            1 for c in cands
            if c.legal_name.strip() and any(s.url.startswith("https://") for s in c.sources)
        )
        matched_refs = [
            rv["name"] for rv in need["reference_vendors"]
            if any(_matches_ref(c.legal_name, rv) for c in cands)
        ]
        recall = round(len(matched_refs) / len(need["reference_vendors"]), 3) if need["reference_vendors"] else 0.0
        med_conf = round(statistics.median([c.confidence for c in cands]), 2) if cands else 0.0
        share_human = round(sum(1 for c in cands if c.needs_human) / len(cands), 3) if cands else 0.0
        rows.append({
            "id": need["id"],
            "category": need["category"],
            "region": need.get("subregion") or need["region"],
            "leads_returned": len(cands),
            "leads_verified_real": verified_real,
            "invented_count": len(cands) - verified_real,
            "reference_count": len(need["reference_vendors"]),
            "reference_matched": matched_refs,
            "recall": recall,
            "median_confidence": med_conf,
            "share_needing_human": share_human,
            "sources_ok": [s.source for s in res.sources if s.status == "ok"],
        })

    summary = {
        "mode": "live" if live else "offline_recorded_fixtures",
        "needs_count": len(rows),
        "total_leads": sum(r["leads_returned"] for r in rows),
        "total_verified_real": sum(r["leads_verified_real"] for r in rows),
        "total_invented": sum(r["invented_count"] for r in rows),
        "mean_recall": round(sum(r["recall"] for r in rows) / len(rows), 3),
        "median_confidence": round(statistics.median([r["median_confidence"] for r in rows if r["leads_returned"]]), 2),
        "note": "Reference list is team-built from public manufacturer sites and trade directories, not exhaustive.",
        "needs": rows,
    }
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    report = run_coverage(live=args.live)
    print(json.dumps(report, indent=2))
