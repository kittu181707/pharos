"""Re-download the USAID SCMS dataset from eval/scms_source.json and verify SHA-256."""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import urllib.request
from pathlib import Path


def fetch_scms(
    source_meta: Path = Path("eval/scms_source.json"),
    dest_dir: Path = Path(r"D:\early-access\datasets\scms"),
) -> Path:
    meta = json.loads(source_meta.read_text(encoding="utf-8"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / meta["filename"]
    if not target.exists():
        print(f"Downloading {meta['dataset']} -> {target} ...")
        ctx = ssl._create_unverified_context()
        req = urllib.request.Request(meta["url"], headers={"User-Agent": "PharosEval/1.0"})
        with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
            target.write_bytes(resp.read())
    data = target.read_bytes()
    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != meta["sha256"]:
        raise RuntimeError(
            f"SHA-256 mismatch for {target}: expected {meta['sha256']}, got {actual_sha}"
        )
    print(f"Verified SCMS CSV: {target} ({len(data)} bytes, sha256={actual_sha[:12]}...)")
    return target


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source-meta", type=Path, default=Path("eval/scms_source.json"))
    ap.add_argument("--dest", type=Path, default=Path(r"D:\early-access\datasets\scms"))
    args = ap.parse_args()
    fetch_scms(args.source_meta, args.dest)


if __name__ == "__main__":
    main()
