"""Exercise the new typed tools through their MCP and HTTP entry points."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from pharos import api, public_vendor_discovery, server, video_pipeline
from test_public_vendor_discovery import _catalogue, _fetch


@pytest.fixture(params=["mcp", "http"])
def call(request):
    async def mcp_call(name, arguments):
        async with create_connected_server_and_client_session(server.mcp) as client:
            await client.initialize()
            return await client.call_tool(name, arguments)

    with TestClient(api.app) as http:
        def invoke(name, arguments, *, error=None):
            if request.param == "mcp":
                if name != "track_site_video":
                    arguments = {"request": arguments}
                result = asyncio.run(mcp_call(name, arguments))
                if error:
                    assert result.isError
                    text = result.content[0].text
                    payload = json.loads(text[text.index('{"error":'):])
                    assert payload["error"]["code"] == error
                    return
                assert not result.isError, result.content
                output = result.structuredContent
            else:
                route = name.replace("_", "-")
                result = http.post(f"/api/tools/{route}", json=arguments)
                if error:
                    assert 400 <= result.status_code < 500
                    assert result.json()["detail"]["code"] == error
                    return
                assert result.status_code == 200, result.text
                output = result.json()
            assert output["meta"]["latency_ms"] >= 0
            assert output["meta"]["model_calls"] == 0
            return output

        return invoke


@pytest.fixture
def media_file(monkeypatch, tmp_path):
    root = tmp_path / "media"
    root.mkdir()
    monkeypatch.setenv("PHAROS_MEDIA_ROOT", str(root))
    path = root / "site.mp4"
    path.touch()
    return path


def test_public_vendor_discovery_replays_recorded_sources(monkeypatch, call):
    def replay(request):
        return public_vendor_discovery.discover_public_vendors(request, fetch=_fetch, catalogue=_catalogue)

    monkeypatch.setattr(server, "_discover_public_vendors", replay)
    monkeypatch.setattr(api, "discover_public_vendors", replay)
    result = call("discover_public_vendors", {"category": "transformer", "region": "Malaysia", "offline": True})
    assert result["status"] == "candidates_found"
    assert result["candidates"][0]["legal_name"] == "EWT Transformer"
    assert {source["status"] for source in result["sources"]} == {"ok"}
    assert result["candidates"][0]["sources"][0]["retrieved_at"]


def test_public_vendor_discovery_offline_never_fetches(monkeypatch, call):
    def unexpected(*args):
        pytest.fail("offline vendor discovery accessed a live provider")

    monkeypatch.setattr(public_vendor_discovery, "_http_get", unexpected)
    monkeypatch.setattr(public_vendor_discovery, "_default_catalogue", unexpected)
    result = call("discover_public_vendors", {"category": "transformer", "offline": True})
    assert result["status"] == "unavailable_offline"
    assert result["candidates"] == []


def test_video_tracking_delegates_resolved_path(monkeypatch, call, media_file):
    monkeypatch.setattr(video_pipeline, "_import_optional", lambda _: object())

    def run(path, *, fps, context):
        assert path == media_file.resolve()
        assert fps == 1.5
        assert context == {"expected_trucks": 2}
        return video_pipeline.VideoPipelineResult(status="ok", frame_count=3)

    monkeypatch.setattr(video_pipeline, "run_video_pipeline", run)
    result = call("track_site_video", {"path": media_file.name, "fps": 1.5, "context": {"expected_trucks": 2}})
    assert result["status"] == "ok" and result["frame_count"] == 3


@pytest.mark.parametrize("missing", ["cv2", "mediapipe"])
def test_video_tracking_unavailable_without_optional_dependencies(monkeypatch, call, media_file, missing):
    monkeypatch.setattr(video_pipeline, "_import_optional", lambda module: None if module == missing else object())
    result = call("track_site_video", {"path": str(media_file)})
    assert result["status"] == "unavailable"
    assert result["install_hint"]


def test_video_tracking_rejects_paths_outside_media_root(call, media_file):
    outside = media_file.parent.parent / "outside.mp4"
    outside.touch()
    for path in ("../outside.mp4", str(outside)):
        call("track_site_video", {"path": path}, error="PERMISSION_DENIED")
    call("track_site_video", {"path": "missing.mp4"}, error="NOT_FOUND")
    call("track_site_video", {"path": media_file.name, "fps": 0}, error="INVALID_INPUT")


def test_ingest_site_media_returns_reviewable_facts(call):
    request = {"transcripts": [{"file": "site.txt", "text": "The doorway is 900 mm wide."}]}
    result = call("ingest_site_media", request)
    fact, = result["facts"]
    assert fact["value"] == 900 and fact["unit"] == "mm"
    assert fact["file"] == "site.txt" and fact["needs_human"] is True
    assert "900 mm" in fact["quote"]


def test_ingest_site_media_rejects_invalid_photo_base64(call):
    request = {"photos": [{"photo_id": "site", "content_base64": "%%%"}]}
    call("ingest_site_media", request, error="INVALID_INPUT")
