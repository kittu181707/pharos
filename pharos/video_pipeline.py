"""Offline video decoding, MediaPipe detection, clip tracking, and site procurement findings."""
from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import subprocess
import time
from collections import defaultdict
from math import isfinite
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, ValidationError

from . import local_vision, vision_tracking
from .errors import ErrorCode, PharosError
from .review import ReviewEnvelope
from .telemetry import RunMeta, measured

INSTALL_HINT = "uv sync --extra vision"

VISION_MODEL_MANIFEST: dict[str, dict[str, Any]] = {
    local_vision.OBJECT_MODEL.key: {
        "name": local_vision.OBJECT_MODEL.name,
        "environment": local_vision.OBJECT_MODEL.environment,
        "sha256": local_vision.OBJECT_MODEL.sha256,
        "url": local_vision.OBJECT_MODEL.url,
        "filename": "efficientdet_lite0.tflite",
    },
    local_vision.POSE_MODEL.key: {
        "name": local_vision.POSE_MODEL.name,
        "environment": local_vision.POSE_MODEL.environment,
        "sha256": local_vision.POSE_MODEL.sha256,
        "url": local_vision.POSE_MODEL.url,
        "filename": "pose_landmarker_lite.task",
    },
}

_LABEL_MAP = {
    "person": "person",
    "truck": "truck",
    "bus": "truck",
    "train": "equipment",
    "forklift": "forklift",
    "crane": "crane",
    "pallet": "pallet",
    "transformer": "equipment",
    "switchgear": "equipment",
    "generator": "equipment",
    "equipment": "equipment",
    "refrigerator": "equipment",
    "suitcase": "pallet",
}


def _format_ts(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    return f"{mins:02d}:{secs:02d}"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_model_manifest(manifest_path: str | Path | None = None) -> dict[str, Any]:
    """Verify configured MediaPipe model files against pinned SHA-256 checksums."""
    manifest = dict(VISION_MODEL_MANIFEST)
    if manifest_path is not None and Path(manifest_path).exists():
        loaded = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if isinstance(loaded, dict) and "models" in loaded:
            for key, entry in loaded["models"].items():
                if key in manifest and isinstance(entry, dict):
                    manifest[key] = {**manifest[key], **entry}

    verified: dict[str, dict[str, Any]] = {}
    all_ok = True
    for key, spec in manifest.items():
        env_name = spec["environment"]
        raw_path = os.environ.get(env_name)
        if not raw_path:
            verified[key] = {"status": "not_configured", "environment": env_name, "expected_sha256": spec["sha256"]}
            all_ok = False
            continue
        path = Path(raw_path)
        if not path.is_file():
            verified[key] = {"status": "missing_file", "path": str(path), "expected_sha256": spec["sha256"]}
            all_ok = False
            continue
        actual = _sha256_file(path)
        if actual != spec["sha256"]:
            verified[key] = {
                "status": "checksum_mismatch",
                "path": str(path),
                "expected_sha256": spec["sha256"],
                "actual_sha256": actual,
            }
            all_ok = False
            continue
        verified[key] = {"status": "verified", "path": str(path), "sha256": actual}
    return {"verified": all_ok, "models": verified}


class DecodedFrame(BaseModel):
    frame_index: int
    timestamp_seconds: float
    width: int
    height: int
    image_bytes: bytes = Field(exclude=True)


class DecodeResult(BaseModel):
    status: Literal["ok", "unavailable", "error"]
    backend: str | None = None
    install_hint: str | None = None
    message: str | None = None
    source_fps: float | None = None
    duration_seconds: float | None = None
    frames: list[DecodedFrame] = Field(default_factory=list)


class FrameDetectionResult(BaseModel):
    frame_index: int
    timestamp_seconds: float
    detections: list[dict[str, Any]] = Field(default_factory=list)
    poses: list[dict[str, Any]] = Field(default_factory=list)
    engines: dict[str, Any] = Field(default_factory=dict)


class DetectResult(BaseModel):
    status: Literal["ok", "not_configured", "checksum_error", "error"]
    message: str | None = None
    manifest_check: dict[str, Any] = Field(default_factory=dict)
    frames: list[FrameDetectionResult] = Field(default_factory=list)


class TrackEvidence(BaseModel):
    frame_index: int
    timestamp_seconds: float
    bbox: tuple[float, float, float, float]
    score: float | None = None


class VideoTrack(BaseModel):
    id: str
    label: str
    first_timestamp: float
    last_timestamp: float
    frame_count: int
    max_bbox: tuple[float, float, float, float]
    evidence: list[TrackEvidence] = Field(default_factory=list)


class LiftPlanEvidence(BaseModel, extra="forbid", str_strip_whitespace=True):
    track_id: str = Field(min_length=1)
    equipment_id: str = Field(min_length=1)
    equipment_id_source: str = Field(min_length=1)
    lift_plan_source: str = Field(min_length=1)
    confirmed_by: str = Field(min_length=1)
    planned_capacity_kg: float = Field(gt=0, allow_inf_nan=False)
    ready: Literal[True]


class SiteFinding(BaseModel):
    kind: Literal["presence_observation", "rigging_available", "proximity_cue", "cannot_confirm"]
    summary: str
    timestamps: list[str] = Field(default_factory=list)
    track_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, lt=0.9)
    needs_human: bool
    reason: str | None = None
    lift_plan_evidence: LiftPlanEvidence | None = None


