"""Optional, offline CPU object and body landmarks from operator-pinned models."""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import stat
import struct
import subprocess
import sys
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import Any

MAX_FRAMES = 16
MAX_IMAGE_BYTES = 6 * 1024 * 1024
MAX_BATCH_BYTES = 12 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_EDGE = 10_000
INFERENCE_EDGE = 1024
MAX_OBJECTS = 20
MAX_POSES = 2
MIN_TORSO_VISIBILITY = 0.5
# Conservative review cutoffs, not calibrated detection/pose guarantees.
_OBJECT_INPUT_EDGE = 320
_MIN_OBJECT_MODEL_PIXELS = 32
_MIN_TORSO_IMAGE_PIXELS = 16
_MIN_TORSO_SPAN_RATIO = 0.15
_BOX_MARGIN = 0.04
_POSE_ASSIGNMENT_TIE = 0.035
MIN_OBJECT_SCORE = 0.35
MAX_MODEL_BYTES = 16 * 1024 * 1024
WORKER_TIMEOUT_SECONDS = 18
_MAX_WORKER_OUTPUT = 512 * 1024
_MAX_ADDRESS_SPACE = 4 * 1024 * 1024 * 1024
_MEDIAPIPE_VERSION = "0.10.32"
_VISION_INSTALL_HINT = 'python -m pip install ".[vision]"'
_HEADER = struct.Struct("!BB")
_LENGTH = struct.Struct("!I")
_FORMATS = ("JPEG", "PNG", "WEBP")

# MediaPipe's face-region landmarks 0-10 are deliberately not returned.
BODY_JOINTS = (
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow", "left_wrist", "right_wrist",
    "left_pinky", "right_pinky", "left_index", "right_index", "left_thumb", "right_thumb",
    "left_hip", "right_hip", "left_knee", "right_knee", "left_ankle", "right_ankle",
    "left_heel", "right_heel", "left_foot_index", "right_foot_index",
)


@dataclass(frozen=True)
class _Model:
    key: str
    environment: str
    name: str
    sha256: str
    url: str


OBJECT_MODEL = _Model(
    "object_detection", "PHAROS_LOCAL_OBJECT_MODEL", "efficientdet-lite0-int8-v1",
    "0720bf247bd76e6594ea28fa9c6f7c5242be774818997dbbeffc4da460c723bb",
    "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/int8/1/efficientdet_lite0.tflite",
)
POSE_MODEL = _Model(
    "body_pose", "PHAROS_LOCAL_POSE_MODEL", "pose-landmarker-lite-float16-v1",
    "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
    "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
)
_MODELS = (OBJECT_MODEL, POSE_MODEL)


def _engine(model: _Model, status: str, *, reason: str | None = None, verified: bool = False) -> dict[str, Any]:
    return {
        "engine": "mediapipe_tasks_cpu", "model": model.name, "status": status,
        "runtime_version": _MEDIAPIPE_VERSION if verified else None,
        "model_sha256": model.sha256 if verified else None,
        "reason": reason,
        **({"install_hint": _VISION_INSTALL_HINT} if status == "unavailable" else {}),
    }


def _empty(flags: int, *, status: str = "not_configured", reason: str | None = None) -> dict[str, Any]:
    return {
        "image": None, "objects": [], "poses": [], "withheld_objects": 0, "withheld_poses": 0,
        "engines": {
            model.key: _engine(
                model, status if flags & (1 << i) else "not_requested",
                reason=reason if flags & (1 << i) else None,
            )
            for i, model in enumerate(_MODELS)
        },
        "limitations": [
            "Model detections are review leads, not exhaustive findings or safety clearances.",
            "Body joints do not identify people; face-region landmarks are omitted.",
            "Small object boxes and weak or ambiguous poses are withheld; their absence is not negative evidence.",
            "When both models run, each published pose needs a distinct person box with consistent torso coverage.",
        ],
    }


