"""Seeded, independently generated occlusion and rapid-motion tracking comparison.

Compare to another working-tree version with --baseline-module /path/to/vision_tracking.py.
Annotations are virtual labels used only for grading, never supplied to the tracker.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import ModuleType

from pharos import vision_tracking


def _alternate(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("pharos_track_baseline", path)
    if spec is None or spec.loader is None:
        raise ValueError("A Python tracker module is required.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _clips(seed: int, trials: int):
    rng = random.Random(seed)
    for _ in range(trials):
        start_x = rng.uniform(0.16, 0.32)
        start_y = rng.uniform(0.23, 0.66)
        speed = rng.uniform(0.15, 0.19)
        acceleration = rng.uniform(0.9, 1.27)
        sign = rng.choice([-1, 1])
        initial = start_x if sign == 1 else 1 - start_x

        def point(elapsed, rate):
            return initial + sign * (speed * elapsed + rate * elapsed ** 2 / 2), start_y

        cadence = [0.0, 0.125, rng.uniform(0.240, 0.258), rng.uniform(0.51, 0.54)]
        yield ("compact_acceleration", cadence,
               {"visible": [point(t, acceleration) for t in cadence]}, rng.uniform(0.055, 0.068))

        step = rng.uniform(0.19, 0.22)
        cadence = [i * step for i in range(4)]
        path = [point(t, 0.9) for t in cadence]
        yield ("one_occluded_frame", cadence, {"visible": path[:2] + [None, path[3]]}, 0.14)
        yield ("stationary_during_detection_gap", cadence,
               {"visible": [(initial, start_y), (initial, start_y), None, (initial, start_y)]}, 0.14)
        yield ("wrong_return_during_detection_gap", cadence,
               {"departed": path[:2] + [None, None], "replacement": [None, None, None, path[1]]}, 0.14)


def _score(module: ModuleType, seed: int, trials: int) -> dict[str, dict]:
    rng = random.Random(seed + 1)
    counts = defaultdict(Counter)
    for case, times, paths, side in _clips(seed, trials):
        labels, frames = [], []
        for i, t in enumerate(times):
            rows = [(label, path[i]) for label, path in paths.items() if path[i] is not None]
            rng.shuffle(rows)
            boxes = []
            for _, (x, y) in rows:
                x += rng.uniform(-0.002, 0.002)
                y += rng.uniform(-0.002, 0.002)
                boxes.append(module.TrackingDetection(
                    category="person", bbox=(x - side / 2, y - side / 2, x + side / 2, y + side / 2),
                ))
            labels.append([label for label, _ in rows])
            frames.append(module.TrackingFrame(timestamp_seconds=t, detections=boxes))
        tracked = module.track_clip_detections(frames)
        seen = defaultdict(list)
        for names, frame in zip(labels, tracked.frames, strict=True):
            for label, hit in zip(names, frame.detections, strict=True):
                seen[label].append(hit.track_id)
        tally = counts[case]
        tally["clips"] += 1
        if "replacement" in seen:
            tally["false_id_reuses"] += int(seen["replacement"][0] in seen["departed"])
        else:
            continuity = seen["visible"]
            tally["correct_full_tracks"] += int(continuity[0] is not None and len(set(continuity)) == 1)
    return {key: dict(tally) for key, tally in counts.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-module", type=Path)
    parser.add_argument("--trials", type=int, default=100)
    parser.add_argument("--seed", type=int, default=51671)
    args = parser.parse_args()
    result = {
        "source": "Generated normalized detection boxes from known paths with seeded detection jitter, "
        "random left/right travel, variable cadence and dropout. Not a camera or jobsite benchmark.",
        "seed": args.seed,
        "trials_per_case": args.trials,
        "current": _score(vision_tracking, args.seed, args.trials),
    }
    if args.baseline_module:
        result["baseline"] = _score(_alternate(args.baseline_module), args.seed, args.trials)
    print(json.dumps(result, indent=2))