class VideoPipelineResult(ReviewEnvelope):
    review_owner: ClassVar[str] = "site_engineer"

    meta: RunMeta | None = None
    status: Literal["ok", "unavailable", "not_configured", "checksum_error", "error"]
    confidence: float = Field(default=0.0, ge=0.0, lt=0.9)
    confidence_basis: str = "Lowest review-lead evidence score; zero when a finding cannot be confirmed."
    needs_human: list[str] = Field(default_factory=lambda: ["Review the original clip before acting on any result."])
    install_hint: str | None = None
    message: str | None = None
    decode_backend: str | None = None
    frame_count: int = 0
    elapsed_seconds: float = 0.0
    measured_fps: float = 0.0
    tracks: list[VideoTrack] = Field(default_factory=list)
    findings: list[SiteFinding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=lambda: [
        "Detections and clip-local tracks are review leads; never treat model boxes as final safety or delivery sign-off.",
        "Confidence is capped below 0.9. Review proximity cues and vehicle observations on site.",
    ])


def _import_optional(name: str) -> Any | None:
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def decode_video(path: str | Path, fps: float = 2.0) -> DecodeResult:
    """Decode MP4/MOV video into timestamped PNG frames via cv2 or imageio-ffmpeg."""
    if fps <= 0:
        return DecodeResult(status="error", message="fps must be positive.")
    video_path = Path(path)
    if not video_path.is_file():
        return DecodeResult(status="error", message=f"Video file not found: {video_path}")

    cv2 = _import_optional("cv2")
    if cv2 is not None:
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return DecodeResult(status="error", backend="cv2", message=f"Could not open video: {video_path}")
        try:
            src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            if src_fps <= 0:
                src_fps = 30.0
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            duration = (total_frames / src_fps) if total_frames > 0 else None
            step = max(1, int(round(src_fps / fps)))
            frames: list[DecodedFrame] = []
            raw_idx = 0
            while len(frames) < vision_tracking.MAX_TRACKING_FRAMES:
                ok, frame = cap.read()
                if not ok:
                    break
                if raw_idx % step == 0:
                    h, w = frame.shape[:2]
                    if max(h, w) > local_vision.INFERENCE_EDGE:
                        scale = local_vision.INFERENCE_EDGE / max(h, w)
                        frame = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))))
                        h, w = frame.shape[:2]
                    ok_enc, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
                    if ok_enc:
                        ts = round(raw_idx / src_fps, 4)
                        frames.append(
                            DecodedFrame(
                                frame_index=len(frames),
                                timestamp_seconds=ts,
                                width=int(w),
                                height=int(h),
                                image_bytes=bytes(buf),
                            )
                        )
                raw_idx += 1
            return DecodeResult(
                status="ok",
                backend="cv2",
                source_fps=src_fps,
                duration_seconds=duration,
                frames=frames,
            )
        finally:
            cap.release()

    imageio_ffmpeg = _import_optional("imageio_ffmpeg")
    if imageio_ffmpeg is not None:
        from PIL import Image

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        w, h = imageio_ffmpeg.read_frames(str(video_path)).__next__()["size"]
        cmd = [
            exe, "-i", str(video_path), "-vf", f"fps={fps}", "-f", "image2pipe", "-vcodec", "rawvideo", "-pix_fmt", "rgb24", "-"
        ]
        proc = subprocess.run(cmd, capture_output=True, check=False, timeout=60)
        if proc.returncode != 0:
            return DecodeResult(status="error", backend="imageio_ffmpeg", message="FFmpeg video decode failed.")
        frame_size = w * h * 3
        raw = proc.stdout
        frames = []
        idx = 0
        while (idx + 1) * frame_size <= len(raw) and len(frames) < vision_tracking.MAX_TRACKING_FRAMES:
            chunk = raw[idx * frame_size : (idx + 1) * frame_size]
            img = Image.frombytes("RGB", (w, h), chunk)
            out = io.BytesIO()
            img.save(out, format="PNG")
            frames.append(
                DecodedFrame(
                    frame_index=idx,
                    timestamp_seconds=round(idx / fps, 4),
                    width=int(w),
                    height=int(h),
                    image_bytes=out.getvalue(),
                )
            )
            idx += 1
        return DecodeResult(status="ok", backend="imageio_ffmpeg", source_fps=fps, frames=frames)

    return DecodeResult(
        status="unavailable",
        install_hint=INSTALL_HINT,
        message=f"Video decoding requires opencv-python-headless or imageio-ffmpeg. Install with: {INSTALL_HINT}",
    )