def analyze_local_vision(
    image_bytes: bytes, *, detect_objects: bool = True, estimate_pose: bool = True,
) -> dict[str, Any]:
    """Analyze one bounded image without a service or runtime download."""
    return analyze_local_vision_batch(
        [image_bytes], detect_objects=detect_objects, estimate_pose=estimate_pose,
    )[0]


def analyze_local_vision_batch(
    images: list[bytes], *, detect_objects: bool = True, estimate_pose: bool = True,
) -> list[dict[str, Any]]:
    """Return one result per supplied frame, initialized once and deadline-bounded."""
    if not 1 <= len(images) <= MAX_FRAMES:
        raise ValueError(f"Supply one to {MAX_FRAMES} images per local vision batch.")
    if any(not isinstance(frame, bytes) or not 0 < len(frame) <= MAX_IMAGE_BYTES for frame in images):
        raise ValueError("Each local vision frame must be nonempty bytes within the image limit.")
    if sum(map(len, images)) > MAX_BATCH_BYTES:
        raise ValueError("Local vision batch exceeds the total image-byte budget.")
    flags = int(detect_objects) | (int(estimate_pose) << 1)
    if not any(flags & (1 << i) and os.environ.get(model.environment) for i, model in enumerate(_MODELS)):
        return [_empty(flags) for _ in images]
    payload = b"".join([_HEADER.pack(flags, len(images)), *(
        blob for frame in images for blob in (_LENGTH.pack(len(frame)), frame)
    )])
    try:
        with tempfile.TemporaryDirectory(prefix="pharos-vision-") as cache, tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            allowed = {"LANG", "LC_ALL", "LC_CTYPE", OBJECT_MODEL.environment, POSE_MODEL.environment}
            env = {key: os.environ[key] for key in allowed if key in os.environ}
            env.update(
                HOME=cache, TMPDIR=cache, XDG_CACHE_HOME=cache, MPLCONFIGDIR=cache,
                OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", NUMEXPR_NUM_THREADS="1",
            )
            completed = subprocess.run(
                [sys.executable, "-I", str(Path(__file__).resolve()), "--worker"], input=payload,
                cwd=cache, stdout=stdout, stderr=stderr, env=env, timeout=WORKER_TIMEOUT_SECONDS, check=False,
            )
            if completed.returncode:
                raise ValueError("worker terminated")
            stdout.seek(0)
            reply = stdout.read(_MAX_WORKER_OUTPUT + 1)
            if len(reply) > _MAX_WORKER_OUTPUT:
                raise ValueError("worker output too large")
            result = json.loads(reply)
            if not isinstance(result, list) or len(result) != len(images):
                raise ValueError("worker returned an unexpected frame count")
            return result
    except subprocess.TimeoutExpired:
        return [_empty(flags, status="timeout", reason="Local vision exceeded its total worker deadline.") for _ in images]
    except (OSError, ValueError):
        return [_empty(flags, status="error", reason="Local vision worker did not return a valid result.") for _ in images]


def _model_bytes(model: _Model) -> bytes:
    path = Path(os.environ[model.environment])
    if not path.is_absolute():
        raise ValueError("Operator model path must be absolute.")
    # Nonblocking open avoids accepting an operator-mistyped FIFO. Read and
    # hash the same descriptor; pass those exact bytes to MediaPipe.
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_MODEL_BYTES:
            raise ValueError("Expected a size-bounded regular model file.")
        data = handle.read(MAX_MODEL_BYTES + 1)
    if len(data) > MAX_MODEL_BYTES or hashlib.sha256(data).hexdigest() != model.sha256:
        raise ValueError("Model does not match the publisher byte pin.")
    return data


