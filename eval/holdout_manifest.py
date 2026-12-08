"""Seal an evaluation corpus and check scoped overlap; this does not establish independence."""
from __future__ import annotations

import argparse
import codecs
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
import hashlib
import json
import os
import stat
import unicodedata
from pathlib import Path


@dataclass(frozen=True)
class Digest:
    path: str
    sha256: str
    bytes: int


def snapshot(root: Path) -> list[Digest]:
    """Hash only regular files beneath the explicitly chosen corpus root."""
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("The corpus root must be a directory.")
    records = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"Corpus must not contain symlinks: {rel}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Corpus includes a non-regular file: {rel}")
        with path.open("rb") as file:
            sha = hashlib.file_digest(file, "sha256").hexdigest()
            length = file.tell()
        records.append(Digest(rel.as_posix(), sha, length))
    if not records:
        raise ValueError("The corpus is empty.")
    return records



MAX_NORMALIZED_BYTES = 4 * 1024 * 1024
PROFILE = "utf-bom-nfc-whitespace-and-decimal-json-v1"
_TEXT_SUFFIXES = {".txt", ".text", ".md"}


def _decode(data: bytes) -> str:
    # Require a BOM for UTF-16/32 to avoid guessing at binary content. Longer
    # signatures must be tested first (UTF-32 LE shares the UTF-16 LE prefix).
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _reject_constant(_):
    raise ValueError("nonfinite JSON number")


def _unique_pairs(pairs):
    item = {}
    for key, value in pairs:
        if key in item:
            raise ValueError("duplicate JSON key")
        item[key] = value
    return item


def _canonical_json(value):
    # Explicit type tags prevent a legitimate object or array from colliding
    # with the internal representation of a number, Boolean, or null.
    if isinstance(value, dict):
        return ("object", [(key, _canonical_json(val)) for key, val in sorted(value.items())])
    if isinstance(value, list):
        return ("array", [_canonical_json(item) for item in value])
    if isinstance(value, Decimal):
        sign, digits, exponent = value.as_tuple()
        if not value:
            return ("number", 0, "0", 0)
        end = len(digits)
        while digits[end - 1] == 0:
            end -= 1
        return ("number", sign, "".join(map(str, digits[:end])), exponent + len(digits) - end)
    if isinstance(value, str):
        return ("string", value)
    if type(value) is bool:
        return ("boolean", value)
    if value is None:
        return ("null",)
    raise ValueError("unsupported JSON value")


def _normalized_key(root: Path, artifact: Digest) -> tuple[tuple[str, str] | None, str | None]:
    suffix = Path(artifact.path).suffix.casefold()
    if suffix not in _TEXT_SUFFIXES | {".json"}:
        return None, "unsupported_file_type"
    if artifact.bytes > MAX_NORMALIZED_BYTES:
        return None, "normalization_size_limit"
    fd = os.open(root / artifact.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"Corpus artifact changed type: {artifact.path}")
        raw = stream.read(MAX_NORMALIZED_BYTES + 1)
    if len(raw) != artifact.bytes or hashlib.sha256(raw).hexdigest() != artifact.sha256:
        raise ValueError(f"Corpus artifact changed while scanning: {artifact.path}")
    try:
        decoded = _decode(raw)
    except UnicodeError:
        return None, "invalid_or_unsupported_encoding"
    if suffix == ".json":
        try:
            parsed = json.loads(decoded, parse_int=Decimal, parse_float=Decimal,
                                parse_constant=_reject_constant, object_pairs_hook=_unique_pairs)
            canonical = json.dumps(_canonical_json(parsed), ensure_ascii=True, separators=(",", ":"))
        except (ValueError, InvalidOperation, RecursionError, OverflowError):
            return None, "invalid_or_unsupported_json"
        kind = "canonical_json"
    else:
        if any(ch < " " and ch not in "\t\r\n" for ch in decoded):
            return None, "nontext_control_character"
        canonical = " ".join(unicodedata.normalize("NFC", decoded).split())
        if not canonical:
            return None, "empty_normalized_text"
        kind = "normalized_text"
    return (kind, hashlib.sha256(canonical.encode("utf-8")).hexdigest()), None