def _normalize_label(raw_label: str) -> str:
    cleaned = raw_label.strip().casefold()
    return _LABEL_MAP.get(cleaned, cleaned or "equipment")


def _run_mediapipe_direct(
    blobs: list[bytes],
    *,
    detect_objects: bool,
    estimate_pose: bool,
) -> list[dict[str, Any]]:
    """In-process MediaPipe Tasks fallback when local_vision's Unix resource worker is unavailable."""
    from contextlib import ExitStack

    import mediapipe as mp
    import numpy as np

    active: dict[str, Any] = {}
    statuses: dict[str, dict[str, Any]] = {}
    with ExitStack() as resources:
        for model, enabled in (
            (local_vision.OBJECT_MODEL, detect_objects),
            (local_vision.POSE_MODEL, estimate_pose),
        ):
            if not enabled or not os.environ.get(model.environment):
                statuses[model.key] = local_vision._engine(model, "not_requested")
                continue
            model_bytes = local_vision._model_bytes(model)
            base = mp.tasks.BaseOptions(
                model_asset_buffer=model_bytes,
                delegate=mp.tasks.BaseOptions.Delegate.CPU,
            )
            if model == local_vision.OBJECT_MODEL:
                det = resources.enter_context(
                    mp.tasks.vision.ObjectDetector.create_from_options(
                        mp.tasks.vision.ObjectDetectorOptions(
                            base_options=base,
                            max_results=local_vision.MAX_OBJECTS,
                            score_threshold=local_vision.MIN_OBJECT_SCORE,
                        )
                    )
                )
                active[model.key] = det.detect
            else:
                land = resources.enter_context(
                    mp.tasks.vision.PoseLandmarker.create_from_options(
                        mp.tasks.vision.PoseLandmarkerOptions(
                            base_options=base,
                            num_poses=local_vision.MAX_POSES,
                        )
                    )
                )
                active[model.key] = land.detect
            statuses[model.key] = {
                "engine": "mediapipe_tasks_cpu",
                "model": model.name,
                "status": "ok",
                "runtime_version": getattr(mp, "__version__", None),
                "model_sha256": model.sha256,
                "reason": None,
            }

        results: list[dict[str, Any]] = []
        flags = int(detect_objects) | (int(estimate_pose) << 1)
        for raw in blobs:
            res = local_vision._empty(flags)
            res["engines"] = dict(statuses)
            parsed = local_vision._read_frame(raw)
            if parsed is not None:
                image, res["image"] = parsed
                vision_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.asarray(image))
                if local_vision.OBJECT_MODEL.key in active:
                    predicted = active[local_vision.OBJECT_MODEL.key](vision_image)
                    res["objects"] = local_vision._objects(predicted, image.width, image.height)
                    local_vision._hold_small_objects(res, image.width, image.height)
                if local_vision.POSE_MODEL.key in active:
                    predicted_pose = active[local_vision.POSE_MODEL.key](vision_image)
                    res["poses"] = local_vision._poses(predicted_pose)
            local_vision._corroborate_poses(res)
            results.append(res)
        return results


