"""Integration proof for localized text, timeline evidence and overlays."""
import base64
import hashlib
import io
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from fastapi.testclient import TestClient

from pharos.api import app
from pharos.native_media import FrameEvidence, LocalizedObject, _associate


def png(text):
    image = Image.new("RGB", (640, 192), "white")
    ImageDraw.Draw(image).text((22, 54), text, fill="black", font=ImageFont.load_default(size=40))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def post(raw, request):
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40001)) as client:
        response = client.post("/api/tools/ingest-jobsite-media",
                               json={"media": {**request, "content_base64": base64.b64encode(raw).decode()}})
    assert response.status_code == 200, response.text
    return response.json()


def requires_ocr():
    exe = shutil.which("tesseract")
    if not exe or "eng" not in subprocess.run(
        [exe, "--list-langs"], text=True, capture_output=True, timeout=3
    ).stdout.splitlines():
        pytest.skip("Install optional English Tesseract")


def check_preview(frame):
    raw = base64.b64decode(frame["annotated_preview_base64"])
    assert hashlib.sha256(raw).hexdigest() == frame["annotated_preview_sha256"]
    with Image.open(io.BytesIO(raw), formats=("JPEG",)) as preview:
        assert preview.width <= 640 and preview.height <= 480


def test_photo_ocr_has_real_boxes_and_original_source(monkeypatch):
    requires_ocr()
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    photo = png("PUMP TAG 26  40 KG")
    reply = post(photo, {"kind": "photo", "filename": "jobsite.png", "include_annotated_preview": True,
                         "analyze_objects_and_pose": False})
    assert reply["status"] == "needs_human" and not reply["authoritative_use"]
    frame, = reply["visual_evidence"]
    assert frame["source_sha256"] == hashlib.sha256(photo).hexdigest()
    assert frame["frame_index"] is None and frame["timestamp_sec"] is None
    assert frame["objects_status"] == frame["pose_status"] == "not_requested"
    assert {"PUMP", "TAG", "26", "40"} <= {row["text"] for row in frame["text_boxes"]}
    for word in frame["text_boxes"]:
        l, t, r, b = word["box"]
        assert 0 <= l < r <= 1 and 0 <= t < b <= 1
    assert reply["observations"][0]["critical_readback_required"]
    check_preview(frame)

    regional = post(photo, {"kind": "photo", "filename": "jobsite.png",
                            "text_regions": [[0.02, 0.2, 0.85, 0.72]], "analyze_objects_and_pose": False})
    selected, = regional["visual_evidence"]
    assert selected["text_region_statuses"] == ["review_only"]
    assert "PUMP" in {word["text"] for word in selected["text_boxes"]}
    assert all(0.02 <= box["box"][0] < box["box"][2] <= 0.85 for box in selected["text_boxes"])


def test_photo_bytes_produce_source_linked_nameplate_fields(monkeypatch):
    requires_ocr()
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    raw = png("1500 kVA")
    reply = post(raw, {"kind": "photo", "filename": "synthetic-plate.png", "analyze_objects_and_pose": False})
    fact = next(row for row in reply["nameplate_facts"] if row["field"] == "kva")
    assert fact["value"] == 1500 and fact["unit"] == "kVA" and fact["needs_human"]
    assert fact["sha256"] == hashlib.sha256(raw).hexdigest() and "1500" in fact["quote"]
    assert reply["needs_human"] and not reply["authoritative_use"]


def test_real_video_timeline_cites_different_frames_and_timestamps(monkeypatch, tmp_path):
    requires_ocr()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe") or not shutil.which("prlimit"):
        pytest.skip("Install optional video runtime")
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    clip = tmp_path / "walkaround.mp4"
    output = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", "2", "-c:v", "png",
         "-i", "pipe:0", "-an", "-c:v", "libx264", "-threads", "1", "-movflags", "+faststart", str(clip)],
        input=png("PUMP ALPHA 40 KG") * 2 + png("PUMP BRAVO 70 KG") * 2,
        capture_output=True, timeout=12,
    )
    if b"Unknown encoder" in output.stderr:
        pytest.skip("Install optional libx264 encoder for test")
    assert output.returncode == 0, output.stderr
    raw = clip.read_bytes()
    reply = post(raw, {"kind": "video_file", "filename": clip.name, "analysis": "timeline",
                       "analyze_objects_and_pose": False, "include_annotated_preview": True})
    assert reply["processing_status"] == "timeline_analyzed", reply
    frames = reply["visual_evidence"]
    assert len(frames) == 4 and not reply["authoritative_use"]
    assert [f["timestamp_sec"] for f in frames] == [0, 0.5, 1, 1.5]
    assert [f["frame_index"] for f in frames] == [0, 1, 2, 3]
    assert [f["source_sha256"] for f in frames] == [hashlib.sha256(raw).hexdigest()] * 4
    assert "ALPHA" in {w["text"] for w in frames[0]["text_boxes"]}
    assert "BRAVO" in {w["text"] for w in frames[-1]["text_boxes"]}
    assert frames[0]["frame_sha256"] != frames[-1]["frame_sha256"]
    for frame in frames:
        assert frame["timestamp_time_base"] and frame["timestamp_ticks"] is not None
        check_preview(frame)
    assert reply["visual_coverage"]["sampled_frames"] == 4
    assert reply["visual_coverage"]["sample_span_sec"] == 1.5
    assert reply["visual_coverage"]["longest_sample_gap_sec"] == 0.5


