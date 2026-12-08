"""Opt-in, transient jobsite media inference: structured review leads, never facts."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict
from importlib.util import find_spec
from pathlib import Path
from threading import BoundedSemaphore
from time import monotonic
from typing import Annotated, ClassVar, Literal

from PIL import Image, ImageChops, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .frame_text import OCRWord, locate_frame_text, locate_label, normalized_photo
from .site_media_bridge import SiteMediaFact, nameplate_facts
from .telemetry import ToolOutput, measured

_SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"
_SLOTS = BoundedSemaphore(2)
_BASENAME = Annotated[str, StringConstraints(min_length=1, max_length=96, pattern=r"^[A-Za-z0-9][A-Za-z0-9_. -]*$")]
MAX_MEDIA_BYTES = 8_000_000
MAX_MEDIA_JSON_BYTES = 4 * ((MAX_MEDIA_BYTES + 2) // 3) + 4_096
MAX_AUDIO_BYTES = 6_000_000
_PHOTO_BYTES = 2_000_000
_AUDIO_FORMATS = {"wav": "wav", "mp3": "mp3", "webm": "webm", "mp4": "mp4", "m4a": "mp4"}
_REGION = Annotated[tuple[float, float, float, float], Field(strict=False)]
_CRITICAL = re.compile(
    r"\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|twenty|thirty|hundred|thousand|meters?|metres?|"
    r"years?|weeks?|days?|volts?|amps?|kilograms?|kilos?|pounds?|"
    r"megawatts?|kilowatts?|release|approve|approved|confirmed|reject|failed)\b", re.I,
)


class AudioUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["audio_file"]
    filename: _BASENAME
    content_base64: str = Field(min_length=16, max_length=4 * ((MAX_AUDIO_BYTES + 2) // 3))
    format: Literal["wav", "mp3", "webm", "mp4"] | None = None


class VideoUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["video_file"]
    filename: _BASENAME
    content_base64: str = Field(min_length=32, max_length=4 * ((MAX_MEDIA_BYTES + 2) // 3))
    frame_index: int = Field(default=0, ge=0, le=11)
    analysis: Literal["selected_frame", "timeline", "tracking"] = "selected_frame"
    analyze_objects_and_pose: bool = True
    include_annotated_preview: bool = False


class PhotoUpload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["photo"]
    filename: _BASENAME
    content_base64: str = Field(min_length=32, max_length=4 * ((_PHOTO_BYTES + 2) // 3))
    analyze_objects_and_pose: bool = True
    include_annotated_preview: bool = False
    text_regions: list[_REGION] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def bounded_regions(self):
        if any(not (0 <= l < r <= 1 and 0 <= t < b <= 1) for l, t, r, b in self.text_regions):
            raise ValueError("Each text region must be normalized (left, top, right, bottom).")
        return self


class NativeMediaRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    media: Annotated[AudioUpload | VideoUpload | PhotoUpload, Field(discriminator="kind")]


class MediaSource(BaseModel):
    filename: str
    sha256: str
    kind: Literal["audio", "video", "photo"]
    frame_index: int | None = None
    frame_sha256: str | None = None


class MediaObservation(BaseModel):
    source_sha256: str
    method: Literal["pocketsphinx", "whisper.cpp", "tesseract"]
    text: str
    source_text_verified: Literal[False] = False
    start_sec: float | None = None
    end_sec: float | None = None
    frame_index: int | None = None
    frame_sha256: str | None = None
    critical_readback_required: bool = False


class LocalizedText(BaseModel):
    text: str
    box: tuple[float, float, float, float]
    engine_score: float = Field(ge=0, le=1)
    line: str


class LocalizedObject(BaseModel):
    category: str
    box: tuple[float, float, float, float]
    engine_score: float = Field(ge=0, le=1)
    track_id: str | None = None
    association: str | None = None


class BodyPoint(BaseModel):
    name: str
    x: float
    y: float
    visibility: float | None = Field(default=None, ge=0, le=1)


class PoseEvidence(BaseModel):
    landmarks: list[BodyPoint]
    corroboration: Literal["not_checked", "object_detector_person_box"]
    object_box_index: int | None = Field(default=None, ge=0)
    anonymous_track_id: str | None = None


class FrameEvidence(BaseModel):
    source_sha256: str
    frame_sha256: str
    width: int
    height: int
    frame_index: int | None = None
    timestamp_sec: float | None = None
    timestamp_ticks: int | None = None
    timestamp_time_base: str | None = None
    ocr_status: str
    ocr_orientation_correction_degrees: Literal[0, 90, 180, 270] = 0
    objects_status: str
    pose_status: str
    object_model_sha256: str | None = None
    pose_model_sha256: str | None = None
    text_boxes: list[LocalizedText] = Field(default_factory=list)
    text_region_statuses: list[str] = Field(default_factory=list)
    object_boxes: list[LocalizedObject] = Field(default_factory=list)
    body_poses: list[PoseEvidence] = Field(default_factory=list)
    withheld_poses: int = Field(default=0, ge=0)
    withheld_objects: int = Field(default=0, ge=0)
    annotated_preview_base64: str | None = None
    annotated_preview_sha256: str | None = None


class VisualCoverage(BaseModel):
    sampled_frames: int
    sample_span_sec: float | None
    longest_sample_gap_sec: float | None
    visual_discontinuity_frames: list[int] = Field(default_factory=list)
    anonymous_track_count: int = 0
    tracked_detections: int = 0
    detections_without_track_id: int = 0
    source_width: int | None = None
    source_height: int | None = None
    sampling_profile: Literal["timeline", "tracking"] | None = None


class NativeMediaResult(ToolOutput):
    review_owner: ClassVar[str] = "site_engineer"

    status: Literal["needs_human", "needs_data"]
    processing_status: str
    confidence: Literal[0] = 0
    needs_human: Literal[True] = True
    authoritative_use: Literal[False] = False
    sources: list[MediaSource] = Field(default_factory=list)
    observations: list[MediaObservation] = Field(default_factory=list)
    nameplate_facts: list[SiteMediaFact] = Field(default_factory=list)
    human_handoff_reason: str
    frame_preview_base64: str | None = None
    duration_sec: float | None = None
    duration_source: str | None = None
    visual_evidence: list[FrameEvidence] = Field(default_factory=list)
    visual_sampling_policy: str | None = None
    visual_coverage: VisualCoverage | None = None
    track_scope: Literal["anonymous_within_this_clip_only"] | None = None
    speech_engine: Literal["pocketsphinx", "whisper.cpp"] | None = None
    speech_model_version: str | None = None


MediaMode = Literal["local", "private", "disabled"]


class NativeMediaCapabilities(BaseModel):
    mode: MediaMode
    authorized: bool
    audio_formats: list[Literal["wav", "mp3", "webm", "mp4"]]
    video_formats: list[Literal["ivf", "mp4", "mov", "webm"]]
    max_audio_bytes: int
    max_compressed_audio_bytes: int
    max_video_bytes: int
    max_audio_seconds: int
    max_tracking_seconds: int
    audio_decoder_available: bool
    video_decoder_available: bool
    ocr_available: bool
    speech_configured: bool
    object_detection_configured: bool
    pose_configured: bool


def configured_media_mode() -> MediaMode:
    mode = os.getenv("PHAROS_NATIVE_MEDIA", "").strip().casefold()
    return mode if mode == "local" or mode == "private" else "disabled"


def native_media_capabilities(mode: MediaMode) -> NativeMediaCapabilities:
    """Describe modes and coarse provisioning, without touching recorded media or verifying model hashes."""
    from .local_speech import MAX_COMPRESSED_BYTES, MAX_SECONDS
    from .video_frames import MAX_TRACKING_SECONDS

    enabled = mode != "disabled"
    speech = os.getenv("PHAROS_NATIVE_SPEECH", "pocketsphinx").casefold()

    def model_file(variable: str) -> bool:
        path = Path(os.getenv(variable, ""))
        try:
            return path.is_absolute() and path.is_file()
        except OSError:
            return False

    def digest_setting(variable: str) -> bool:
        return bool(re.fullmatch(r"[a-f0-9]{64}", os.getenv(variable, "")))

    def dependency(module: str) -> bool:
        try:
            return find_spec(module) is not None
        except (ImportError, ValueError):
            return False

    ffmpeg = enabled and bool(shutil.which("ffmpeg", path=os.defpath))
    mediapipe = enabled and dependency("mediapipe")
    return NativeMediaCapabilities(
        mode=mode, authorized=enabled,
        audio_formats=["wav", "mp3", "webm", "mp4"] if enabled else [],
        video_formats=["ivf", "mp4", "mov", "webm"] if enabled else [],
        max_audio_bytes=MAX_AUDIO_BYTES, max_compressed_audio_bytes=MAX_COMPRESSED_BYTES,
        max_video_bytes=MAX_MEDIA_BYTES, max_audio_seconds=MAX_SECONDS, max_tracking_seconds=MAX_TRACKING_SECONDS,
        audio_decoder_available=ffmpeg and sys.platform == "linux",
        video_decoder_available=(
            ffmpeg and hasattr(os, "memfd_create")
            and all(shutil.which(binary, path=os.defpath) for binary in ("ffprobe", "prlimit"))
        ),
        ocr_available=enabled and bool(shutil.which("tesseract", path=_SYSTEM_PATH)),
        speech_configured=enabled and sys.platform == "linux" and (
            (speech == "pocketsphinx" and dependency("pocketsphinx"))
            or (speech == "whisper" and all(model_file(setting) for setting in ("PHAROS_WHISPER_CLI", "PHAROS_WHISPER_MODEL"))
                and all(digest_setting(setting) for setting in ("PHAROS_WHISPER_CLI_SHA256", "PHAROS_WHISPER_MODEL_SHA256")))
        ),
        object_detection_configured=mediapipe and model_file("PHAROS_LOCAL_OBJECT_MODEL"),
        pose_configured=mediapipe and model_file("PHAROS_LOCAL_POSE_MODEL"),
    )


def _unavailable(status: str, reason: str, source: MediaSource | None = None, *,
                 speech_engine: Literal["pocketsphinx", "whisper.cpp"] | None = None) -> NativeMediaResult:
    return NativeMediaResult(status="needs_data", processing_status=status, human_handoff_reason=reason,
                             sources=[source] if source else [], speech_engine=speech_engine)


def _read_frame_text(frame: bytes) -> str | None:
    executable = shutil.which("tesseract", path=_SYSTEM_PATH)
    if executable is None:
        return None
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "6"],
            input=frame, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=7, check=True,
            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"},
        )
        cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]+", " ", result.stdout[:12_000].decode(errors="replace")).strip()
        return cleaned or None
    except (OSError, subprocess.SubprocessError):
        return None


_SKELETON = (
    ("left_shoulder", "right_shoulder"), ("left_hip", "right_hip"),
    ("left_shoulder", "left_hip"), ("right_shoulder", "right_hip"),
    ("left_shoulder", "left_elbow"), ("right_shoulder", "right_elbow"),
    ("left_elbow", "left_wrist"), ("right_elbow", "right_wrist"),
    ("left_hip", "left_knee"), ("right_hip", "right_knee"),
    ("left_knee", "left_ankle"), ("right_knee", "right_ankle"),
)


def _overlay(png: bytes, evidence: FrameEvidence) -> None:
    with Image.open(io.BytesIO(png), formats=("PNG",)) as source:
        image = source.convert("RGB")
    image.thumbnail((640, 480))
    draw = ImageDraw.Draw(image)
    w, h = image.size

    def rectangle(box, label, colour):
        l, t, r, b = box
        pixels = (l * w, t * h, r * w, b * h)
        draw.rectangle(pixels, outline=colour, width=2)
        caption = label.encode("ascii", "replace").decode()[:45]
        label_y = max(0, pixels[1] - 15)
        draw.text((pixels[0], label_y), caption, fill="white", stroke_width=2, stroke_fill="#202020")

    for row in evidence.text_boxes:
        rectangle(row.box, row.text, "#ffd54f")
    for row in evidence.object_boxes:
        rectangle(row.box, f"{row.category} {row.track_id or ''}".strip(), "#00f089")
    for pose in evidence.body_poses:
        joints = {row.name: (row.x * w, row.y * h) for row in pose.landmarks
                  if row.visibility is not None and row.visibility >= 0.5}
        for left, right in _SKELETON:
            if left in joints and right in joints:
                draw.line((joints[left], joints[right]), fill="#54caff", width=3)
        for x, y in joints.values():
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill="#e65fff")
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=76, optimize=True)
    data = out.getvalue()
    evidence.annotated_preview_base64 = base64.b64encode(data).decode("ascii")
    evidence.annotated_preview_sha256 = hashlib.sha256(data).hexdigest()


def _model_results(images: list[bytes], requested: bool) -> list[dict]:
    def statuses(status):
        return [{"engines": {"object_detection": {"status": status}, "body_pose": {"status": status}}}
                for _ in images]

    if not requested:
        return statuses("not_requested")
    from . import local_vision

    # Use a bounded, aspect-preserving proxy for inference. Object coordinates
    # are normalized, so they stay aligned with the original frame. OCR still
    # sees the original decoded raster.
    proxies = []
    for png in images:
        with Image.open(io.BytesIO(png), formats=("PNG",)) as full:
            proxy = full.convert("RGB")
        proxy.thumbnail((768, 768))
        stream = io.BytesIO()
        proxy.save(stream, "JPEG", quality=88)
        proxies.append(stream.getvalue())

    batch = getattr(local_vision, "analyze_local_vision_batch", None)
    if batch is not None:
        try:
            # Dense review fits a single bounded worker, so the two pinned
            # models are loaded once per video instead of once per half.
            got = batch(proxies)
        except ValueError:
            return statuses("budget_exhausted")
        return got if len(got) == len(images) else statuses("worker_output_unavailable")
    # An optional single-image engine remains safe: bound runtime cost and
    # disclose which later images were not evaluated instead of filling them in.
    done = [local_vision.analyze_local_vision(png) for png in proxies[:3]]
    return done + [{"engines": {"object_detection": {"status": "budget_exhausted"},
                                "body_pose": {"status": "budget_exhausted"}}} for _ in images[len(done):]]


def _frame_evidence(png: bytes, width: int, height: int, digest: str, model: dict, *,
                    frame_index=None, seconds=None, ticks=None, time_base=None, ocr_timeout=4,
                    text_regions=(), try_cardinal=False) -> FrameEvidence:
    region_statuses = []
    correction = 0
    if text_regions:
        words: list[OCRWord] = []
        deadline = monotonic() + min(8, ocr_timeout)
        for index, region in enumerate(text_regions):
            status, boxwords = locate_label(png, width, height, region, timeout=deadline - monotonic())
            region_statuses.append(status)
            words.extend(OCRWord(w.text, w.box, w.engine_score, f"{index}.{w.line}") for w in boxwords)
        ocr_status = "review_only" if words else "no_text" if all(x == "no_text" for x in region_statuses) else "regions_incomplete"
    else:
        ocr_status, words, correction = locate_frame_text(png, width, height, timeout=ocr_timeout,
                                                         try_cardinal=try_cardinal)
    engines = model.get("engines", {})
    boxes = []
    for row in model.get("objects", []):
        box = row["bbox"]
        boxes.append(LocalizedObject(category=row["label"], engine_score=row["score"],
                                     box=(box["x_min"], box["y_min"], box["x_max"], box["y_max"])))
    poses = [PoseEvidence(
        corroboration=pose.get("corroboration", "not_checked"),
        object_box_index=pose.get("object_box_index"),
        landmarks=[BodyPoint(name=joint["joint"], x=joint["x"], y=joint["y"], visibility=joint["visibility"])
                   for joint in pose["landmarks"] if joint["in_frame"]],
    ) for pose in model.get("poses", [])]
    return FrameEvidence(
        source_sha256=digest, frame_sha256=hashlib.sha256(png).hexdigest(), width=width, height=height,
        frame_index=frame_index, timestamp_sec=seconds, timestamp_ticks=ticks, timestamp_time_base=time_base,
        ocr_status=ocr_status, ocr_orientation_correction_degrees=correction,
        objects_status=engines.get("object_detection", {}).get("status", "unavailable"),
        pose_status=engines.get("body_pose", {}).get("status", "unavailable"),
        object_model_sha256=engines.get("object_detection", {}).get("model_sha256"),
        pose_model_sha256=engines.get("body_pose", {}).get("model_sha256"),
        text_boxes=[LocalizedText(**asdict(word)) for word in words], text_region_statuses=region_statuses,
        object_boxes=boxes, body_poses=poses,
        withheld_poses=model.get("withheld_poses", 0), withheld_objects=model.get("withheld_objects", 0),
    )


def _visual_observations(frames: list[FrameEvidence]) -> list[MediaObservation]:
    return [
        MediaObservation(
            source_sha256=row.source_sha256, method="tesseract", text=" ".join(w.text for w in row.text_boxes),
            frame_index=row.frame_index, start_sec=row.timestamp_sec, frame_sha256=row.frame_sha256,
            critical_readback_required=any(_CRITICAL.search(w.text) for w in row.text_boxes),
        ) for row in frames if row.text_boxes
    ]


def _discontinuities(images: list[bytes]) -> list[int]:
    """Split on strong global visual discontinuity, not presumed object identity."""
    previews = []
    for png in images:
        with Image.open(io.BytesIO(png), formats=("PNG",)) as image:
            previews.append(image.convert("L").resize((48, 32), Image.Resampling.BILINEAR))
    cuts = []
    for index, (previous, current) in enumerate(zip(previews, previews[1:]), 1):
        histogram = ImageChops.difference(previous, current).histogram()
        if sum(histogram[72:]) > 0.62 * 48 * 32 and sum(i * n for i, n in enumerate(histogram)) > 62 * 48 * 32:
            cuts.append(index)
    return cuts


def _associate(frames: list[FrameEvidence], images: list[bytes]) -> VisualCoverage:
    from .vision_tracking import TrackingDetection, TrackingFrame, track_clip_detections

    inputs = [
        TrackingFrame(timestamp_seconds=frame.timestamp_sec, detections=[
            TrackingDetection(category=box.category, bbox=box.box, confidence=box.engine_score)
            for box in frame.object_boxes
        ]) for frame in frames
    ]
    cuts = _discontinuities(images)
    track_count = 0
    for segment, (lo, hi) in enumerate(zip([0, *cuts], [*cuts, len(inputs)], strict=True)):
        result = track_clip_detections(inputs[lo:hi])
        track_count += result.track_count
        for frame, tracked_frame in zip(frames[lo:hi], result.frames, strict=True):
            for box, tracked in zip(frame.object_boxes, tracked_frame.detections, strict=True):
                box.track_id = (f"segment-{segment + 1:02d}/{tracked.track_id}"
                                if segment and tracked.track_id else tracked.track_id)
                box.association = tracked.association
            for pose in frame.body_poses:
                index = pose.object_box_index
                if (pose.corroboration == "object_detector_person_box" and index is not None
                        and index < len(frame.object_boxes) and frame.object_boxes[index].category == "person"):
                    pose.anonymous_track_id = frame.object_boxes[index].track_id
    times = [frame.timestamp_sec for frame in frames if frame.timestamp_sec is not None]
    boxes = [box for row in frames for box in row.object_boxes]
    tracked = sum(box.track_id is not None for box in boxes)
    return VisualCoverage(
        sampled_frames=len(frames), sample_span_sec=times[-1] - times[0] if len(times) > 1 else None,
        longest_sample_gap_sec=max((b - a for a, b in zip(times, times[1:])), default=None),
        visual_discontinuity_frames=[frames[i].frame_index for i in cuts if frames[i].frame_index is not None],
        anonymous_track_count=track_count, tracked_detections=tracked, detections_without_track_id=len(boxes) - tracked,
    )


@measured
def ingest_jobsite_media(request: NativeMediaRequest) -> NativeMediaResult:
    """Extract review-only speech or a selected video still from bounded inline bytes."""
    if configured_media_mode() == "disabled":
        return _unavailable("disabled", "Ask the Pharos operator to enable native media processing.")
    media = request.media
    try:
        raw = base64.b64decode(media.content_base64, validate=True)
    except (binascii.Error, ValueError):
        return _unavailable("invalid_encoding", "Supply standard base64-encoded media bytes.")
    is_audio, is_photo = isinstance(media, AudioUpload), isinstance(media, PhotoUpload)
    if len(raw) > (MAX_AUDIO_BYTES if is_audio else _PHOTO_BYTES if is_photo else MAX_MEDIA_BYTES):
        return _unavailable("byte_limit", "Use a shorter recording within the media byte limit.")
    if not _SLOTS.acquire(blocking=False):
        return _unavailable("busy", "Wait before retrying this media request.")
    try:
        digest = hashlib.sha256(raw).hexdigest()
        source = MediaSource(filename=media.filename, sha256=digest,
                             kind="audio" if is_audio else "photo" if is_photo else "video")
        if is_audio:
            from .local_speech import transcribe_audio

            suffix_format = _AUDIO_FORMATS.get(media.filename.rpartition(".")[2].casefold())
            audio_format = media.format or suffix_format
            if audio_format is None or audio_format != suffix_format:
                return _unavailable("invalid_audio", "Use a matching WAV, MP3, WebM/Opus or MP4/AAC audio filename.", source)
            configured_speech = os.getenv("PHAROS_NATIVE_SPEECH", "pocketsphinx").casefold()
            if configured_speech == "whisper":
                from .whisper_speech import transcribe_whisper_audio

                report = asdict(transcribe_whisper_audio(raw, format=audio_format))
                engine = "whisper.cpp"
            elif configured_speech == "pocketsphinx":
                report = asdict(transcribe_audio(raw, format=audio_format))
                engine = "pocketsphinx"
            else:
                return _unavailable("unavailable", "Configure the private speech engine before use.", source)
            if report["status"] != "review_only":
                reasons = {
                    "invalid_audio": "Supply WAV, MP3, WebM/Opus or MP4/AAC audio within the recording limits.",
                    "unavailable": "The private operator has not provisioned the local English speech recognizer.",
                    "no_speech": "No transcript was produced. Listen to the recording or try a clearer segment.",
                    "busy": "Wait before retrying this media request.",
                }
                return _unavailable(report["status"], reasons.get(
                    report["status"], "Transcription did not finish. Try a shorter clip or have a person review it."
                ), source, speech_engine=engine)
            observations = [
                MediaObservation(source_sha256=digest, method=engine, text=row["text"],
                                 start_sec=row["start_sec"], end_sec=row["end_sec"],
                                 critical_readback_required=True)
                for row in report["segments"]
            ]
            return NativeMediaResult(
                status="needs_human", processing_status="speech_transcribed", sources=[source],
                observations=observations, duration_sec=report["duration_sec"], speech_engine=engine,
                speech_model_version=report.get("model_version") or (
                    "pocketsphinx-5.0.4-default-en-us" if engine == "pocketsphinx" else None
                ),
                human_handoff_reason=(
                    "Listen to the original recording; the transcript can omit or change amounts, units, "
                    "dates, and approvals. Confirm critical details even if the transcript does not show them."
                ),
            )
        if is_photo:
            photo = normalized_photo(raw)
            if photo is None:
                return _unavailable("photo_not_decoded", "Supply one bounded PNG or JPEG photo.", source)
            png, w, h = photo
            model, = _model_results([png], media.analyze_objects_and_pose)
            visual = _frame_evidence(png, w, h, digest, model, text_regions=media.text_regions, ocr_timeout=8,
                                     try_cardinal=True)
            if media.include_annotated_preview:
                _overlay(png, visual)
            source.frame_sha256 = visual.frame_sha256
            facts = nameplate_facts(
                " ".join(word.text for word in visual.text_boxes), file=media.filename,
                source_id=Path(media.filename).stem, digest=digest,
                confidence=min((word.engine_score for word in visual.text_boxes), default=0.0),
                region="OCR text boxes on the linked source photo",
            )
            return NativeMediaResult(
                status="needs_human", processing_status="photo_analyzed", sources=[source],
                visual_evidence=[visual], observations=_visual_observations([visual]),
                nameplate_facts=facts,
                human_handoff_reason="Check any extracted nameplate values and estimated boxes against the original photo before use.",
            )
        from .video_frames import VideoFrameError, extract_video_frame

        try:
            if media.analysis in {"timeline", "tracking"}:
                from .video_frames import extract_video_timeline

                timeline = extract_video_timeline(raw, profile=media.analysis)
                images = [row.png for row in timeline.frames]
                models = _model_results(images, media.analyze_objects_and_pose)
                deadline = monotonic() + 11
                visual = [
                    _frame_evidence(row.png, timeline.frame_width, timeline.frame_height, digest, model,
                                    frame_index=row.decoded_index, seconds=row.timestamp_seconds,
                                    ticks=row.pts, time_base=str(row.time_base), ocr_timeout=deadline - monotonic())
                    for row, model in zip(timeline.frames, models, strict=True)
                ]
                coverage = _associate(visual, images)
                coverage.source_width, coverage.source_height = timeline.width, timeline.height
                coverage.sampling_profile = timeline.profile
                if media.include_annotated_preview:
                    for png, row in zip(images, visual, strict=True):
                        _overlay(png, row)
                return NativeMediaResult(
                    status="needs_human", processing_status="timeline_analyzed", sources=[source],
                    visual_evidence=visual, visual_sampling_policy=timeline.sampling, visual_coverage=coverage,
                    observations=_visual_observations(visual), duration_sec=timeline.duration_seconds,
                    duration_source=timeline.duration_source,
                    track_scope="anonymous_within_this_clip_only",
                    human_handoff_reason="Review sampled frames. Missing observations do not prove absence between samples, and track IDs do not establish identity.",
                )
            png = extract_video_frame(raw, media.frame_index)
        except VideoFrameError as exc:
            return _unavailable("video_not_decoded", str(exc), source)
        frame_digest = hashlib.sha256(png).hexdigest()
        source.frame_index, source.frame_sha256 = media.frame_index, frame_digest
        text = _read_frame_text(png)
        visual = []
        if media.include_annotated_preview:
            with Image.open(io.BytesIO(png), formats=("PNG",)) as still:
                w, h = still.size
            model, = _model_results([png], media.analyze_objects_and_pose)
            row = _frame_evidence(png, w, h, digest, model, frame_index=media.frame_index, try_cardinal=True)
            _overlay(png, row)
            visual.append(row)
        return NativeMediaResult(
            status="needs_human", processing_status="frame_decoded", sources=[source],
            observations=([MediaObservation(source_sha256=digest, method="tesseract", text=text,
                                            frame_index=media.frame_index, frame_sha256=frame_digest)] if text else []),
            frame_preview_base64=base64.b64encode(png).decode("ascii"),
            visual_evidence=visual,
            human_handoff_reason="Review the original selected frame and any OCR. No motion, audio, or engineering judgment was inferred.",
        )
    finally:
        _SLOTS.release()
