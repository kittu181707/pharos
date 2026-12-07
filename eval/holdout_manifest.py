"""Seal an evaluation corpus and check exact-byte overlap; this does not establish independence."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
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


def seal(root: Path, known_roots: list[Path]) -> dict:
    data = snapshot(root)
    known = {record.sha256 for known_root in known_roots for record in snapshot(known_root)}
    overlap = [record.path for record in data if record.sha256 in known]
    return {
        "format": 1,
        "artifacts": [record.__dict__ for record in data],
        "exact_byte_overlap": overlap,
        "known_corpora_checked": len(known_roots),
        "limitations": [
            "Exact-byte overlap checks do not detect paraphrases, re-encoding, or shared underlying documents.",
            "A hash manifest does not prove independent authorship, correct labels, or evaluator blindness.",
        ],
    }


def verify(root: Path, expected: dict, known_roots: list[Path]) -> dict:
    if expected.get("format") != 1 or not isinstance(expected.get("artifacts"), list):
        raise ValueError("Invalid holdout manifest.")
    actual = seal(root, known_roots)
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
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("seal", "verify"))
    parser.add_argument("corpus", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--known-corpus", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        if args.manifest.resolve().is_relative_to(args.corpus.resolve()):
            raise ValueError("Keep the manifest outside the corpus being fingerprinted.")
        if args.mode == "seal":
            result = seal(args.corpus, args.known_corpus)
            if result["exact_byte_overlap"]:
                print(json.dumps(result, indent=2))
                return 1
            with args.manifest.open("x", encoding="utf-8") as handle:
                json.dump(result, handle, indent=2)
                handle.write("\n")
            return 0
        result = verify(args.corpus, json.loads(args.manifest.read_text(encoding="utf-8")), args.known_corpus)
        print(json.dumps(result, indent=2))
        return int(any(result[key] for key in ("changed", "missing", "additional", "exact_byte_overlap")))
    except (OSError, ValueError, KeyError, AttributeError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
