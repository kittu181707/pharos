"""Real FFmpeg clips through loopback REST, stdio and the private HTTP boundary."""

import asyncio
import base64
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pharos.api import app
from pharos.server import authenticated_http_app

URL = "/api/tools/ingest-jobsite-media"


def _add(media, raw):
    return {"media": {**media, "content_base64": base64.b64encode(raw).decode()}}


def _ffmpeg(*args):
    exe = shutil.which("ffmpeg")
    if not exe:
        pytest.skip("Install FFmpeg for native media smoke tests")
    out = subprocess.run([exe, "-hide_banner", "-loglevel", "error", *args],
                         capture_output=True, timeout=12)
    if out.returncode and any(message in out.stderr for message in [b"Unknown encoder", b"No such filter"]):
        pytest.skip("Installed FFmpeg lacks the synthetic fixture encoder")
    assert out.returncode == 0, out.stderr
    return out.stdout


@pytest.fixture
def video_sample(tmp_path):
    if not shutil.which("ffprobe") or not shutil.which("prlimit"):
        pytest.skip("Install FFprobe and prlimit for native video")
    path = tmp_path / "synthetic-site.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=128x96:rate=2", "-an", "-frames:v", "3",
            "-c:v", "libx264", "-threads", "1", "-movflags", "+faststart", str(path))
    raw = path.read_bytes()
    return _add({"kind": "video_file", "filename": path.name, "frame_index": 1}, raw), hashlib.sha256(raw).hexdigest()


@pytest.fixture
def speech_sample(tmp_path):
    if importlib.util.find_spec("pocketsphinx") is None:
        pytest.skip("Install the locked media extra for native speech")
    path = tmp_path / "synthetic-site.wav"
    _ffmpeg("-f", "lavfi", "-i", "flite=text=go forward ten meters", "-af", "adelay=300,apad=pad_dur=1",
            "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(path))
    raw = path.read_bytes()
    return _add({"kind": "audio_file", "filename": path.name}, raw), hashlib.sha256(raw).hexdigest()


def _check_video(body, digest):
    assert body["status"] == "needs_human" and body["processing_status"] == "frame_decoded"
    assert body["needs_human"] and not body["authoritative_use"] and body["confidence"] == 0
    source, = body["sources"]
    frame = base64.b64decode(body["frame_preview_base64"])
    assert frame.startswith(b"\x89PNG\r\n\x1a\n")
    assert source["sha256"] == digest and source["frame_index"] == 1
    assert source["frame_sha256"] == hashlib.sha256(frame).hexdigest()


def _check_speech(body, digest):
    assert body["status"] == "needs_human" and body["processing_status"] == "speech_transcribed"
    assert body["needs_human"] and not body["authoritative_use"] and body["confidence"] == 0
    assert body["sources"][0]["sha256"] == digest
    assert body["duration_sec"] > 0 and body["observations"]
    assert "forward" in " ".join(row["text"].lower() for row in body["observations"])
    for row in body["observations"]:
        assert row["source_sha256"] == digest and not row["source_text_verified"]
        assert 0 <= row["start_sec"] < row["end_sec"] <= body["duration_sec"]


def _private_request(rest, key, params, method="tools/call"):
    return rest.post("/mcp", headers={
        "Authorization": "Bearer " + key,
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-03-26",
    }, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def test_local_rest_and_stdio_use_real_video_and_speech(monkeypatch, video_sample, speech_sample):
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40001)) as rest:
        for check, (payload, digest) in zip((_check_video, _check_speech), (video_sample, speech_sample), strict=True):
            response = rest.post(URL, json=payload)
            assert response.status_code == 200, response.text
            check(response.json(), digest)
            assert response.headers["cache-control"] == "no-store"

    async def perform():
        params = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"], env=dict(os.environ))
        async with stdio_client(params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            assert "ingest_jobsite_media" in {t.name for t in (await session.list_tools()).tools}
            for check, (payload, digest) in zip((_check_video, _check_speech), (video_sample, speech_sample), strict=True):
                reply = await session.call_tool("ingest_jobsite_media", {"request": payload})
                assert not reply.isError
                check(reply.structuredContent, digest)

    asyncio.run(perform())


def test_cloud_profile_same_feature_behind_api_and_mcp_auth(monkeypatch, tmp_path, video_sample, speech_sample):
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "private")
    key = "k" * 50
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps(
        {"media": hashlib.sha256(key.encode()).hexdigest()}
    ))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path / "api"))
    protected = authenticated_http_app({"media": key}, tmp_path / "mcp", allowed_hosts=["testserver"])
    with TestClient(app) as rest, TestClient(protected) as mcp:
        for check, (payload, digest) in zip((_check_video, _check_speech), (video_sample, speech_sample), strict=True):
            assert rest.post(URL, json=payload).status_code == 401
            r = rest.post(URL, json=payload, headers={"Authorization": "Bearer " + key})
            assert r.status_code == 200, r.text
            check(r.json(), digest)
            rpc = {"name": "ingest_jobsite_media", "arguments": {"request": payload}}
            assert _private_request(mcp, "z" * 50, rpc).status_code == 401
            reply = _private_request(mcp, key, rpc)
            assert reply.status_code == 200, reply.text
            check(reply.json()["result"]["structuredContent"], digest)


def test_media_disabled_public_guard_and_redacted_json(monkeypatch):
    monkeypatch.delenv("PHAROS_NATIVE_MEDIA", raising=False)
    payload = {"media": {"kind": "audio_file", "content_base64": "NOT_FOR_ERROR"}}
    with TestClient(app) as client:
        assert client.post(URL, json=payload).status_code == 503
        monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "private")
        assert client.post(URL, json=payload).status_code == 403
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "local")
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 40001)) as client:
        invalid = client.post(URL, json=payload)
        assert invalid.status_code == 422 and "NOT_FOR_ERROR" not in invalid.text
        assert client.post(URL, headers={"Origin": "https://outside.invalid"}, json=payload).status_code == 403
