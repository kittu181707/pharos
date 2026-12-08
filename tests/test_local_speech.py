"""Local speech checks on generated audio, never uploaded to a service."""
import hashlib
import io
import shutil
import subprocess
import sys
import wave
from importlib.util import find_spec

import pytest

from pharos.local_speech import MAX_SECONDS, SAMPLE_RATE, _normalize_pcm, transcribe_audio, transcribe_pcm_wav


def _wav(pcm: bytes, *, rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as recording:
        recording.setnchannels(channels)
        recording.setsampwidth(2)
        recording.setframerate(rate)
        recording.writeframes(pcm)
    return out.getvalue()


def test_wav_limits_invalid_formats_and_silence():
    raw = _wav(b"\x00\x00" * SAMPLE_RATE)
    silent = transcribe_pcm_wav(raw)
    assert silent.status == "no_speech" and silent.duration_sec == 1
    assert silent.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert silent.segments == () and not silent.independently_verified
    for invalid in (b"not RIFF", raw[:-12], _wav(b"\x00\x00" * SAMPLE_RATE, rate=22_050),
                    _wav(b"\x00\x00" * SAMPLE_RATE, channels=3),
                    _wav(b"\x00\x00" * (SAMPLE_RATE * MAX_SECONDS + 1))):
        assert transcribe_pcm_wav(invalid).status == "invalid_audio"
    assert transcribe_audio(raw, "mp3").status == "invalid_audio"
    assert transcribe_audio(raw, "webm").status == "invalid_audio"
    assert transcribe_audio(raw, "mp4").status == "invalid_audio"
    assert transcribe_audio(b"\xff\xff\xff\xffftypisom    ", "mp4").status == "invalid_audio"


def test_missing_backend_keeps_audio_pending_without_guessing(monkeypatch):
    monkeypatch.setattr("pharos.local_speech.find_spec", lambda _: None)
    raw = _wav(b"\x01\x00" * SAMPLE_RATE)
    report = transcribe_pcm_wav(raw)
    assert report.status == "unavailable" and report.duration_sec == 1 and not report.segments


@pytest.fixture
def speech_generator():
    if sys.platform != "linux" or find_spec("pocketsphinx") is None:
        pytest.skip("Optional bounded local Linux PocketSphinx backend not installed")
    ffmpeg = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if ffmpeg is None:
        pytest.skip("Local FFmpeg fixture synthesizer not installed")
    filters = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, check=True, timeout=5)
    if b"flite" not in filters.stdout:
        pytest.skip("Local FFmpeg lacks synthetic-speaker filter")
    return ffmpeg


@pytest.mark.parametrize(("format", "codec_args"), [
    ("wav", ("-ar", "16000", "-ac", "1", "-f", "s16le")),
    ("mp3", ("-c:a", "libmp3lame", "-f", "mp3")),
    ("webm", ("-c:a", "libopus", "-f", "webm")),
])
def test_local_backend_transcribes_generated_speech_with_review_timestamps(speech_generator, format, codec_args):
    child = subprocess.run(
        [speech_generator, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "flite=text=go forward ten meters:voice=slt", "-af", "apad=pad_dur=1", *codec_args, "pipe:1"],
        capture_output=True, check=False, timeout=10,
    )
    if child.returncode and format != "wav" and b"Unknown encoder" in child.stderr:
        pytest.skip("Optional local FFmpeg fixture encoder unavailable")
    assert child.returncode == 0, child.stderr
    raw = _wav(child.stdout) if format == "wav" else child.stdout
    report = transcribe_audio(raw, format)
    assert report.status == "review_only", report
    assert report.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert report.duration_sec and 2.5 < report.duration_sec < 3.5
    assert report.language == "eng" and not report.independently_verified
    (segment,) = report.segments
    assert 0 < segment.start_sec < segment.end_sec <= report.duration_sec
    # PocketSphinx model/build variations can misrecognize parts of this
    # synthetic phrase. At least one relevant word must actually be heard.
    assert {"forward", "ten", "meters"} & set(segment.text.lower().split())


def test_compressed_audio_over_limit_is_not_silently_truncated(speech_generator):
    long = subprocess.run(
        [speech_generator, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "anullsrc=r=16000:cl=mono", "-t", "31", "-c:a", "libmp3lame", "-f", "mp3", "pipe:1"],
        capture_output=True, check=False, timeout=10,
    )
    if long.returncode and b"Unknown encoder" in long.stderr:
        pytest.skip("Optional local MP3 encoder unavailable")
    assert long.returncode == 0, long.stderr
    report = transcribe_audio(long.stdout, "mp3")
    assert report.status == "invalid_audio" and not report.segments


@pytest.mark.parametrize("rate", [44_100, 48_000])
def test_stereo_recorder_pcm_is_safely_resampled(speech_generator, rate):
    child = subprocess.run(
        [speech_generator, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "flite=text=go forward ten meters:voice=slt", "-af", "apad=pad_dur=1",
         "-ar", str(rate), "-ac", "2", "-f", "s16le", "pipe:1"],
        capture_output=True, check=True, timeout=10,
    )
    raw = _wav(child.stdout, rate=rate, channels=2)
    report = transcribe_pcm_wav(raw)
    assert report.status == "review_only" and report.duration_sec and 2.5 < report.duration_sec < 3.5
    assert report.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert {"forward", "ten", "meters"} & set(report.segments[0].text.lower().split())


@pytest.mark.parametrize("movflags", [None, "empty_moov+frag_keyframe"])
def test_aac_mp4_normalizes_seekable_and_fragmented_inputs(tmp_path, movflags):
    ffmpeg = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if ffmpeg is None or sys.platform != "linux":
        pytest.skip("Optional local Linux FFmpeg not installed")
    capabilities = subprocess.run(
        [ffmpeg, "-hide_banner", "-protocols"], capture_output=True, timeout=5, check=True,
    )
    if b"fd" not in capabilities.stdout.split(b"Output:")[0].split():
        pytest.skip("FFmpeg lacks seekable fd input support")
    output = tmp_path / "browser.m4a"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "sine=frequency=780:sample_rate=48000:duration=1",
         "-c:a", "aac", *(["-movflags", movflags] if movflags else []), "-f", "mp4", str(output)],
        capture_output=True, timeout=8, check=True,
    )
    data = output.read_bytes()
    if not movflags:
        assert data.index(b"moov") > data.index(b"mdat")
    pcm = _normalize_pcm(data, "mp4")
    assert pcm and 32_000 <= len(pcm) < 33_600 and any(pcm)
    assert _normalize_pcm(data[:64], "mp4") is None


def test_oversize_aac_duration_is_rejected_instead_of_silently_truncated(tmp_path):
    ffmpeg = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if ffmpeg is None or sys.platform != "linux":
        pytest.skip("Optional local Linux FFmpeg not installed")
    protocols = subprocess.run(
        [ffmpeg, "-hide_banner", "-protocols"], capture_output=True, timeout=5, check=True,
    )
    if b"fd" not in protocols.stdout.split(b"Output:")[0].split():
        pytest.skip("FFmpeg lacks seekable fd input support")
    output = tmp_path / "too-long.m4a"
    subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "anullsrc=r=16000:cl=mono:d=31", "-c:a", "aac", "-f", "mp4", str(output)],
        capture_output=True, timeout=8, check=True,
    )
    assert _normalize_pcm(output.read_bytes(), "mp4") is None
