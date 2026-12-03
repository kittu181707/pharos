"""Compare deterministic fields and human-review proposals on hash-pinned vendor PDFs."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from statistics import median

from pydantic import Field

from pharos import extract, llm_extract
from pharos.blind_eval import source_fingerprint
from pharos.ingest import load_document
from pharos.schemas import DocumentInput, FieldValue
from pharos.telemetry import ToolOutput, measured

ROOT = Path(__file__).resolve().parents[1]


class ParsedFields(ToolOutput):
    fields: dict[str, FieldValue]
    notes: list[str] = Field(default_factory=list)


@measured
def read(path: Path, client=None) -> ParsedFields:
    document = load_document(DocumentInput(role="alternate", path=str(path), name=path.name))
    fields = extract.extract_document(document)
    notes = llm_extract.augment(document, fields, client)
    return ParsedFields(fields=fields, notes=notes)


def matches(value, pages, expected, page) -> bool:
    if expected is None:
        return value is None
    return isinstance(value, (float, int)) and math.isclose(value, expected, abs_tol=0.01) and page in pages


def probe(root: Path, client=None, allow_missing=(), manifest=ROOT / "data/public_docs_manifest.json") -> dict:
    vendors = [r for r in json.loads(manifest.read_text(encoding="utf-8")) if "ratings" in r]
    omitted = [record["file"] for record in vendors
               if record["file"] in allow_missing and not (root / record["file"]).exists()]
    vendors = [record for record in vendors if record["file"] not in omitted]
    if not vendors:
        raise ValueError("No pinned vendor PDFs were available to score.")
    modes = [("rules", None)] + ([("rules_plus_review", client)] if client is not None else [])
    result = {"source": source_fingerprint(), "dataset": "development-labeled manufacturer documents", "omitted": omitted,
              "documents": {r["file"]: r["sha256"] for r in vendors}, "runs": {}}
    for mode, backend in modes:
        rows, counts, latency = [], Counter(), []
        evidence_buckets: dict[str, Counter] = {}
        for record in vendors:
            path = root / record["file"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError(f"{path.name}: public document hash changed")
            parsed = read(path, backend)
            latency.append(parsed.meta.latency_ms)
            checks = {}
            for name, (expected, page) in record["ratings"].items():
                field = parsed.fields[name]
                pages = [e.page for e in field.evidence]
                ok = matches(field.value, pages, expected, page)
                counts["checks"] += 1
                counts["correct"] += ok
                bucket = ("unresolved" if field.status != "documented" else
                          "documented score >= 0.85" if field.confidence >= 0.85 else "documented score < 0.85")
                breakdown = evidence_buckets.setdefault(bucket, Counter())
                breakdown["checks"] += 1
                breakdown["correct"] += ok
                check = {"expected": expected, "expected_page": page, "got": field.value, "pages": pages,
                         "status": field.status, "evidence_score": field.confidence, "correct": ok}
                candidate = (field.detail or {}).get("review_candidate")
                if candidate:
                    review_correct = matches(candidate["value"], [candidate["evidence"]["page"]], expected, page)
                    counts["scored_review_candidates"] += 1
                    counts["correct_review_candidates"] += review_correct
                    check["review_candidate"] = candidate | {"field_and_page_correct": review_correct}
                checks[name] = check
            rows.append({"document": path.name, "meta": parsed.meta.model_dump(),
                         "notes": parsed.notes, "checks": checks})
        result["runs"][mode] = {"counts": dict(counts), "median_latency_ms": median(latency), "rows": rows,
                                "evidence_buckets": {key: dict(values) for key, values in evidence_buckets.items()}}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / ".cache/public_docs")
    parser.add_argument("--manifest", type=Path, default=ROOT / "data/public_docs_manifest.json")
    parser.add_argument("--hybrid", action="store_true", help="Enable configured provider. Document text is sent to that endpoint.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--allow-missing", action="append", default=[], metavar="FILE")
    parser.add_argument("--expect-all", action="store_true", help="Fail if a labeled rule check regresses.")
    args = parser.parse_args()
    client = llm_extract.client_from_env() if args.hybrid else None
    if args.hybrid and client is None:
        parser.error("Configure the optional model provider before running --hybrid.")
    evidence = probe(args.root, client, args.allow_missing, args.manifest)
    result = json.dumps(evidence, indent=2, ensure_ascii=False)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(result + "\n")
    else:
        print(result)

    counts = evidence["runs"]["rules"]["counts"]
    if args.expect_all and counts["correct"] != counts["checks"]:
        raise SystemExit(1)