def _read_frame(raw: bytes):
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(raw), formats=_FORMATS) as src:
            width, height = src.size
            if (min(width, height) < 1 or max(width, height) > MAX_IMAGE_EDGE
                    or width * height > MAX_IMAGE_PIXELS or getattr(src, "n_frames", 1) != 1):
                return None
            oriented = ImageOps.exif_transpose(src)
            image = oriented.convert("RGB")
            metadata = {"width": image.width, "height": image.height, "coordinate_space": "exif_oriented_normalized_xy"}
            image.thumbnail((INFERENCE_EDGE, INFERENCE_EDGE))
            return image, metadata
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def _unit(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 6)


def _probability(value: Any) -> float | None:
    return _unit(value) if isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= 1 else None


def _objects(output: Any, width: int, height: int) -> list[dict[str, Any]]:
    records = []
    for item in output.detections[:MAX_OBJECTS]:
        if not item.categories:
            continue
        main = item.categories[0]
        score = _probability(main.score)
        label = main.category_name
        if score is None or score < MIN_OBJECT_SCORE or not isinstance(label, str) or not label.strip():
            continue
        box = item.bounding_box
        valid = (box.origin_x, box.origin_y, box.width, box.height)
        if not all(math.isfinite(value) for value in valid):
            continue
        x_min, y_min = _unit(box.origin_x / width), _unit(box.origin_y / height)
        x_max, y_max = _unit((box.origin_x + box.width) / width), _unit((box.origin_y + box.height) / height)
        if x_max <= x_min or y_max <= y_min:
            continue
        records.append({
            "label": label[:80], "score": score,
            "bbox": {"x_min": x_min, "y_min": y_min, "x_max": x_max, "y_max": y_max},
        })
    return records


def _poses(output: Any) -> list[dict[str, Any]]:
    records = []
    for pose in output.pose_landmarks[:MAX_POSES]:
        landmarks = []
        for name, joint in zip(BODY_JOINTS, pose[11:33]):
            if not (math.isfinite(joint.x) and math.isfinite(joint.y)):
                continue
            in_frame = 0 <= joint.x <= 1 and 0 <= joint.y <= 1
            landmarks.append({
                "joint": name, "x": _unit(joint.x) if in_frame else None, "y": _unit(joint.y) if in_frame else None,
                "in_frame": in_frame, "visibility": _probability(joint.visibility), "presence": _probability(joint.presence),
            })
        if landmarks:
            records.append({"landmarks": landmarks})
    return records


_TORSO = {"left_shoulder", "right_shoulder", "left_hip", "right_hip"}


def _hold_small_objects(result: dict[str, Any], width: int, height: int) -> None:
    # Approximate shorter side after aspect-preserving resize to detector scale.
    # A large raw-image crop or a high model score cannot make tiny support reliable.
    scale = _OBJECT_INPUT_EDGE / max(width, height)
    accepted = []
    for item in result["objects"]:
        box = item["bbox"]
        short = min((box["x_max"] - box["x_min"]) * width, (box["y_max"] - box["y_min"]) * height) * scale
        if short >= _MIN_OBJECT_MODEL_PIXELS:
            accepted.append(item)
    result["withheld_objects"] = len(result["objects"]) - len(accepted)
    result["objects"] = accepted


def _midpoint(points: list[tuple[float, float]]) -> tuple[float, float]:
    return sum(x for x, _ in points) / len(points), sum(y for _, y in points) / len(points)


def _torso_anchors(pose: dict[str, Any], image: dict[str, Any]) -> list[tuple[float, float]]:
    anchors = {
        point["joint"]: (point["x"], point["y"])
        for point in pose["landmarks"]
        if point["joint"] in _TORSO and point["in_frame"]
        and (point.get("visibility") or 0) >= MIN_TORSO_VISIBILITY
        and (point.get("presence") or 0) >= MIN_TORSO_VISIBILITY
    }
    if len(anchors) < 3:
        return []
    width, height = image["width"], image["height"]
    tiers = [
        [(x * width, y * height) for joint, (x, y) in anchors.items() if joint.endswith(tier)]
        for tier in ("shoulder", "hip")
    ]
    torso = math.dist(*(_midpoint(points) for points in tiers))
    # Use rotation-invariant distances. A collapsed torso with confidence
    # from the model can still be a hallucination under occlusion.
    wide = max(math.dist(*points) for points in tiers if len(points) == 2)
    scale = min(1, INFERENCE_EDGE / max(width, height))
    if torso * scale < _MIN_TORSO_IMAGE_PIXELS or wide < torso * _MIN_TORSO_SPAN_RATIO:
        return []
    return list(anchors.values())


