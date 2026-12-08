"""Review-only native Whisper acceptance; actual backend proof is opt-in."""
import hashlib
import io
import os
import shutil
import signal
import subprocess
import wave
from types import SimpleNamespace

import pytest

from pharos.whisper_speech import _decode, _segments, _trim_digital_lead, transcribe_whisper_audio


def _wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    return buf.getvalue()


def test_leading_digital_padding_is_trimmed_without_changing_original_timeline():
    # The leading zero byte of the first nonzero int16 sample is not silence.
    active = b"\x00\x01" * 400
    pcm = b"\x00\x00" * 14400 + active
    retained, offset = _trim_digital_lead(pcm)
    assert offset == pytest.approx(0.82)
    assert retained == b"\x00\x00" * 1280 + active
    quietly_active = b"\x01\x00" * 14400 + active
    assert _trim_digital_lead(quietly_active) == (quietly_active, 0)
    json_out = b'{"transcription":[{"offsets":{"from":0,"to":1000},"text":"review-only"}]}'
    seg, = _segments(json_out, 1.45, offset)
    assert seg.start_sec == pytest.approx(0.82)
    assert seg.end_sec == 1.45


def test_whisper_validates_source_and_never_guesses_from_unprovisioned_runtime(monkeypatch):
    monkeypatch.delenv("PHAROS_WHISPER_CLI", raising=False)
    nonempty = _wav(b"\x01\x00" * 16_000)
    result = transcribe_whisper_audio(nonempty)
    assert result.status == "unavailable" and not result.segments
    assert result.source_sha256 == hashlib.sha256(nonempty).hexdigest()
    assert result.engine == "whisper.cpp" and not result.independently_verified
    assert transcribe_whisper_audio(nonempty, "mp3").status == "invalid_audio"
    assert transcribe_whisper_audio(nonempty, "webm").status == "invalid_audio"
    assert transcribe_whisper_audio(b"not-an-audio-container").status == "invalid_audio"


def test_review_metadata_distinguishes_silence_without_running_a_recognizer(monkeypatch):
    monkeypatch.delenv("PHAROS_WHISPER_CLI", raising=False)
    silence = _wav(b"\x00\x00" * 16_000)
    result = transcribe_whisper_audio(silence)
    assert result.status == "no_speech" and result.duration_sec == 1
    assert result.source_sha256 == hashlib.sha256(silence).hexdigest()
    assert not result.segments and not result.independently_verified


def test_worker_reports_cpu_budget_exhaustion_as_timeout(monkeypatch, capsys):
    resource = pytest.importorskip("resource")
    monkeypatch.setattr(resource, "setrlimit", lambda *_: None)
    monkeypatch.setattr("pharos.whisper_speech._trusted_local_file", lambda *_, **__: True)
    monkeypatch.setattr("pharos.whisper_speech.sys.stdin", SimpleNamespace(buffer=io.BytesIO(b"\x01\x00" * 16000)))
    monkeypatch.setattr("pharos.whisper_speech.subprocess.run", lambda *_, **__: SimpleNamespace(
        returncode=-signal.SIGXCPU,
    ))
    _decode("pcm", "/trusted/cli", "/trusted/model", "", "")
    assert capsys.readouterr().out.strip() == '{"status": "timeout"}'


