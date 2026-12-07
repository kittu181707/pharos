"""Download pinned MediaPipe Tasks vision models and write SHA-256 manifest."""
from __future__ import annotations

import hashlib
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pharos.video_pipeline import VISION_MODEL_MANIFEST


def fetch_vision_models(dest_dir: Path = Path("models/vision")) -> dict:
    dest_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict] = {"models": {}}
    for key, spec in VISION_MODEL_MANIFEST.items():
        target = dest_dir / spec["filename"]
        if not target.exists():
            print(f"Downloading {spec['name']} -> {target} ...")
            urllib.request.urlretrieve(spec["url"], target)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if digest != spec["sha256"]:
            raise RuntimeError(
                f"SHA-256 mismatch for {target}: expected {spec['sha256']}, got {digest}"
            )
        manifest["models"][key] = {
            "name": spec["name"],
            "filename": spec["filename"],
            "environment": spec["environment"],
            "sha256": digest,
            "url": spec["url"],
            "bytes": target.stat().st_size,
        }
        print(f"Verified {key}: {target} ({digest[:12]}...)")
    manifest_file = dest_dir / "manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {manifest_file}")
    return manifest


if __name__ == "__main__":
    fetch_vision_models()
