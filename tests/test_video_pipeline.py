from __future__ import annotations

import builtins
import os
from pathlib import Path

import pytest

from pharos import video_pipeline
from pharos.video_pipeline import (
    DetectResult,
    FrameDetectionResult,
    VideoTrack,
    decode_video,
    findings,
    run_video_pipeline,
    track_detections,
)


def _write_moving_rectangles_mp4(path: Path, *, width: int = 320, height: int = 240, fps: int = 10, seconds: int = 3) -> None:
    import cv2
    import numpy as np

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    assert writer.isOpened(), "VideoWriter failed to open"
    try:
        total = fps * seconds
        for i in range(total):
            frame = np.zeros((height, width, 3), dtype=np.uint8)
            # Moving blue rectangle (simulating equipment/crane)
            x1 = 20 + i * 3
            cv2.rectangle(frame, (x1, 60), (x1 + 70, 160), (255, 120, 20), -1)
            # Moving green rectangle (simulating person walking near equipment)
            px1 = 15 + i * 4
            cv2.rectangle(frame, (px1, 80), (px1 + 30, 155), (40, 220, 40), -1)
            writer.write(frame)
    finally:
        writer.release()


def test_decode_track_and_findings_with_mocked_detector(tmp_path: Path):
    pytest.importorskip("cv2")
    mp4 = tmp_path / "site_clip.mp4"
    _write_moving_rectangles_mp4(mp4)

    def _mock_detector(frames):
        detected = []
        for f in frames:
            step = f.frame_index * 0.02
            detected.append(
                FrameDetectionResult(
                    frame_index=f.frame_index,
                    timestamp_seconds=f.timestamp_seconds,
                    detections=[
                        {
                            "label": "equipment",
                            "raw_label": "transformer",
                            "score": 0.86,
                            "bbox": (0.20 + step, 0.25, 0.42 + step, 0.65),
                        },
                        {
                            "label": "forklift",
                            "raw_label": "forklift",
                            "score": 0.81,
                            "bbox": (0.60, 0.30, 0.82, 0.70),
                        },
                        {
                            "label": "person",
                            "raw_label": "person",
                            "score": 0.91,
                            "bbox": (0.22 + step, 0.30, 0.32 + step, 0.62),
                        },
                    ],
                )
            )
        return DetectResult(status="ok", frames=detected)

    result = run_video_pipeline(mp4, fps=2.0, detector_fn=_mock_detector)
    assert result.status == "ok"
    assert result.decode_backend == "cv2"
    assert result.frame_count >= 5
    assert result.measured_fps > 0

    labels = {t.label for t in result.tracks}
    assert {"equipment", "forklift", "person"}.issubset(labels)
    for tr in result.tracks:
        assert tr.frame_count >= 2
        assert tr.last_timestamp >= tr.first_timestamp
        assert len(tr.evidence) == tr.frame_count

    kinds = {f.kind for f in result.findings}
    assert "presence_observation" in kinds
    assert "rigging_available" not in kinds
    cue = next(f for f in result.findings if f.kind == "proximity_cue")
    assert "2D boxes" in cue.summary and cue.needs_human
    assert "cannot_confirm" in kinds  # no truck in clip
    for f in result.findings:
        assert f.confidence < 0.9
        assert len(f.timestamps) >= 1
        assert f.needs_human is True


def test_one_frame_forklift_needs_confirmed_identity_capacity_and_lift_plan():
    tracks = [VideoTrack(id="track-1", label="forklift", first_timestamp=1, last_timestamp=1,
                         frame_count=1, max_bbox=(0.1, 0.1, 0.2, 0.3), evidence=[])]
    context = {"required_capacity_kg": 8000}
    observed, absent_truck = findings(tracks, context)
    assert observed.kind == "presence_observation" and observed.needs_human
    assert observed.track_ids == ["track-1"] and "capacity" in observed.reason and "readiness" in observed.reason
    assert absent_truck.kind == "cannot_confirm"

    lift = {"track_id": "track-1", "equipment_id": "FLT-12", "equipment_id_source": "Foreman tag check",
            "lift_plan_source": "Approved lift plan LP-12 p. 4", "confirmed_by": "Lift supervisor",
            "planned_capacity_kg": 8500, "ready": True}
    context["lift_plan_evidence"] = lift
    available = next(f for f in findings(tracks, context) if f.kind == "rigging_available")
    assert available.track_ids == ["track-1"] and not available.needs_human
    assert available.lift_plan_evidence.model_dump() == lift
    for change in ({"track_id": "track-2"}, {"lift_plan_source": ""}, {"equipment_id_source": ""},
                   {"planned_capacity_kg": 7900}, {"ready": False}):
        context["lift_plan_evidence"] = lift | change
        assert all(f.kind != "rigging_available" for f in findings(tracks, context))


def test_graceful_unavailable_when_cv2_and_imageio_missing(tmp_path: Path, monkeypatch):
    import sys

    mp4 = tmp_path / "dummy.mp4"
    mp4.write_bytes(b"not-a-real-mp4")

    monkeypatch.setitem(sys.modules, "cv2", None)
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    res = decode_video(mp4, fps=2.0)
    assert res.status == "unavailable"
    assert res.install_hint == "uv sync --extra vision"
    assert "uv sync --extra vision" in (res.message or "")


@pytest.mark.skipif(
    not (
        os.environ.get("PHAROS_LOCAL_OBJECT_MODEL")
        and Path(os.environ["PHAROS_LOCAL_OBJECT_MODEL"]).is_file()
    ),
    reason="MediaPipe model files not provisioned (set PHAROS_LOCAL_OBJECT_MODEL / run scripts/fetch_vision_models.py)",
)
def test_real_mediapipe_model_on_generated_mp4(tmp_path: Path):
    pytest.importorskip("cv2")
    pytest.importorskip("mediapipe")
    mp4 = tmp_path / "real_model_clip.mp4"
    _write_moving_rectangles_mp4(mp4, seconds=2)
    result = run_video_pipeline(mp4, fps=2.0)
    assert result.status == "ok"
    assert result.frame_count >= 2