def _normalization_scan(root: Path, records: list[Digest], known: list[tuple[Path, list[Digest]]]) -> dict:
    index = defaultdict(dict)
    total_per_key = defaultdict(int)
    skipped = {"holdout": defaultdict(int), "known_corpora": defaultdict(int)}
    scan_counts = {"holdout": 0, "known_corpora": 0}
    for index_number, (known_root, files) in enumerate(known, 1):
        for artifact in files:
            key, skip = _normalized_key(known_root, artifact)
            if key is None:
                skipped["known_corpora"][skip] += 1
                continue
            scan_counts["known_corpora"] += 1
            total_per_key[key] += 1
            count, source_index, source_path = index[key].get(artifact.sha256, (0, index_number, artifact.path))
            index[key][artifact.sha256] = (count + 1, source_index, source_path)
    hits = []
    for artifact in records:
        key, skip = _normalized_key(root, artifact)
        if key is None:
            skipped["holdout"][skip] += 1
            continue
        scan_counts["holdout"] += 1
        # Do not repeat exact-byte overlap. Retain a count and one concrete
        # witness instead of expanding all pair combinations for large suites.
        seen_bytes = index.get(key, {})
        exact = seen_bytes.get(artifact.sha256, (0, None, None))[0]
        matches = total_per_key[key] - exact
        if matches:
            _, source_index, source_path = next(v for raw_sha, v in seen_bytes.items() if raw_sha != artifact.sha256)
            hits.append({"path": artifact.path, "mode": key[0], "known_matches": matches,
                         "example_known_corpus_1_based": source_index, "example_known_path": source_path})
    return {
        "profile": PROFILE, "hits": hits, "scanned": scan_counts,
        "skipped_by_reason": {k: dict(sorted(v.items())) for k, v in skipped.items()},
    }

def seal(root: Path, known_roots: list[Path], *, normalized: bool = False) -> dict:
    data = snapshot(root)
    known_snapshots = [(known_root, snapshot(known_root)) for known_root in known_roots]
    known = {record.sha256 for _, records in known_snapshots for record in records}
    overlap = [record.path for record in data if record.sha256 in known]
    result = {
        "format": 1,
        "artifacts": [record.__dict__ for record in data],
        "exact_byte_overlap": overlap,
        "known_corpora_checked": len(known_roots),
        "limitations": [
            "Exact-byte overlap checks do not detect paraphrases, re-encoding, or shared underlying documents.",
            "A hash manifest does not prove independent authorship, correct labels, or evaluator blindness.",
        ],
    }
    if normalized:
        result["normalized_overlap"] = _normalization_scan(root, data, known_snapshots)
        result["limitations"].append(
            "Normalized checks compare entire selected text/JSON files; they do not detect paraphrases, extracted PDF/OCR content, or shared source lineage."
        )
    return result


def verify(root: Path, expected: dict, known_roots: list[Path], *, normalized: bool = False) -> dict:
    if expected.get("format") != 1 or not isinstance(expected.get("artifacts"), list):
        raise ValueError("Invalid holdout manifest.")
    if "normalized_overlap" in expected:
        stored_profile = expected["normalized_overlap"]
        if not isinstance(stored_profile, dict) or stored_profile.get("profile") != PROFILE:
            raise ValueError("Invalid or unsupported normalized overlap profile.")
        if len(known_roots) != expected.get("known_corpora_checked"):
            raise ValueError("Supply the same number of known corpora as recorded in the normalized manifest.")
    actual = seal(root, known_roots, normalized=normalized or "normalized_overlap" in expected)
    old = {row["path"]: row for row in expected["artifacts"]}
    if len(old) != len(expected["artifacts"]):
        raise ValueError("Duplicate artifact in holdout manifest.")
    new = {row["path"]: row for row in actual["artifacts"]}
    return {
        "changed": sorted(path for path in old.keys() & new.keys() if old[path] != new[path]),
        "missing": sorted(old.keys() - new.keys()),
        "additional": sorted(new.keys() - old.keys()),
        "exact_byte_overlap": actual["exact_byte_overlap"],
        "known_corpora_checked": actual["known_corpora_checked"],
        "limitations": actual["limitations"],
        **({"normalized_overlap": actual["normalized_overlap"]} if "normalized_overlap" in actual else {}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seal", "verify"))
    parser.add_argument("corpus", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--known-corpus", type=Path, action="append", default=[])
    parser.add_argument("--normalized-overlap", action="store_true",
                        help="Reject normalized text or canonical JSON overlap beyond exact copies.")
    args = parser.parse_args()
    try:
        if args.manifest.resolve().is_relative_to(args.corpus.resolve()):
            raise ValueError("Keep the manifest outside the corpus being fingerprinted.")
        if args.mode == "seal":
            result = seal(args.corpus, args.known_corpus, normalized=args.normalized_overlap)
            if result["exact_byte_overlap"] or result.get("normalized_overlap", {}).get("hits"):
                print(json.dumps(result, indent=2))
                return 1
            with args.manifest.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2)
                handle.write("\n")
            return 0
        result = verify(args.corpus, json.loads(args.manifest.read_text(encoding="utf-8")), args.known_corpus,
                        normalized=args.normalized_overlap)
        print(json.dumps(result, indent=2))
        failures = any(result[key] for key in ("changed", "missing", "additional", "exact_byte_overlap"))
        return int(failures or bool(result.get("normalized_overlap", {}).get("hits")))
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