def test_visible_scene_cut_prevents_track_id_carryover():
    images = []
    for value in [12, 18, 231, 245]:
        raw = io.BytesIO()
        Image.new("L", (96, 64), value).save(raw, "PNG")
        images.append(raw.getvalue())
    evidence = [
        FrameEvidence(source_sha256="a" * 64, frame_sha256="b" * 64, width=96, height=64,
                      frame_index=index, timestamp_sec=index / 2, ocr_status="no_text",
                      objects_status="ok", pose_status="not_requested", object_boxes=[
                          LocalizedObject(category="person", box=(0.3, 0.2, 0.6, 0.9), engine_score=0.9),
                      ])
        for index in range(4)
    ]
    coverage = _associate(evidence, images)
    ids = [row.object_boxes[0].track_id for row in evidence]
    assert ids[0] == ids[1] and ids[2] == ids[3] and ids[0] != ids[2]
    assert coverage.visual_discontinuity_frames == [2]
    assert coverage.anonymous_track_count == 2 and coverage.tracked_detections == 4


def test_opt_in_tracking_profile_uses_more_source_timestamps(monkeypatch, tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe") or not shutil.which("prlimit"):
        pytest.skip("Install optional video runtime")
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    clip = tmp_path / "cadence.mp4"
    made = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x96:r=12:d=2.4",
         "-an", "-c:v", "libx264", "-threads", "1", "-movflags", "+faststart", str(clip)],
        capture_output=True, timeout=12,
    )
    if b"Unknown encoder" in made.stderr:
        pytest.skip("Install optional libx264 encoder for test")
    assert made.returncode == 0, made.stderr
    raw = clip.read_bytes()
    common = {"kind": "video_file", "filename": clip.name, "analyze_objects_and_pose": False}
    baseline = post(raw, {**common, "analysis": "timeline"})
    dense = post(raw, {**common, "analysis": "tracking"})
    assert dense["processing_status"] == "timeline_analyzed", dense
    assert baseline["visual_coverage"]["sampling_profile"] == "timeline"
    assert dense["visual_coverage"]["sampling_profile"] == "tracking"
    assert dense["visual_coverage"]["sampled_frames"] == 16 > baseline["visual_coverage"]["sampled_frames"]
    assert dense["visual_coverage"]["longest_sample_gap_sec"] < baseline["visual_coverage"]["longest_sample_gap_sec"]
    assert (dense["visual_coverage"]["source_width"], dense["visual_coverage"]["source_height"]) == (160, 96)
    for row in dense["visual_evidence"]:
        ticks, timescale = map(int, row["timestamp_time_base"].split("/"))
        assert row["timestamp_sec"] == pytest.approx(row["timestamp_ticks"] * ticks / timescale)


def test_pose_and_anonymous_tracks_on_clip_of_actual_person(monkeypatch, tmp_path):
    reference = os.getenv("PHAROS_VISION_TEST_IMAGE")
    if not reference or not all(os.getenv(name) for name in ("PHAROS_LOCAL_OBJECT_MODEL", "PHAROS_LOCAL_POSE_MODEL")):
        pytest.skip("Provision the official validation photo and both pinned visual models")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("ffprobe") or not shutil.which("prlimit"):
        pytest.skip("Install optional video runtime")
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    original = Path(reference).read_bytes()
    assert hashlib.sha256(original).hexdigest() == "c8a830ed683c0276d713dd5aeda28f415f10cd6291972084a40d0d8b934ed62b"
    with Image.open(io.BytesIO(original)) as image:
        rgb = image.convert("RGB")
    rgb.thumbnail((580, 350))
    sequence = io.BytesIO()
    for pos in (10, 31, 50, 66):
        frame = Image.new("RGB", (672, 384), (115, 115, 115))
        frame.paste(rgb, (pos, 12))
        frame.save(sequence, "PNG")
    clip = tmp_path / "pedestrian-review.mp4"
    made = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", "2", "-c:v", "png",
         "-i", "pipe:0", "-an", "-c:v", "libx264", "-threads", "1", "-movflags", "+faststart", str(clip)],
        input=sequence.getvalue(), capture_output=True, timeout=12,
    )
    if b"Unknown encoder" in made.stderr:
        pytest.skip("Install optional libx264 encoder for test")
    assert made.returncode == 0, made.stderr
    result = post(clip.read_bytes(), {"kind": "video_file", "filename": clip.name, "analysis": "timeline",
                                     "include_annotated_preview": True})
    assert result["track_scope"] == "anonymous_within_this_clip_only"
    assert result["needs_human"] and not result["authoritative_use"]
    observations = []
    for row in result["visual_evidence"]:
        assert (row["objects_status"], row["pose_status"]) == ("ok", "ok"), row
        assert row["object_model_sha256"] and row["pose_model_sha256"]
        person = next(candidate for candidate in row["object_boxes"] if candidate["category"] == "person")
        observations.append(person["track_id"])
        assert row["body_poses"]
        pose = row["body_poses"][0]
        assert pose["corroboration"] == "object_detector_person_box"
        assert pose["anonymous_track_id"] == person["track_id"]
        assert {"left_shoulder", "right_shoulder", "left_knee"} <= {item["name"] for item in pose["landmarks"]}
        assert not any("eye" in item["name"] or "nose" in item["name"] for item in pose["landmarks"])
        check_preview(row)
    assert len(observations) == 4 and observations[0] and len(set(observations)) == 1