def _box_cost(anchors: list[tuple[float, float]], box: dict[str, float]) -> float | None:
    width = box["x_max"] - box["x_min"]
    height = box["y_max"] - box["y_min"]
    if not anchors or width <= 0 or height <= 0:
        return None
    inside = sum(box["x_min"] <= x <= box["x_max"] and box["y_min"] <= y <= box["y_max"] for x, y in anchors)
    if inside < 3 or not all(
        box["x_min"] - _BOX_MARGIN * width <= x <= box["x_max"] + _BOX_MARGIN * width
        and box["y_min"] - _BOX_MARGIN * height <= y <= box["y_max"] + _BOX_MARGIN * height
        for x, y in anchors
    ):
        return None
    x, y = _midpoint(anchors)
    return math.hypot((x - box["x_min"]) / width - 0.5, (y - box["y_min"]) / height - 0.5)


def _corroborate_poses(result: dict[str, Any]) -> None:
    if not result["poses"]:
        return
    poses = result["poses"]
    anchors = [_torso_anchors(pose, result["image"]) for pose in poses]
    accepted = []
    if result["engines"][OBJECT_MODEL.key]["status"] != "ok":
        accepted = [{**pose, "corroboration": "not_checked"} for pose, points in zip(poses, anchors) if points]
    else:
        boxes = {
            i: item["bbox"] for i, item in enumerate(result["objects"]) if item["label"].casefold() == "person"
        }
        costs = [
            {idx: cost for idx, box in boxes.items() if (cost := _box_cost(points, box)) is not None}
            for points in anchors
        ]
        # At most two poses and 20 boxes. Maximize matched pairs first,
        # then prefer closer placement. Abstain for near-tied assignments
        # rather than breaking ties by model output order.
        feasible = []
        for links in product(*([None, *edges] for edges in costs)):
            selected = [idx for idx in links if idx is not None]
            if len(selected) == len(set(selected)):
                cost = sum(costs[i][idx] for i, idx in enumerate(links) if idx is not None)
                feasible.append((len(selected), cost, links))
        most = max(count for count, _, _ in feasible)
        best = min(cost for count, cost, _ in feasible if count == most)
        near = [links for count, cost, links in feasible if count == most and cost <= best + _POSE_ASSIGNMENT_TIE]
        for i, pose in enumerate(poses):
            matches = {links[i] for links in near}
            if len(matches) == 1 and None not in matches:
                accepted.append({
                    **pose, "corroboration": "object_detector_person_box",
                    "object_box_index": next(iter(matches)),
                })
    result["withheld_poses"] = len(poses) - len(accepted)
    result["poses"] = accepted


