"""Seeded geometric track stress. Ground truth comes from constructed paths."""
from __future__ import annotations

import json
import random
from collections import Counter

from pharos.vision_tracking import TrackingDetection, TrackingFrame, track_clip_detections


def _boxes(rng: random.Random, trajectories, times):
    annotated = []
    frames = []
    for index, t in enumerate(times):
        visible = []
        for label, points, size in trajectories:
            if points[index] is None:
                continue
            x, y = points[index]
            x += rng.uniform(-0.002, 0.002)
            y += rng.uniform(-0.002, 0.002)
            w, h = size
            visible.append((label, TrackingDetection(
                category="person", bbox=(x - w / 2, y - h / 2, x + w / 2, y + h / 2), confidence=0.9,
            )))
        rng.shuffle(visible)
        frames.append(TrackingFrame(timestamp_seconds=t, detections=[box for _, box in visible]))
        annotated.append([label for label, _ in visible])
    return annotated, frames


def _run(seed=81, trials=24):
    rng = random.Random(seed)
    tally: dict[str, Counter] = {
        "irregular_visible": Counter(), "similar_parallel": Counter(), "ambiguous_crossing": Counter(),
        "edge_replacement": Counter(),
    }

    def run(case, times, tracks, *, critical=None):
        labels, frames = _boxes(rng, tracks, times)
        result = track_clip_detections(frames)
        outputs = [{label: d for label, d in zip(labs, fr.detections, strict=True)}
                   for labs, fr in zip(labels, result.frames, strict=True)]
        tally[case]["clips"] += 1
        tally[case]["detections"] += sum(map(len, labels))
        if critical is None:
            for name, _, _ in tracks:
                ids = [frame[name].track_id for frame in outputs if name in frame]
                if ids and ids[0] is not None and len(set(ids)) == 1:
                    tally[case]["complete_correct_tracks"] += 1
                tally[case]["expected_tracks"] += 1
            return
        before, after = critical
        old = {row.track_id for row in outputs[before].values() if row.track_id}
        carried = sum(row.track_id in old for row in outputs[after].values())
        tally[case]["unsafe_carryovers"] += carried
        tally[case]["clips_without_carryover"] += int(not carried)
        tally[case]["abstained_at_boundary"] += sum(not row.track_id for row in outputs[after].values())

    for _ in range(trials):
        cadence = [0, 0.12, 0.63, 0.82, 1.4, 1.59]
        speed = rng.uniform(0.22, 0.29)
        run("irregular_visible", cadence, [("A", [(0.2 + speed * t, 0.5) for t in cadence], (0.16, 0.31))])
        separation = rng.uniform(0.16, 0.24)
        run("similar_parallel", cadence, [
            ("A", [(0.18 + speed * t, 0.5) for t in cadence], (0.14, 0.33)),
            ("B", [(0.18 + separation + speed * t, 0.53) for t in cadence], (0.14, 0.33)),
        ])
        width = rng.uniform(0.12, 0.18)
        left = [0.20, 0.32, 0.59, 0.69]
        run("ambiguous_crossing", [0, 0.28, 0.93, 1.32], [
            ("A", [(x, 0.5) for x in left], (width, 0.32)),
            ("B", [(0.99 - x, 0.52) for x in left], (width, 0.32)),
        ], critical=(1, 2))
        run("edge_replacement", [0, 0.32, 0.74], [
            ("A", [(0.055, 0.51), None, None], (0.094, 0.27)),
            ("B", [None, None, (0.058, 0.51)], (0.094, 0.27)),
        ], critical=(0, 2))
    return {"seed": seed, "trials_per_case": trials,
            "scope": "Synthetic box trajectories only; no detector or real-world identity ground truth.",
            "cases": {case: dict(counts) for case, counts in tally.items()}}


if __name__ == "__main__":
    print(json.dumps(_run(), indent=2))