def detect(
    frames: list[DecodedFrame],
    *,
    detect_objects: bool = True,
    estimate_pose: bool = True,
    manifest_path: str | Path | None = None,
) -> DetectResult:
    """Run MediaPipe Tasks ObjectDetector + PoseLandmarker via pharos/local_vision.py."""
    if not frames:
        return DetectResult(status="ok", frames=[])

    manifest_check = verify_model_manifest(manifest_path)
    statuses = {entry["status"] for entry in manifest_check["models"].values()}
    if "checksum_mismatch" in statuses:
        return DetectResult(
            status="checksum_error",
            message="Model file SHA-256 verification failed against manifest.",
            manifest_check=manifest_check,
        )
    if not any(s == "verified" for s in statuses):
        return DetectResult(
            status="not_configured",
            message="Set PHAROS_LOCAL_OBJECT_MODEL / PHAROS_LOCAL_POSE_MODEL to verified model files.",
            manifest_check=manifest_check,
        )

    out_frames: list[FrameDetectionResult] = []
    batches: list[list[DecodedFrame]] = []
    cur_batch: list[DecodedFrame] = []
    cur_bytes = 0
    for f in frames:
        b_len = len(f.image_bytes)
        if cur_batch and (len(cur_batch) >= local_vision.MAX_FRAMES or cur_bytes + b_len > local_vision.MAX_BATCH_BYTES):
            batches.append(cur_batch)
            cur_batch = []
            cur_bytes = 0
        cur_batch.append(f)
        cur_bytes += b_len
    if cur_batch:
        batches.append(cur_batch)

    for batch in batches:
        blobs = [f.image_bytes for f in batch]
        raw_results = local_vision.analyze_local_vision_batch(
            blobs,
            detect_objects=detect_objects,
            estimate_pose=estimate_pose,
        )
        # If local_vision's Unix-only resource worker or 0.10.32 version pin blocked execution,
        # run verified MediaPipe Tasks directly in-process.
        if raw_results and all(
            all(e.get("status") in {"error", "unavailable", "not_requested"} for e in (r.get("engines") or {}).values())
            for r in raw_results
        ):
            raw_results = _run_mediapipe_direct(
                blobs, detect_objects=detect_objects, estimate_pose=estimate_pose
            )
        for frame_meta, res in zip(batch, raw_results):
            dets = []
            for obj in res.get("objects") or []:
                b = obj["bbox"]
                dets.append({
                    "label": _normalize_label(obj["label"]),
                    "raw_label": obj["label"],
                    "score": obj["score"],
                    "bbox": (b["x_min"], b["y_min"], b["x_max"], b["y_max"]),
                })
            out_frames.append(
                FrameDetectionResult(
                    frame_index=frame_meta.frame_index,
                    timestamp_seconds=frame_meta.timestamp_seconds,
                    detections=dets,
                    poses=list(res.get("poses") or []),
                    engines=dict(res.get("engines") or {}),
                )
            )
    return DetectResult(status="ok", manifest_check=manifest_check, frames=out_frames)


