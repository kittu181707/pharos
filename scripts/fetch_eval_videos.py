"""Re-download licensed evaluation videos from eval/video_sources.json and verify SHA-256."""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import urllib.request
from pathlib import Path


def fetch_eval_videos(
    sources_path: Path = Path("eval/video_sources.json"),
    dest_dir: Path = Path(r"D:\early-access\site_videos"),
) -> list[dict]:
    data = json.loads(sources_path.read_text(encoding="utf-8"))
    clips = data.get("clips") or []
    dest_dir.mkdir(parents=True, exist_ok=True)
    ctx = ssl._create_unverified_context()
    verified: list[dict] = []
    for clip in clips:
        target = dest_dir / clip["filename"]
        if not target.exists():
            print(f"Downloading {clip['id']} -> {target} ...")
            req = urllib.request.Request(clip["direct_url"], headers={"User-Agent": "PharosEval/1.0"})
            with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
                target.write_bytes(resp.read())
        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_sha != clip["sha256"]:
            raise RuntimeError(
                f"SHA-256 mismatch for {target}: expected {clip['sha256']}, got {actual_sha}"
            )
        print(f"Verified {clip['id']}: {target} ({actual_sha[:12]}...)")
        verified.append({"id": clip["id"], "path": str(target), "sha256": actual_sha})
    return verified


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch and SHA-256 verify real job-site evaluation videos.")
    ap.add_argument("--sources", type=Path, default=Path("eval/video_sources.json"))
    ap.add_argument("--dest", type=Path, default=Path(r"D:\early-access\site_videos"))
    args = ap.parse_args()
    fetch_eval_videos(args.sources, args.dest)


if __name__ == "__main__":
    main()
