"""Conservative clip-local geometry tracks for already detected objects or people."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import hypot, isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

MAX_TRACKING_FRAMES = 240
MAX_TRACKING_DETECTIONS_PER_FRAME = 96
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False, strict=True)]
BoundingBox = tuple[Coordinate, Coordinate, Coordinate, Coordinate]
Association = Literal["new_track", "continued", "ambiguous", "timestamp_unavailable"]
Timestamp = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]


class TrackingDetection(BaseModel, extra="forbid"):
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    bbox: BoundingBox
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def positive_area(self):
        left, top, right, bottom = self.bbox
        if right - left < 1e-8 or bottom - top < 1e-8:
            raise ValueError("Use a nondegenerate normalized xyxy box.")
        return self


class TrackingFrame(BaseModel, extra="forbid"):
    timestamp_seconds: Timestamp | None = None
    detections: list[TrackingDetection] = Field(max_length=MAX_TRACKING_DETECTIONS_PER_FRAME)


class TrackedDetection(TrackingDetection):
    track_id: str | None = None
    association: Association


class TrackedFrame(BaseModel):
    frame_index: int
    timestamp_seconds: float | None
    detections: list[TrackedDetection]


class ClipTrackingResult(BaseModel):
    frames: list[TrackedFrame]
    track_count: int
    policy: Literal["anonymous_clip_local_geometry_v1"] = "anonymous_clip_local_geometry_v1"
    limitations: list[str] = Field(default_factory=lambda: [
        "Track IDs are anonymous and local to this clip only. They are not person or object identity.",
        "Uses category, normalized boxes and observed motion only. No face, pose, appearance, device or cross-clip matching.",
        "Detectable ambiguous overlaps and crossings are withheld. Unavailable or non-increasing timestamps reset continuity.",
        "Only provided detections are tracked. The tracker does not recover unseen objects or establish what happened between frames.",
        "Short gaps can continue under consistent motion. Unexpected returns or contested occlusions can start a new anonymous track.",
    ])


@dataclass(slots=True)
class _Track:
    track_id: str
    category: str
    box: BoundingBox
    timestamp: float
    frame: int
    previous_box: BoundingBox | None = None
    previous_timestamp: float | None = None
    earlier_box: BoundingBox | None = None
    earlier_timestamp: float | None = None

    def projected_box(self, now: float, *, accelerate: bool = False) -> BoundingBox:
        if self.previous_box is None or self.previous_timestamp is None:
            return self.box
        old_x, old_y = _center(self.previous_box)
        x, y = _center(self.box)
        vx, vy = x - old_x, y - old_y
        # Estimate with elapsed time, not frame count. Ignore small box jitter
        # and cap normalized displacement before association is attempted.
        if hypot(vx, vy) <= max(0.006, 0.05 * _diagonal(self.box)):
            return self.box
        interval = self.timestamp - self.previous_timestamp
        elapsed = now - self.timestamp
        horizon = elapsed / interval
        cap = 0.25
        current_size = hypot(vx, vy)
        bounded_horizon = min(horizon, 0.36 / current_size)
        dx, dy = vx * bounded_horizon, vy * bounded_horizon
        if accelerate and self.earlier_box is not None and self.earlier_timestamp is not None:
            prior_interval = self.previous_timestamp - self.earlier_timestamp
            if 0.5 <= interval / prior_interval <= 2.0 and horizon <= 2.5 and elapsed <= 0.8:
                earlier_x, earlier_y = _center(self.earlier_box)
                previous_vx = (old_x - earlier_x) * interval / prior_interval
                previous_vy = (old_y - earlier_y) * interval / prior_interval
                prior_size = hypot(previous_vx, previous_vy)
                cosine = (vx * previous_vx + vy * previous_vy) / max(1e-8, current_size * prior_size)
                # Use only a sustained, roughly straight speed increase. Do not
                # extrapolate braking or sharp turns using noisy detector boxes.
                if cosine >= 0.9 and max(0.008, 0.45 * current_size) <= prior_size <= 0.86 * current_size:
                    factor = horizon * (1 + horizon) / (1 + prior_interval / interval)
                    correction_x = (vx - previous_vx) * factor
                    correction_y = (vy - previous_vy) * factor
                    correction = hypot(correction_x, correction_y)
                    weight = min(1.0, min(0.11, 0.65 * hypot(dx, dy)) / max(1e-8, correction))
                    dx += weight * correction_x
                    dy += weight * correction_y
                    cap = 0.36
        displacement = hypot(dx, dy)
        if displacement > cap:
            dx, dy = dx * cap / displacement, dy * cap / displacement
        return self.box[0] + dx, self.box[1] + dy, self.box[2] + dx, self.box[3] + dy


def _center(box: BoundingBox) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _area(box: BoundingBox) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _diagonal(box: BoundingBox) -> float:
    return hypot(box[2] - box[0], box[3] - box[1])


def _iou(first: BoundingBox, second: BoundingBox) -> float:
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    overlap = width * height
    return overlap / (_area(first) + _area(second) - overlap) if overlap else 0.0


def _similarity(box: BoundingBox, current: BoundingBox) -> float | None:
    if min(_area(box), _area(current)) / max(_area(box), _area(current)) < 0.25:
        return None
    first_x, first_y = _center(box)
    next_x, next_y = _center(current)
    distance = hypot(first_x - next_x, first_y - next_y)
    radius = max(0.018, min(0.24, 0.8 * (_diagonal(box) + _diagonal(current)) / 2))
    overlap = _iou(box, current)
    if overlap < 0.08 and distance > radius:
        return None
    alignment = max(0.0, 1.0 - distance / radius)
    return 0.6 * overlap + 0.4 * alignment


def _score(
    track: _Track, current: BoundingBox, projected: BoundingBox, accelerated: BoundingBox, *, missed: bool,
) -> float | None:
    predicted = _similarity(projected, current)
    last = _similarity(track.box, current)
    if missed:
        x, y = _center(track.box)
        px, py = _center(projected)
        nx, ny = _center(current)
        dx, dy = px - x, py - y
        displacement = hypot(dx, dy)
        # A coherent moving track must not attach to a stationary replacement
        # left at its old position across a missed frame. Keep ordinary jitter
        # tolerance for stationary tracks; missing frames are never invented.
        if displacement > max(0.03, 0.38 * _diagonal(track.box)):
            if (nx - x) * dx + (ny - y) * dy < 0.3 * displacement ** 2:
                return None
            last = None
    accelerated_score = _similarity(accelerated, current) if accelerated != projected else None
    # The alternative may rescue a clear continuation, but it must not
    # overpower a near-perfect constant-velocity association.
    scores = [
        value * weight for value, weight in (
            (last, 0.9), (predicted, 1.0), (accelerated_score, 0.92),
        ) if value is not None
    ]
    return max(scores, default=None)


def _near_boundary(box: BoundingBox) -> bool:
    return min(box[0], box[1], 1 - box[2], 1 - box[3]) <= 0.015


def _paths_converge(a: _Track, new_a: BoundingBox, b: _Track, new_b: BoundingBox, now: float) -> bool:
    """Compare inferred segments only where their sampled time windows overlap."""
    overlap_start = max(a.timestamp, b.timestamp)

    def endpoints(track: _Track, new_box: BoundingBox) -> tuple[tuple[float, float], tuple[float, float]]:
        x, y = _center(track.box)
        nx, ny = _center(new_box)
        fraction = (overlap_start - track.timestamp) / (now - track.timestamp)
        return (x + fraction * (nx - x), y + fraction * (ny - y)), (nx, ny)

    start_a, end_a = endpoints(a, new_a)
    start_b, end_b = endpoints(b, new_b)
    x, y = start_a[0] - start_b[0], start_a[1] - start_b[1]
    dx, dy = end_a[0] - end_b[0] - x, end_a[1] - end_b[1] - y
    velocity_sq = dx * dx + dy * dy
    t = max(0.0, min(1.0, -(x * dx + y * dy) / velocity_sq)) if velocity_sq else 0.0
    threshold = max(0.012, 0.32 * min(map(_diagonal, (a.box, new_a, b.box, new_b))))
    return hypot(x + t * dx, y + t * dy) <= threshold


def track_clip_detections(
    frames: list[TrackingFrame], *, max_gap_frames: int = 1, max_gap_seconds: float = 2.0,
) -> ClipTrackingResult:
    """Associate bounded normalized detections without extrapolating anonymous identity."""
    if len(frames) > MAX_TRACKING_FRAMES:
        raise ValueError("Too many clip frames for one tracking pass.")
    if type(max_gap_frames) is not int or not 0 <= max_gap_frames <= 3:
        raise ValueError("max_gap_frames must be an integer between 0 and 3.")
    if isinstance(max_gap_seconds, bool) or not isfinite(max_gap_seconds) or not 0 < max_gap_seconds <= 10:
        raise ValueError("max_gap_seconds must be finite and in (0, 10].")
    results = []
    active: dict[str, _Track] = {}
    previous_timed_frame: float | None = None
    next_id = 0

    for frame_no, frame in enumerate(frames):
        now = frame.timestamp_seconds
        observed = frame.detections
        if now is None or (previous_timed_frame is not None and now <= previous_timed_frame):
            active.clear()
            results.append(TrackedFrame(
                frame_index=frame_no, timestamp_seconds=now,
                detections=[TrackedDetection(**d.model_dump(), association="timestamp_unavailable") for d in observed],
            ))
            continue
        previous_timed_frame = now
        active = {key: track for key, track in active.items()
                  if frame_no - track.frame - 1 <= max_gap_frames and now - track.timestamp <= max_gap_seconds
                  and (frame_no == track.frame + 1 or not _near_boundary(track.box))}
        projected_by_track: dict[str, tuple[BoundingBox, BoundingBox]] = {}
        active_by_category: dict[str, list[_Track]] = defaultdict(list)
        for track_id, track in active.items():
            active_by_category[track.category].append(track)
            projected_by_track[track_id] = track.projected_box(now), track.projected_box(now, accelerate=True)
        by_detection: dict[int, list[tuple[float, str]]] = defaultdict(list)
        by_track: dict[str, list[tuple[float, int]]] = defaultdict(list)
        category_groups: dict[str, list[int]] = defaultdict(list)
        ambiguous: set[int] = set()
        retire: set[str] = set()
        for index, detection in enumerate(observed):
            category = detection.category.casefold()
            category_groups[category].append(index)
            boundary = _near_boundary(detection.bbox)
            for track in active_by_category[category]:
                missed = frame_no > track.frame + 1
                if missed and boundary:
                    continue
                score = _score(track, detection.bbox, *projected_by_track[track.track_id], missed=missed)
                if score is not None and score >= 0.12:
                    by_detection[index].append((score, track.track_id))
                    by_track[track.track_id].append((score, index))

        for group in category_groups.values():
            for offset, left in enumerate(group):
                for right in group[offset + 1:]:
                    if _iou(observed[left].bbox, observed[right].bbox) >= 0.45:
                        ambiguous.update((left, right))
        for candidates in (*by_detection.values(), *by_track.values()):
            candidates.sort(key=lambda pair: (-pair[0], pair[1]))
        assignments = {}
        for index, candidates in by_detection.items():
            score, track_id = candidates[0]
            reverse = by_track[track_id]
            if (reverse[0][1] != index
                    or (len(candidates) > 1 and score - candidates[1][0] <= 0.12)
                    or (len(reverse) > 1 and score - reverse[1][0] <= 0.12)):
                ambiguous.add(index)
            else:
                assignments[index] = track_id

        # Even when motion makes both best candidates look decisive, two center
        # paths that meet during the same sampled interval must break continuity.
        for group in category_groups.values():
            assigned = [index for index in group if index in assignments]
            for offset, left in enumerate(assigned):
                for right in assigned[offset + 1:]:
                    first, second = active[assignments[left]], active[assignments[right]]
                    if (_paths_converge(first, observed[left].bbox, second, observed[right].bbox, now)
                            or (first.previous_box is not None and second.previous_box is not None
                                and _paths_converge(first, projected_by_track[first.track_id][0],
                                                    second, projected_by_track[second.track_id][0], now))):
                        # Prior approach can imply a crossing even when nearest
                        # observed endpoints would seem like the movers bounced.
                        ambiguous.update((left, right))

        # Quarantine every connected candidate in a contested component rather
        # than let one branch escape with an apparently precise anonymous ID.
        pending = list(ambiguous)
        while pending:
            index = pending.pop()
            for _, track_id in by_detection.get(index, ()):
                if track_id in retire:
                    continue
                retire.add(track_id)
                for _, related in by_track[track_id]:
                    if related not in ambiguous:
                        ambiguous.add(related)
                        pending.append(related)
        for track_id in retire:
            active.pop(track_id)

        output: dict[int, TrackedDetection] = {}
        ordered = sorted(range(len(observed)),
                         key=lambda i: (observed[i].category.casefold(), observed[i].bbox, i))
        for index in ordered:
            detection = observed[index]
            if index in ambiguous:
                output[index] = TrackedDetection(**detection.model_dump(), association="ambiguous")
                continue
            if (track_id := assignments.get(index)) is not None:
                old = active[track_id]
                active[track_id] = _Track(
                    track_id, old.category, detection.bbox, now, frame_no, old.box, old.timestamp,
                    old.previous_box if frame_no == old.frame + 1 else None,
                    old.previous_timestamp if frame_no == old.frame + 1 else None,
                )
                output[index] = TrackedDetection(**detection.model_dump(), track_id=track_id, association="continued")
            else:
                next_id += 1
                track_id = f"track-{next_id:04d}"
                active[track_id] = _Track(track_id, detection.category.casefold(), detection.bbox, now, frame_no)
                output[index] = TrackedDetection(**detection.model_dump(), track_id=track_id, association="new_track")
        results.append(TrackedFrame(
            frame_index=frame_no, timestamp_seconds=now, detections=[output[i] for i in range(len(observed))],
        ))
    return ClipTrackingResult(frames=results, track_count=next_id)
