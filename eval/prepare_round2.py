"""Verify the Round 2 author freeze and prepare it for the existing blind CLI."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "sealed" / "independent-round2"
FREEZE_SHA256 = "f5fb7e1e820f32a86e42d53d22b0fb0effecb1965c3f70d726a15b2d0f34c154"


def prepare(destination: Path) -> int:
    manifest = (ROOT / "SHA256SUMS").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != FREEZE_SHA256:
        raise ValueError("Round 2 freeze manifest changed.")
    recorded = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        recorded[name] = digest
    actual = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in ROOT.rglob("*") if p.is_file() and p.name != "SHA256SUMS"}
    if actual != recorded:
        raise ValueError(f"Round 2 freeze mismatch: {sorted(k for k in actual.keys() | recorded.keys() if actual.get(k) != recorded.get(k))}")
    labels = json.loads((ROOT / "labels.json").read_text(encoding="utf-8"))
    case_folders = {path.name for path in (ROOT / "packages").iterdir() if path.is_dir()}
    if len(labels) != len(case_folders) or {row["id"] for row in labels} != case_folders:
        raise ValueError("Frozen label IDs and package directories disagree.")
    destination.mkdir(parents=True, exist_ok=False)
    for row in labels:
        target = destination / row["id"]
        shutil.copytree(ROOT / "packages" / row["id"], target)
        label_path = target / "labels.json"
        label_path.write_bytes((json.dumps(row, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return len(labels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Prepared {prepare(args.destination)} hash-verified cases at {args.destination}.")