@pytest.mark.parametrize(("format", "codec_args"), [
    ("wav", ("-ar", "16000", "-ac", "1", "-f", "s16le")),
    ("mp3", ("-c:a", "libmp3lame", "-f", "mp3")),
    ("webm", ("-c:a", "libopus", "-f", "webm")),
    ("mp4", ("-c:a", "aac", "-movflags", "empty_moov+frag_keyframe", "-f", "mp4")),
])
def test_provisioned_backend_recognizes_synthetic_speech_with_timestamps(monkeypatch, format, codec_args):
    required = ("PHAROS_WHISPER_CLI", "PHAROS_WHISPER_MODEL",
                "PHAROS_WHISPER_CLI_SHA256", "PHAROS_WHISPER_MODEL_SHA256")
    if not all(os.environ.get(key) for key in required):
        pytest.skip("Pinned local whisper.cpp executable and weights not provisioned")
    ffmpeg = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if ffmpeg is None:
        pytest.skip("Optional local synthetic speech generator is absent")
    filters = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, timeout=5, check=True)
    if b"flite" not in filters.stdout:
        pytest.skip("Local FFmpeg lacks its synthetic-speaker filter")
    if format == "mp4":
        protocols = subprocess.run([ffmpeg, "-hide_banner", "-protocols"], capture_output=True, timeout=5, check=True)
        if b"fd" not in protocols.stdout.split(b"Output:")[0].split():
            pytest.skip("FFmpeg lacks seekable fd input support")
    pcm = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "flite=text=go forward ten meters:voice=slt", "-af", "apad=pad_dur=0.5",
         *codec_args, "pipe:1"],
        capture_output=True, check=False, timeout=8,
    )
    if pcm.returncode and format != "wav" and b"Unknown encoder" in pcm.stderr:
        pytest.skip("Optional local FFmpeg fixture encoder unavailable")
    assert pcm.returncode == 0, pcm.stderr
    raw = _wav(pcm.stdout) if format == "wav" else pcm.stdout
    result = transcribe_whisper_audio(raw, format)
    assert result.status == "review_only" and result.duration_sec
    assert result.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert not result.independently_verified and result.engine == "whisper.cpp"
    assert result.model_version and result.model_version.split("@")[0] in {
        "ggml-tiny.en", "ggml-base.en", "ggml-small.en-q5_1",
    }
    assert any({"forward", "ten", "meters", "10"} & set(row.text.lower().split()) for row in result.segments)
    assert all(0 <= row.start_sec < row.end_sec <= result.duration_sec for row in result.segments)
    monkeypatch.setenv("PHAROS_WHISPER_MODEL_SHA256", "0" * 64)
    withheld = transcribe_whisper_audio(raw, format)
    assert withheld.status == "unavailable" and withheld.segments == ()


def test_provisioned_whisper_keeps_delayed_speech_on_original_timeline():
    required = ("PHAROS_WHISPER_CLI", "PHAROS_WHISPER_MODEL",
                "PHAROS_WHISPER_CLI_SHA256", "PHAROS_WHISPER_MODEL_SHA256")
    if not all(os.environ.get(key) for key in required):
        pytest.skip("Pinned local whisper.cpp executable and weights not provisioned")
    ffmpeg = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if ffmpeg is None:
        pytest.skip("Optional local synthetic speech generator not installed")
    generated = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "flite=text=check the tag:voice=rms", "-af", "adelay=900,apad=pad_dur=0.8",
         "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"],
        capture_output=True, timeout=8, check=False,
    )
    if generated.returncode:
        pytest.skip("Local FFmpeg lacks its synthetic-speaker filter")
    raw = _wav(generated.stdout)
    result = transcribe_whisper_audio(raw)
    assert result.status == "review_only" and result.segments and result.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert result.duration_sec == len(generated.stdout) / 32000
    assert 0.81 <= result.segments[0].start_sec < result.segments[0].end_sec <= result.duration_sec


def test_pywhispercpp_fallback_verifies_model_sha_and_returns_timestamps(monkeypatch, tmp_path):
    pytest.importorskip("pywhispercpp")
    model_file = tmp_path / "ggml-base.en.bin"
    model_file.write_bytes(b"fake-model-bytes")
    model_sha = hashlib.sha256(b"fake-model-bytes").hexdigest()
    monkeypatch.delenv("PHAROS_WHISPER_CLI", raising=False)
    monkeypatch.setenv("PHAROS_WHISPER_MODEL", str(model_file))
    monkeypatch.setenv("PHAROS_WHISPER_MODEL_SHA256", model_sha)
    monkeypatch.setitem(
        __import__("pharos.whisper_speech", fromlist=["_PINNED_MODELS"])._PINNED_MODELS,
        model_sha,
        "ggml-base.en@test",
    )

    class _FakeModel:
        def __init__(self, *_a, **_kw):
            pass

        def transcribe(self, _samples):
            return [SimpleNamespace(t0=10, t1=180, text=" Transformer T1 is 2500 kVA. ")]

    monkeypatch.setattr("pywhispercpp.model.Model", _FakeModel)
    raw = _wav(b"\x01\x00" * 32_000)
    res = transcribe_whisper_audio(raw)
    assert res.status == "review_only"
    assert res.model_version == "ggml-base.en@test"
    assert len(res.segments) == 1
    assert res.segments[0].start_sec == pytest.approx(0.10)
    assert res.segments[0].end_sec == pytest.approx(1.80)
    assert res.segments[0].text == "Transformer T1 is 2500 kVA."

    monkeypatch.setenv("PHAROS_WHISPER_MODEL_SHA256", "0" * 64)
    assert transcribe_whisper_audio(raw).status == "unavailable"
