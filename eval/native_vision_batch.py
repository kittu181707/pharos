"""Compare identical 16-frame outputs with two vision workers versus one."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import statistics
import time
from pathlib import Path

from PIL import Image

from pharos.local_vision import analyze_local_vision_batch


def frames_from(fixture: bytes) -> list[bytes]:
    frames = []
    with Image.open(io.BytesIO(fixture), formats=("JPEG", "PNG")) as raw:
        photo = raw.convert("RGB")
        photo.thumbnail((704, 448))
        for x in range(16):
            frame = Image.new("RGB", (704, 448), "black")
            frame.paste(photo, (x, (448 - photo.height) // 2))
            target = io.BytesIO()
            frame.save(target, "JPEG", quality=88)
            frames.append(target.getvalue())
    return frames


def run(path: Path) -> dict:
    fixture = path.read_bytes()
    frames = frames_from(fixture)
    values = {8: [], 16: []}
    first = None
    for size in (8, 16, 16, 8, 8, 16):
        start = time.monotonic()
        result = [
            row
            for offset in range(0, len(frames), size)
            for row in analyze_local_vision_batch(frames[offset:offset + size])
        ]
        elapsed = round(time.monotonic() - start, 3)
        if not all(row["poses"] for row in result):
            raise RuntimeError("Run needs both pinned vision models and a visible full-body fixture.")
        if first is not None and result != first:
            raise RuntimeError("Vision evidence was not identical across batching strategies.")
        first = result
        values[size].append(elapsed)
    return {
        "scope": "Vision worker only; one controlled profile, not total clip latency or production capacity.",
        "fixture_sha256": hashlib.sha256(fixture).hexdigest(),
        "sampled_frames_per_run": len(frames),
        "evidence_identical": True,
        "profiles": [
            {"frames_per_worker": size, "run_seconds": durations, "median_sec": statistics.median(durations)}
            for size, durations in values.items()
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.fixture), indent=2))


if __name__ == "__main__":
    main()