def _union_bbox(boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def track_detections(detected_frames: list[FrameDetectionResult]) -> list[VideoTrack]:
    """Feed frame detections into pharos/vision_tracking.py and build track summaries."""
    tracking_input = [
        vision_tracking.TrackingFrame(
            timestamp_seconds=f.timestamp_seconds,
            detections=[
                vision_tracking.TrackingDetection(
                    category=d["label"],
                    bbox=tuple(d["bbox"]),
                    confidence=d.get("score"),
                )
                for d in f.detections
            ],
        )
        for f in detected_frames[: vision_tracking.MAX_TRACKING_FRAMES]
    ]
    clipped = vision_tracking.track_clip_detections(tracking_input)

    grouped: dict[str, list[tuple[int, float, vision_tracking.TrackedDetection]]] = defaultdict(list)
    for tframe in clipped.frames:
        ts = float(tframe.timestamp_seconds or 0.0)
        for det in tframe.detections:
            if det.track_id is None:
                continue
            grouped[det.track_id].append((tframe.frame_index, ts, det))

    tracks: list[VideoTrack] = []
    for tid, items in sorted(grouped.items()):
        boxes = [tuple(item[2].bbox) for item in items]
        tracks.append(
            VideoTrack(
                id=tid,
                label=items[0][2].category,
                first_timestamp=min(item[1] for item in items),
                last_timestamp=max(item[1] for item in items),
                frame_count=len(items),
                max_bbox=_union_bbox(boxes),
                evidence=[
                    TrackEvidence(
                        frame_index=fidx,
                        timestamp_seconds=ts,
                        bbox=tuple(det.bbox),
                        score=det.confidence,
                    )
                    for fidx, ts, det in items
                ],
            )
        )
    return tracks


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin: float = 0.08,
) -> bool:
    return not (
        a[2] + margin < b[0]
        or b[2] + margin < a[0]
        or a[3] + margin < b[1]
        or b[3] + margin < a[1]
    )


def findings(tracks: list[VideoTrack], context: dict[str, Any] | None = None) -> list[SiteFinding]:
    """Derive cited procurement and site-safety findings from clip tracks."""
    context = context or {}
    out: list[SiteFinding] = []

    equipment_tracks = [t for t in tracks if t.label in {"equipment", "transformer", "switchgear", "generator", "pallet"}]
    rigging_tracks = [t for t in tracks if t.label in {"forklift", "crane"}]
    truck_tracks = [t for t in tracks if t.label == "truck"]
    person_tracks = [t for t in tracks if t.label == "person"]

    for eq in equipment_tracks + rigging_tracks + truck_tracks:
        ts_str = _format_ts(eq.first_timestamp)
        conf = min(0.85, 0.55 + 0.05 * min(eq.frame_count, 6))
        rigging = eq.label in {"forklift", "crane"}
        out.append(
            SiteFinding(
                kind="presence_observation",
                summary=f"{eq.label} detected in clip at {ts_str}",
                timestamps=list(dict.fromkeys([ts_str, _format_ts(eq.last_timestamp)])),
                track_ids=[eq.id],
                confidence=round(conf, 3),
                needs_human=True,
                reason=("Confirm equipment ID, capacity and readiness against the lift plan."
                        if rigging else "Confirm delivery against the packing slip and equipment identity."),
            )
        )

    required = context.get("required_capacity_kg")
    if type(required) in (int, float) and 0 < required < float("inf"):
        try:
            lift = LiftPlanEvidence.model_validate(context.get("lift_plan_evidence"))
        except ValidationError:
            lift = None
        if lift is not None and lift.planned_capacity_kg >= required:
            for track in rigging_tracks:
                if track.id == lift.track_id:
                    out.append(SiteFinding(
                        kind="rigging_available",
                        summary=f"{lift.equipment_id} is recorded as ready for the {required:g} kg lift.",
                        timestamps=[_format_ts(track.first_timestamp)],
                        track_ids=[track.id],
                        confidence=0.82,
                        needs_human=False,
                        lift_plan_evidence=lift,
                    ))

    # A same-frame 2D box comparison provides a proximity cue for site review.
    hazard_tracks = rigging_tracks + equipment_tracks
    for person in person_tracks:
        for hazard in hazard_tracks:
            overlap_times = [
                _format_ts(pe.timestamp_seconds)
                for pe in person.evidence
                for he in hazard.evidence
                if pe.frame_index == he.frame_index and _boxes_overlap(pe.bbox, he.bbox)
            ]
            if overlap_times:
                unique_ts = sorted(set(overlap_times))
                out.append(
                    SiteFinding(
                        kind="proximity_cue",
                        summary=f"2D boxes for person and {hazard.label} overlap or are close at {', '.join(unique_ts)}",
                        timestamps=unique_ts,
                        track_ids=[person.id, hazard.id],
                        confidence=0.78,
                        needs_human=True,
                        reason="Confirm real-world separation and any work-zone boundaries with the superintendent.",
                    )
                )

    if not truck_tracks:
        out.append(
            SiteFinding(
                kind="cannot_confirm",
                summary="no delivery vehicle seen in clip",
                timestamps=["00:00"],
                track_ids=[],
                confidence=0.5,
                needs_human=True,
                reason="Absence of a truck detection in clip cannot confirm off-camera delivery status.",
            )
        )

    return out