def _run_frames(frames: list[bytes], flags: int) -> list[dict[str, Any]]:
    statuses = _empty(flags)["engines"]
    models = {}
    for i, model in enumerate(_MODELS):
        if not (flags & (1 << i) and os.environ.get(model.environment)):
            continue
        try:
            models[model.key] = _model_bytes(model)
        except (OSError, ValueError):
            statuses[model.key] = _engine(model, "unavailable", reason="Local model is unreadable or does not match its pinned bytes.")
    active: dict[str, Callable[..., Any]] = {}

    with ExitStack() as resources:
        if models:
            try:
                import mediapipe as mp
                import numpy as np

                if mp.__version__ != _MEDIAPIPE_VERSION:
                    raise ImportError("runtime version does not match the pin")
            except (ImportError, OSError):
                for model in _MODELS:
                    if model.key in models:
                        statuses[model.key] = _engine(
                            model, "unavailable", reason=f"Optional MediaPipe {_MEDIAPIPE_VERSION} CPU runtime is unavailable.",
                        )
                models.clear()

        for model in _MODELS:
            if model.key not in models:
                continue
            try:
                base = mp.tasks.BaseOptions(model_asset_buffer=models[model.key], delegate=mp.tasks.BaseOptions.Delegate.CPU)
                if model == OBJECT_MODEL:
                    detector = resources.enter_context(mp.tasks.vision.ObjectDetector.create_from_options(
                        mp.tasks.vision.ObjectDetectorOptions(base_options=base, max_results=MAX_OBJECTS, score_threshold=MIN_OBJECT_SCORE),
                    ))
                    active[model.key] = detector.detect
                else:
                    landmarker = resources.enter_context(mp.tasks.vision.PoseLandmarker.create_from_options(
                        mp.tasks.vision.PoseLandmarkerOptions(base_options=base, num_poses=MAX_POSES),
                    ))
                    active[model.key] = landmarker.detect
                statuses[model.key] = _engine(model, "ok", verified=True)
            except (OSError, RuntimeError, ValueError):
                statuses[model.key] = _engine(model, "error", reason="Local pinned model could not initialize.", verified=True)

        results = []
        for raw in frames:
            result = _empty(flags)
            result["engines"] = statuses.copy()
            if active:
                parsed = _read_frame(raw)
                if parsed is None:
                    for model in _MODELS:
                        if model.key in active:
                            result["engines"][model.key] = _engine(
                                model, "invalid_image", reason="Malformed, animated, oversized or unsupported image.", verified=True,
                            )
                else:
                    image, result["image"] = parsed
                    vision_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image))
                    for model in _MODELS:
                        if model.key not in active:
                            continue
                        try:
                            predicted = active[model.key](vision_image)
                            if model == OBJECT_MODEL:
                                result["objects"] = _objects(predicted, image.width, image.height)
                                _hold_small_objects(result, image.width, image.height)
                            else:
                                result["poses"] = _poses(predicted)
                        except (OSError, RuntimeError, ValueError):
                            result["engines"][model.key] = _engine(
                                model, "error", reason="Pinned local model could not process the image.", verified=True,
                            )
            _corroborate_poses(result)
            results.append(result)
    return results


def _limit_worker() -> None:
    try:
        import resource
    except ImportError as exc:  # No silently unconstrained worker.
        raise RuntimeError("Local vision requires OS resource limits.") from exc
    for role, cap in (
        (resource.RLIMIT_CPU, WORKER_TIMEOUT_SECONDS),
        (resource.RLIMIT_AS, _MAX_ADDRESS_SPACE),
        (resource.RLIMIT_FSIZE, _MAX_WORKER_OUTPUT),
    ):
        hard = resource.getrlimit(role)[1]
        applied = cap if hard == resource.RLIM_INFINITY else min(hard, cap)
        resource.setrlimit(role, (applied, applied))


def _worker() -> int:
    _limit_worker()
    stream = sys.stdin.buffer
    flags, count = _HEADER.unpack(stream.read(_HEADER.size))
    if flags not in {1, 2, 3} or not 1 <= count <= MAX_FRAMES:
        return 2
    total = 0
    frames = []
    for _ in range(count):
        (size,) = _LENGTH.unpack(stream.read(_LENGTH.size))
        total += size
        if not 0 < size <= MAX_IMAGE_BYTES or total > MAX_BATCH_BYTES:
            return 2
        frame = stream.read(size)
        if len(frame) != size:
            return 2
        frames.append(frame)
    if stream.read(1):
        return 2
    sys.stdout.write(json.dumps(_run_frames(frames, flags), allow_nan=False, separators=(",", ":")))
    return 0


if __name__ == "__main__" and sys.argv[1:] == ["--worker"]:
    raise SystemExit(_worker())
