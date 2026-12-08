"""Live recorder-compatible media through the same bounded REST endpoint as uploads."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from fractions import Fraction

import pytest
from fastapi.testclient import TestClient

from pharos import video_frames
from pharos.api import app
from pharos.video_frames import VideoFrameError, extract_video_timeline

_CAPABILITIES = "/api/media/capabilities"
_INGEST = "/api/tools/ingest-jobsite-media"


def _generate(*args: str) -> bytes:
    executable = shutil.which("ffmpeg")
    if not executable or not shutil.which("ffprobe") or not shutil.which("prlimit"):
        pytest.skip("Native media integration needs FFmpeg, FFprobe and prlimit")
    result = subprocess.run([executable, "-nostdin", "-hide_banner", "-loglevel", "error", *args],
                            timeout=12, capture_output=True, check=False)
    if result.returncode and any(error in result.stderr for error in (b"Unknown encoder", b"No such filter")):
        pytest.skip("This FFmpeg build cannot generate the media fixture")
    assert result.returncode == 0, result.stderr
    return result.stdout


def _webm(seconds="4"):
    # No declared Duration, just the inline self-contained stream emitted by a
    # live-style muxer. Test deliberate long-tail coverage separately below.
    return _generate("-f", "lavfi", "-i", f"testsrc2=size=96x64:rate=24:duration={seconds}",
                     "-an", "-c:v", "libvpx", "-threads", "1", "-f", "webm", "-live", "1",
                     "-cluster_time_limit", "1000", "pipe:1")


def _unknown_cluster_sizes(raw: bytes) -> bytes:
    out = bytearray(raw)
    header_size, header_at = video_frames._ebml_number(raw, 4, ident=False)
    assert header_size
    segment, size_at = video_frames._ebml_number(raw, header_at + header_size, ident=True)
    assert segment == 0x18538067
    segment_size, cursor = video_frames._ebml_number(raw, size_at, ident=False)
    assert segment_size is None
    changed = 0
    while cursor < len(raw):
        element, size_at = video_frames._ebml_number(raw, cursor, ident=True)
        size, data_at = video_frames._ebml_number(raw, size_at, ident=False)
        assert size is not None
        if element == video_frames._CLUSTER:
            size_bytes = data_at - size_at
            out[size_at:data_at] = ((1 << (7 * size_bytes + 1)) - 1).to_bytes(size_bytes, "big")
            changed += 1
        cursor = data_at + size
    assert changed > 1
    return bytes(out)


def _video_payload(raw):
    return {"media": {
        "kind": "video_file", "filename": "camera.webm", "content_base64": base64.b64encode(raw).decode(),
        "analysis": "tracking", "include_annotated_preview": True, "analyze_objects_and_pose": False,
    }}


def test_capability_and_ingest_share_browser_origin_boundary(monkeypatch, tmp_path):
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40000)) as local:
        monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "disabled")
        disabled = local.get(_CAPABILITIES)
        assert disabled.status_code == 200 and disabled.json()["mode"] == "disabled"
        assert disabled.json()["authorized"] is False and not disabled.json()["audio_formats"]
        assert local.post(_INGEST, json={}).status_code == 503
        monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
        monkeypatch.setenv("PHAROS_NATIVE_SPEECH", "whisper")
        monkeypatch.delenv("PHAROS_WHISPER_CLI", raising=False)
        same_origin = {"Origin": "http://127.0.0.1:8000", "Sec-Fetch-Site": "same-origin"}
        allowed = local.get(_CAPABILITIES, headers=same_origin)
        assert allowed.status_code == 200 and allowed.headers["cache-control"] == "no-store"
        capabilities = allowed.json()
        assert capabilities["mode"] == "local" and capabilities["authorized"]
        assert capabilities["speech_configured"] is False
        assert "mp4" in capabilities["audio_formats"] and "webm" in capabilities["video_formats"]
        assert capabilities["max_tracking_seconds"] == 6
        assert local.post(_INGEST, headers=same_origin, json={}).status_code == 422
        for forged in (
            {"Origin": "http://127.0.0.1:5173"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Sec-Fetch-Site": "same-site"},
        ):
            assert local.get(_CAPABILITIES, headers=forged).status_code == 403
            assert local.post(_INGEST, headers=forged, json={}).status_code == 403
    with TestClient(app, base_url="https://pharos.example") as private:
        monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "private")
        assert private.get(_CAPABILITIES).status_code == 403
        key = "l" * 48
        monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({"operator": hashlib.sha256(key.encode()).hexdigest()}))
        monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path / "private"))
        assert private.get(_CAPABILITIES).status_code == 401
        headers = {"Authorization": "Bearer " + key, "Origin": "https://pharos.example"}
        assert private.get(_CAPABILITIES, headers=headers).json()["mode"] == "private"
        assert private.post(_INGEST, headers=headers, json={}).status_code == 422
        headers["Origin"] = "https://outside.invalid"
        assert private.get(_CAPABILITIES, headers=headers).status_code == 403
        assert private.post(_INGEST, headers=headers, json={}).status_code == 403


@pytest.mark.skipif(not hasattr(os, "memfd_create"), reason="Video timeline uses anonymous Linux descriptors")
def test_live_webm_without_container_duration_has_dense_exact_pts_and_rest_provenance(monkeypatch):
    raw = _unknown_cluster_sizes(_webm())
    standard = extract_video_timeline(raw)
    dense = extract_video_timeline(raw, profile="tracking")
    assert standard.duration_seconds is None
    assert len(standard.frames) == 4
    assert len(dense.frames) == 16 and dense.duration_seconds == pytest.approx(4, abs=0.03)
    assert dense.duration_source == "video_packet_timestamps"
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts", "-of", "json", "pipe:0"],
        input=raw, capture_output=True, check=True, timeout=5,
    )
    decoded_pts = [frame["pts"] for frame in json.loads(probe.stdout)["frames"]]
    assert len(decoded_pts) == 96
    assert all(decoded_pts[row.decoded_index] == row.pts for row in dense.frames)
    assert all(Fraction(row.time_base) * row.pts == Fraction(str(row.timestamp_seconds)) for row in dense.frames)

    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40000)) as client:
        response = client.post(_INGEST, json=_video_payload(raw))
        assert response.status_code == 200, response.text
        output = response.json()
    assert output["processing_status"] == "timeline_analyzed" and output["needs_human"]
    assert not output["authoritative_use"]
    assert output["duration_source"] == "video_packet_timestamps"
    digest = hashlib.sha256(raw).hexdigest()
    assert output["sources"][0]["sha256"] == digest
    assert [row["timestamp_ticks"] for row in output["visual_evidence"]] == [row.pts for row in dense.frames]
    assert all(row["source_sha256"] == digest for row in output["visual_evidence"])


@pytest.mark.skipif(not hasattr(os, "memfd_create"), reason="Video timeline uses anonymous Linux descriptors")
def test_durationless_live_clip_is_rejected_if_late_tail_exceeds_tracking_budget():
    # The first 16 frames fit easily. Do not let the sampled output cap hide
    # the rest of the container or allow unverified clipping.
    with pytest.raises(VideoFrameError, match="six seconds"):
        extract_video_timeline(_webm("6.5"), profile="tracking")


@pytest.mark.skipif(importlib.util.find_spec("pocketsphinx") is None, reason="Install the optional speech extra")
def test_fragmented_aac_from_audio_recorder_uses_review_only_contract(monkeypatch):
    raw = _generate("-f", "lavfi", "-i", "flite=text=go forward ten meters",
                    "-af", "adelay=300,apad=pad_dur=1", "-c:a", "aac", "-movflags",
                    "frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1")
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    monkeypatch.setenv("PHAROS_NATIVE_SPEECH", "pocketsphinx")
    payload = {"media": {
        "kind": "audio_file", "filename": "microphone.mp4", "format": "mp4", "content_base64": base64.b64encode(raw).decode(),
    }}
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40000)) as client:
        response = client.post(_INGEST, json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["processing_status"] == "speech_transcribed" and result["needs_human"], result
    assert result["sources"][0]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["observations"] and not result["authoritative_use"]
    assert all(not row["source_text_verified"] for row in result["observations"])
    assert all(row["critical_readback_required"] for row in result["observations"])