class SiteVideoRequest(BaseModel):
    path: str
    fps: float = 2.0
    context: dict[str, Any] | None = None


@measured
def track_site_video(path: str, fps: float = 2.0, context: dict[str, Any] | None = None) -> VideoPipelineResult:
    """Track a local MP4 or MOV file inside the configured PHAROS_MEDIA_ROOT."""
    if not isfinite(fps) or fps <= 0:
        raise PharosError(ErrorCode.INVALID_INPUT, "fps must be positive and finite.", field="fps")
    candidate = Path(path)
    parts = candidate.parts[1:] if candidate.anchor else candidate.parts
    if (not path.strip() or ".." in parts or candidate.drive.startswith("\\\\")
            or any(":" in part for part in parts)):
        raise PharosError(ErrorCode.PERMISSION_DENIED, "Use a file inside PHAROS_MEDIA_ROOT.", field="path")
    configured_root = os.environ.get("PHAROS_MEDIA_ROOT")
    if not configured_root:
        raise PharosError(ErrorCode.PERMISSION_DENIED, "The server must configure PHAROS_MEDIA_ROOT.", field="path")
    try:
        root = Path(configured_root).resolve()
        video = (root / candidate).resolve()
        video.relative_to(root)
        if not video.is_file():
            raise PharosError(ErrorCode.NOT_FOUND, "The video file was not found.", field="path")
    except (OSError, RuntimeError, ValueError) as exc:
        raise PharosError(ErrorCode.PERMISSION_DENIED, "Use a file inside PHAROS_MEDIA_ROOT.", field="path") from exc
    if video.suffix.lower() not in {".mp4", ".mov"}:
        raise PharosError(ErrorCode.INVALID_INPUT, "Use an MP4 or MOV video file.", field="path")
    if any(_import_optional(module) is None for module in ("cv2", "mediapipe")):
        return VideoPipelineResult(status="unavailable", install_hint=INSTALL_HINT,
                                   message="Local video tracking requires OpenCV and MediaPipe.")
    result = run_video_pipeline(video, fps=fps, context=context)
    if result.status == "error":
        raise PharosError(ErrorCode.INVALID_INPUT, "The video could not be decoded.", field="path")
    return result


def run_video_pipeline(
    path: str | Path,
    *,
    fps: float = 2.0,
    context: dict[str, Any] | None = None,
    detector_fn: Any | None = None,
) -> VideoPipelineResult:
    """Run full decode -> detect -> track -> findings pipeline on a local video."""
    t0 = time.perf_counter()
    decoded = decode_video(path, fps=fps)
    if decoded.status != "ok":
        return VideoPipelineResult(
            status=decoded.status,
            install_hint=decoded.install_hint,
            message=decoded.message,
            decode_backend=decoded.backend,
        )

    detected = detector_fn(decoded.frames) if detector_fn is not None else detect(decoded.frames)
    if detected.status != "ok":
        return VideoPipelineResult(
            status=detected.status,
            message=detected.message,
            decode_backend=decoded.backend,
            frame_count=len(decoded.frames),
        )

    tracks = track_detections(detected.frames)
    site_findings = findings(tracks, context=context)
    elapsed = max(1e-6, time.perf_counter() - t0)
    return VideoPipelineResult(
        status="ok",
        confidence=min((0.0 if finding.kind == "cannot_confirm" else finding.confidence
                        for finding in site_findings), default=0.0),
        decode_backend=decoded.backend,
        frame_count=len(decoded.frames),
        elapsed_seconds=round(elapsed, 4),
        measured_fps=round(len(decoded.frames) / elapsed, 2),
        tracks=tracks,
        findings=site_findings,
    )
