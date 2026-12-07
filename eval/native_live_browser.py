"""Optional real Chromium + Pharos smoke test with synthetic hardware, native codecs and local models.

Run via an install of Playwright that has access to system Chromium. Pass the Python
from the locked Pharos environment separately. No physical devices or external media
services are used. Executing in a loopback-only network namespace is recommended.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, HTTPSHandler, build_opener

from playwright.sync_api import Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/api/tools/ingest-jobsite-media"
# Test-only credential; the server listens on loopback with temporary storage.
TEST_TOKEN = "local-browser-test-key-ephemeral-only-40"
DEVICE_PROBE = """
(() => {
  window.pharosTestDevices = { streams: [], constraints: [], deny: false };
  const media = navigator.mediaDevices;
  if (!media) return;
  const real = media.getUserMedia.bind(media);
  media.getUserMedia = async (constraints) => {
    window.pharosTestDevices.constraints.push(constraints);
    if (window.pharosTestDevices.deny) throw new DOMException("Test denial", "NotAllowedError");
    const stream = await real(constraints);
    window.pharosTestDevices.streams.push(stream);
    return stream;
  };
})();
"""


def _run(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True, timeout=30)


def fixtures(root: Path, picture: Path) -> tuple[Path, Path]:
    video, audio = root / "synthetic-camera.y4m", root / "synthetic-mic.wav"
    _run(
        "ffmpeg", "-v", "error", "-loop", "1", "-i", str(picture),
        "-vf", "scale=640:360:force_original_aspect_ratio=decrease,"
        "pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=15",
        "-t", "4", "-pix_fmt", "yuv420p", "-threads", "1", str(video),
    )
    _run(
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i",
        "flite=text=go forward ten meters and check the panel",
        "-af", "adelay=180,apad=pad_dur=0.25", "-ar", "48000", "-ac", "1",
        "-c:a", "pcm_s16le", str(audio),
    )
    return video, audio


def _string_digest(b64: str) -> str:
    return hashlib.sha256(base64.b64decode(b64, validate=True)).hexdigest()


def assess(body: dict, media: dict) -> dict:
    assert body["needs_human"] is True and body["authoritative_use"] is False
    assert body["meta"]["cost_usd"] == 0
    digest = _string_digest(media["content_base64"])
    assert body["sources"][0]["sha256"] == digest
    summary = {
        "type": media["kind"],
        "analysis": media.get("analysis"),
        "processing_status": body["processing_status"],
        "compute_ms": body["meta"]["latency_ms"],
    }
    if media["kind"] == "audio_file":
        assert body["processing_status"] == "speech_transcribed", summary
        assert body["speech_engine"] == "whisper.cpp"
        obs = body["observations"]
        assert obs
        for row in obs:
            assert row["source_sha256"] == digest and row["source_text_verified"] is False
            assert 0 <= row["start_sec"] < row["end_sec"] <= body["duration_sec"]
        phrase = " ".join(row["text"] for row in obs)
        assert any(word in phrase.lower() for word in ("forward", "panel")), phrase
        summary.update(words=phrase, duration_sec=body["duration_sec"])
    else:
        frames = body["visual_evidence"]
        assert frames
        if media["kind"] == "video_file":
            assert len(frames) >= 3, summary
            assert body["track_scope"] == "anonymous_within_this_clip_only"
            assert [f["timestamp_sec"] for f in frames] == sorted({f["timestamp_sec"] for f in frames})
            assert body["visual_coverage"]["anonymous_track_count"] >= 1
            limit = 16 if media["analysis"] == "tracking" else 8
            assert len(frames) <= limit
            summary["longest_gap_sec"] = body["visual_coverage"]["longest_sample_gap_sec"]
            summary["tracks"] = body["visual_coverage"]["anonymous_track_count"]
            assert all(f["timestamp_ticks"] is not None and f["timestamp_time_base"] for f in frames)
        for frame in frames:
            assert frame["source_sha256"] == digest
            assert _string_digest(frame["annotated_preview_base64"]) == frame["annotated_preview_sha256"]
        summary.update(
            samples=len(frames),
            object_boxes=sum(len(f["object_boxes"]) for f in frames),
            poses=sum(len(f["body_poses"]) for f in frames),
        )
        assert summary["object_boxes"] >= 1
    return summary


def exercise(
    page: Page, url: str, private: bool, picture: Path, wait_before_stop_ms: int,
    modes: tuple[str, ...],
) -> dict:
    expected_kinds = {
        "Camera and microphone": {"audio_file", "video_file"},
        "Camera only": {"video_file"},
        "Microphone only": {"audio_file"},
    }
    cross_origin: list[str] = []
    page.context.route(
        "**/*", lambda route: route.continue_()
        if route.request.url.startswith(url + "/")
        else (cross_origin.append(route.request.url.split(":", 1)[0]), route.abort()),
    )
    page.add_init_script(DEVICE_PROBE)
    page.set_default_timeout(12_000)
    page.goto(url, wait_until="domcontentloaded")
    page.get_by_role("button", name="Jobsite media", exact=False).first.click()
    start = page.get_by_role("button", name="Start live capture", exact=True)
    stop = page.get_by_role("button", name="Stop live capture", exact=True)
    if private:
        # Entered only after the unauthenticated server denies the capability probe.
        # An unauthenticated page must never open physical capture.
        expect(start).to_be_disabled()
        assert page.evaluate("window.pharosTestDevices.constraints.length") == 0
        page.get_by_label("Private access token").fill(TEST_TOKEN)
        page.get_by_role("button", name="Connect private media").click()
    expect(start).to_be_enabled(timeout=12_000)
    # Inject a browser denial, without substituting the recording implementation.
    denied_uploads = []
    def on_denied_request(r):
        if r.method == "POST" and r.url == url + ENDPOINT:
            denied_uploads.append(True)

    page.on("request", on_denied_request)
    page.evaluate("window.pharosTestDevices.deny = true")
    start.click()
    expect(page.get_by_text("Camera or microphone permission was denied", exact=False)).to_be_visible()
    expect(start).to_be_enabled()
    assert page.evaluate("window.pharosTestDevices.streams.length") == 0
    assert denied_uploads == []
    page.evaluate("window.pharosTestDevices.deny = false")
    page.remove_listener("request", on_denied_request)
    captured = []
    for mode in modes:
        print(f"Exercising {mode} against {'private HTTPS' if private else 'local HTTP'}", file=sys.stderr, flush=True)
        exchange = []

        def listen(response):
            if response.request.method == "POST" and response.url == url + ENDPOINT:
                exchange.append(response)

        page.on("response", listen)
        page.get_by_label("Capture mode").select_option(label=mode)
        if mode != "Microphone only":
            profile = "Dense anonymous tracking" if mode == "Camera only" else "Faster timeline"
            page.get_by_label("Live video analysis").select_option(label=profile)
        start.click()
        expect(stop).to_be_enabled(timeout=12_000)
        page.wait_for_function(
            "() => window.pharosTestDevices.streams.some(s => s.active)",
            timeout=12_000,
        )
        # Real browser capture needs to collect actual synthetic-source samples.
        page.wait_for_timeout(wait_before_stop_ms)
        stop.click()
        page.wait_for_function(
            "window.pharosTestDevices.streams.every(s => s.getTracks().every(t => t.readyState === 'ended'))",
            timeout=10_000,
        )
        cutoff = time.monotonic() + 85
        observed = {}
        transcript = []
        visual_snapshot = False
        while time.monotonic() < cutoff and observed.keys() != expected_kinds[mode]:
            page.wait_for_timeout(150)
            while exchange:
                response = exchange.pop(0)
                request = response.request
                media = request.post_data_json["media"]
                if private:
                    assert request.header_value("authorization") == "Bearer " + TEST_TOKEN
                else:
                    assert request.header_value("authorization") is None
                assert response.ok, response.status
                body = response.json()
                # A final very short partial segment may explicitly abstain.
                if body["processing_status"] in {"no_speech", "no_audio", "too_short"}:
                    continue
                if media["kind"] in observed:
                    continue
                observed[media["kind"]] = assess(body, media)
                if media["kind"] == "audio_file":
                    transcript.extend(row["text"] for row in body["observations"])
                else:
                    visual_snapshot = True
        page.remove_listener("response", listen)
        assert observed.keys() == expected_kinds[mode], (mode, observed)
        if transcript:
            expect(page.get_by_text(transcript[0], exact=False).last).to_be_visible(timeout=8_000)
        if visual_snapshot:
            expect(page.locator('img[src^="data:image/jpeg;base64,"]').first).to_be_visible(timeout=8_000)
        # Let bounded job processing settle before changing source mode.
        expect(start).to_be_enabled(timeout=60_000)
        constraints = page.evaluate("window.pharosTestDevices.constraints.at(-1)")
        assert bool(constraints["audio"]) == ("audio_file" in observed)
        assert bool(constraints["video"]) == ("video_file" in observed)
        captured.append({"mode": mode, "results": list(observed.values())})

    with page.expect_response(
        lambda r: r.request.method == "POST" and r.url == url + ENDPOINT, timeout=30_000,
    ) as upload:
        page.locator("input[type=file]").set_input_files(picture)
        page.get_by_role("button", name="Analyze upload", exact=True).click()
    response = upload.value
    assert response.ok, response.status
    upload_result = assess(response.json(), response.request.post_data_json["media"])
    audio_player = page.locator('audio[aria-label="Original audio recording"]').first
    original_video = page.locator('video[aria-label="Original video recording"]').first
    # The original clips are kept as browser-local object URLs, not an app history.
    players = [
        player for kind, player in (("audio_file", audio_player), ("video_file", original_video))
        if any(kind in expected_kinds[m] for m in modes)
    ]
    for player in players:
        player.wait_for(state="attached")
        original = player.get_attribute("src")
        assert original and original.startswith("blob:" + url)
    page.get_by_role("button", name="Clear results", exact=True).click()
    expect(page.locator('audio[aria-label="Original audio recording"]')).to_have_count(0)
    expect(page.locator('video[aria-label="Original video recording"]')).to_have_count(0)
    assert not cross_origin, cross_origin
    assert page.evaluate(
        "Object.values(localStorage).concat(Object.values(sessionStorage)).every("
        "s => !s.includes(" + json.dumps(TEST_TOKEN) + "))"
    )
    return {
        "capture": captured, "upload": upload_result, "outbound_requests": 0,
        "devices_released": True, "originals_released_on_clear": True, "denied_permission_submitted_nothing": True,
    }


def proof(args, scratch: Path, browser, mode: str) -> dict:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server_dir = scratch / mode
    server_dir.mkdir(mode=0o700)
    env = {**os.environ, "PHAROS_NATIVE_MEDIA": mode, "PHAROS_LLM_PROVIDER": "none",
           "PHAROS_DB": str(server_dir / "local.sqlite")}
    for k in ("PHAROS_API_TOKEN_DIGESTS", "PHAROS_API_TENANT_DIR", "PHAROS_PRIVATE_AUDIT_PATH"):
        env.pop(k, None)
    private = mode == "private"
    suffix = []
    if private:
        cert, key = server_dir / "cert.pem", server_dir / "key.pem"
        _run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert))
        suffix = ["--ssl-keyfile", str(key), "--ssl-certfile", str(cert)]
        env["PHAROS_API_TOKEN_DIGESTS"] = json.dumps(
            {"browser": hashlib.sha256(TEST_TOKEN.encode()).hexdigest()}
        )
        env["PHAROS_API_TENANT_DIR"] = str(server_dir / "tenants")
    url = f"{'https' if private else 'http'}://127.0.0.1:{port}"
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl._create_unverified_context()))
    with (server_dir / "api.log").open("w+") as log, subprocess.Popen(
        [str(args.python), "-m", "uvicorn", "pharos.api:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log", *suffix],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
    ) as process:
        try:
            for _ in range(100):
                try:
                    with opener.open(url + "/api/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    if process.poll() is not None:
                        raise RuntimeError("Pharos exited before readiness") from None
                    time.sleep(0.15)
            else:
                raise TimeoutError("Pharos did not start")
            context = browser.new_context(ignore_https_errors=private)
            try:
                return exercise(
                    context.new_page(), url, private, args.picture, args.capture_ms,
                    tuple(args.modes),
                )
            finally:
                context.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
            log.flush()
            if process.returncode not in (0, -15):
                log.seek(0)
                print(log.read()[-4000:])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", type=Path, required=True, help="Locked Pharos venv's interpreter")
    parser.add_argument("--picture", type=Path, required=True, help="Authorized fixture showing a visible full body")
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    parser.add_argument("--capture-ms", type=int, default=4_500)
    parser.add_argument("--profiles", nargs="+", choices=("local", "private"), default=["local", "private"])
    parser.add_argument("--modes", nargs="+", default=["Camera and microphone", "Camera only", "Microphone only"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    args.python = args.python.absolute()
    args.picture = args.picture.resolve()
    with tempfile.TemporaryDirectory(prefix="pharos-live-e2e-") as folder, sync_playwright() as playwright:
        scratch = Path(folder)
        video, audio = fixtures(scratch, args.picture)
        browser = playwright.chromium.launch(executable_path=args.chromium, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            f"--use-file-for-fake-video-capture={video}", f"--use-file-for-fake-audio-capture={audio}",
            "--disable-background-networking", "--disable-dev-shm-usage",
        ])
        try:
            report = {"browser": browser.version, "input": "synthetic hardware fixtures, real browser encoders",
                      "profiles": {mode: proof(args, scratch, browser, mode) for mode in args.profiles}}
        finally:
            browser.close()
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")


if __name__ == "__main__":
    main()
