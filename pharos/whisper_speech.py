"""Explicitly provisioned bounded whisper.cpp CPU backend for inline audio."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import wave
from dataclasses import asdict, dataclass
from importlib.util import find_spec
from math import isfinite
from pathlib import Path
from threading import BoundedSemaphore

if __package__ in {"", None}:  # installed worker invoked by trusted absolute path in isolated Python
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pharos.local_speech import (
    MAX_COMPRESSED_BYTES,
    MAX_SECONDS,
    SAMPLE_RATE,
    AudioFormat,
    SpeechResult,
    SpeechSegment,
    _normalize_pcm,
    _read_pcm,
    _valid_compressed_audio,
)

_ENGINE = "whisper.cpp"
_ENV = ("PHAROS_WHISPER_CLI", "PHAROS_WHISPER_MODEL", "PHAROS_WHISPER_CLI_SHA256", "PHAROS_WHISPER_MODEL_SHA256")
_HEX = re.compile(r"^[0-9a-f]{64}$")
_PCM_RATES = {16_000, 44_100, 48_000}
_MAX_PCM_BYTES = 48_000 * 2 * 2 * MAX_SECONDS
_MAX_OUTPUT_SEGMENTS = 30
_MAX_OUTPUT_CHARS = 400
_MIN_DIGITAL_LEAD_SAMPLES = SAMPLE_RATE // 5  # 200 ms, all-zero signed PCM samples only
_KEEP_DIGITAL_LEAD_SAMPLES = SAMPLE_RATE * 8 // 100  # 80 ms of context
_WALL_TIMEOUT = 23
_ENGINE_TIMEOUT = 16
_MAX_ENGINE_BYTES = 24 * 1024 * 1024
_MAX_MODEL_BYTES = 192_000_000
_MODEL_REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
_PINNED_MODELS = {
    "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f": f"ggml-tiny.en@{_MODEL_REVISION}",
    "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002": f"ggml-base.en@{_MODEL_REVISION}",
    "bfdff4894dcb76bbf647d56263ea2a96645423f1669176f4844a1bf8e478ad30": f"ggml-small.en-q5_1@{_MODEL_REVISION}",
}
_CONCURRENCY = BoundedSemaphore(1)
_NON_SPEECH = re.compile(r"\s*(?:\[[^\]]+\]|\([^)]*\)|[♪♩]+)\s*")


@dataclass(frozen=True)
class WhisperSpeechResult(SpeechResult):
    model_version: str | None = None


def _result(status, sha=None, duration=None, segments=(), model_version=None) -> WhisperSpeechResult:
    return WhisperSpeechResult(status, duration, segments, sha, engine=_ENGINE, model_version=model_version)


def _prepare(raw: bytes, format: AudioFormat) -> tuple[bytes, str, float | None] | None:
    if format == "wav":
        decoded = _read_pcm(raw)
        if decoded is None:
            return None
        pcm, rate, channels = decoded
        duration = len(pcm) / (rate * channels * 2)
        tag = "pcm" if rate == SAMPLE_RATE and channels == 1 else f"pcm-{rate}-{channels}"
        return pcm, tag, duration
    if _valid_compressed_audio(raw, format):
        return raw, format, None
    return None


def _verify_model_file(model_path: str, expected_sha: str) -> bool:
    if not model_path or expected_sha not in _PINNED_MODELS:
        return False
    path = Path(model_path)
    try:
        if not path.is_absolute() or not path.is_file():
            return False
        size = path.stat().st_size
        if not 0 < size <= _MAX_MODEL_BYTES:
            return False
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest() == expected_sha
    except OSError:
        return False


def _normalize_with_ffmpeg(raw: bytes, tag: str) -> bytes | None:
    if tag == "pcm":
        return raw
    executable = shutil.which("ffmpeg")
    if executable is None:
        return None
    if tag.startswith("pcm-"):
        _, rate, channels = tag.split("-")
        cmd = [
            executable, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "s16le", "-ar", rate, "-ac", channels, "-i", "pipe:0",
            "-vn", "-sn", "-dn", "-t", str(MAX_SECONDS), "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ]
    else:
        demuxer = {"mp3": "mp3", "webm": "matroska", "mp4": "mov"}.get(tag)
        if demuxer is None:
            return None
        cmd = [
            executable, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", demuxer, "-i", "pipe:0",
            "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", str(MAX_SECONDS), "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
        ]
    res = subprocess.run(cmd, input=raw, capture_output=True, timeout=_ENGINE_TIMEOUT, check=False)
    if res.returncode != 0 or not res.stdout:
        return None
    return res.stdout


def _transcribe_pywhispercpp(
    payload: bytes, tag: str, sha: str, duration: float | None, model_path: str, model_sha: str,
) -> WhisperSpeechResult:
    if find_spec("pywhispercpp") is None or not _verify_model_file(model_path, model_sha):
        return _result("unavailable", sha, duration)
    if not _CONCURRENCY.acquire(blocking=False):
        return _result("busy", sha, duration)
    try:
        pcm = _normalize_with_ffmpeg(payload, tag) if tag != "pcm" else payload
        if pcm is None or not 0 < len(pcm) <= SAMPLE_RATE * 2 * MAX_SECONDS or len(pcm) % 2:
            return _result("invalid_audio", sha, duration)
        measured = len(pcm) / (SAMPLE_RATE * 2)
        if not any(pcm):
            return _result("no_speech", sha, float(measured))
        trimmed, source_offset = _trim_digital_lead(pcm)
        import numpy as np
        from pywhispercpp.model import Model

        samples = np.frombuffer(trimmed, dtype=np.int16).astype(np.float32) / 32768.0
        whisper_model = Model(model_path, n_threads=2, print_progress=False, print_realtime=False)
        raw_segments = whisper_model.transcribe(samples)
        out: list[SpeechSegment] = []
        end_previous = 0.0
        for row in raw_segments:
            start = max(end_previous, source_offset + float(row.t0) / 100.0)
            end = min(measured, source_offset + float(row.t1) / 100.0)
            text = str(row.text).strip()
            if start >= end or not text or _NON_SPEECH.fullmatch(text) or len(text) > _MAX_OUTPUT_CHARS:
                continue
            out.append(SpeechSegment(start, end, text))
            end_previous = end
            if len(out) >= _MAX_OUTPUT_SEGMENTS:
                break
        return _result("review_only" if out else "no_speech", sha, float(measured), tuple(out), _PINNED_MODELS[model_sha])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        return _result("failed", sha, duration)
    finally:
        _CONCURRENCY.release()


def transcribe_whisper_audio(raw: bytes, format: AudioFormat = "wav") -> WhisperSpeechResult:
    """Opt-in local English ASR; never fetches assets, falls back or approves facts.

    Deployment provisions whisper-cli or pywhispercpp with a pinned model and
    expected SHA-256 values out of band. Unavailable results carry the shared speech extra hint.
    """
    prepared = _prepare(raw, format)
    if prepared is None:
        return _result("invalid_audio")
    payload, tag, duration = prepared
    sha = hashlib.sha256(raw).hexdigest()
    if duration is not None and not any(payload):
        return _result("no_speech", sha, duration)
    settings = [os.environ.get(name, "") for name in _ENV]
    cli, model, cli_sha, model_sha = settings
    if not cli:
        return _transcribe_pywhispercpp(payload, tag, sha, duration, model, model_sha)
    if (sys.platform != "linux" or not sys.executable or not Path(cli).is_absolute()
            or not Path(model).is_absolute() or not _HEX.fullmatch(cli_sha) or model_sha not in _PINNED_MODELS):
        return _result("unavailable", sha, duration)
    if not _CONCURRENCY.acquire(blocking=False):
        return _result("busy", sha, duration)
    try:
        # A process-group timeout also stops any local decoder grandchild.
        with subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--decode", tag, *settings],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}, start_new_session=True,
        ) as child:
            try:
                output, _ = child.communicate(payload, timeout=_WALL_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.communicate()
                return _result("timeout", sha, duration)
            if child.returncode:
                status = "timeout" if child.returncode == -signal.SIGXCPU else "failed"
                return _result(status, sha, duration)
        data = json.loads(output)
        status = data.get("status")
        if status in {"unavailable", "invalid_audio", "timeout", "failed"}:
            return _result(status, sha, duration)
        measured = data["duration_sec"]
        if (type(measured) not in {float, int} or not isfinite(measured)
                or not 0 < measured <= MAX_SECONDS or (duration is not None and abs(duration - measured) > 0.1)):
            raise ValueError("invalid duration from local Whisper worker")
        rows = data["segments"]
        if not isinstance(rows, list) or len(rows) > _MAX_OUTPUT_SEGMENTS:
            raise ValueError("invalid local Whisper segment count")
        previous = 0.0
        segments = []
        for row in rows:
            start, end, text = row["start_sec"], row["end_sec"], row["text"]
            if (type(start) not in {int, float} or type(end) not in {int, float}
                    or not isfinite(start) or not isfinite(end) or not previous <= start < end <= measured
                    or not isinstance(text, str) or not text.strip() or len(text) > _MAX_OUTPUT_CHARS):
                raise ValueError("invalid local Whisper segment")
            segments.append(SpeechSegment(float(start), float(end), text))
            previous = end
        return _result("review_only" if segments else "no_speech", sha, float(measured), tuple(segments), _PINNED_MODELS[model_sha])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return _result("failed", sha, duration)
    finally:
        _CONCURRENCY.release()


def _trusted_local_file(text: str, expected: str, limit: int, *, executable: bool = False) -> bool:
    path = Path(text)
    try:
        first = path.lstat()
        if (not path.is_absolute() or not stat.S_ISREG(first.st_mode)
                or not 0 < first.st_size <= limit or (executable and not os.access(path, os.X_OK))):
            return False
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode)
                    or (opened.st_dev, opened.st_ino, opened.st_size) != (first.st_dev, first.st_ino, first.st_size)):
                return False
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            final = os.fstat(stream.fileno())
        return digest == expected and (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) == (
            final.st_size, final.st_mtime_ns, final.st_ctime_ns,
        )
    except OSError:
        return False


def _trim_digital_lead(pcm: bytes) -> tuple[bytes, float]:
    """Cut only provable leading digital zeros; never infer silence from levels."""
    zero_bytes = len(pcm) - len(pcm.lstrip(b"\x00"))
    silent_samples = zero_bytes // 2  # 16-bit waveform, a lone zero byte is not a sample.
    if silent_samples < _MIN_DIGITAL_LEAD_SAMPLES or zero_bytes == len(pcm):
        return pcm, 0.0
    removed = silent_samples - _KEEP_DIGITAL_LEAD_SAMPLES
    return pcm[2 * removed:], removed / SAMPLE_RATE


def _segments(stdout: bytes, duration: float, source_offset: float = 0.0) -> list[SpeechSegment]:
    if not stdout or len(stdout) > 65_536:
        raise ValueError("unusable output size from local engine")
    data = json.loads(stdout)
    rows = data["transcription"]
    if not isinstance(rows, list):
        raise ValueError("missing local engine transcription")
    out = []
    end_previous = 0.0
    for row in rows:
        source_start, source_end = row["offsets"]["from"], row["offsets"]["to"]
        text = row["text"]
        if (type(source_start) is not int or type(source_end) is not int
                or not 0 <= source_start < source_end or not isinstance(text, str)):
            raise ValueError("invalid timestamps or text from local engine")
        start = max(end_previous, source_offset + source_start / 1000)
        end = min(duration, source_offset + source_end / 1000)
        text = text.strip()
        if start >= end or not text or _NON_SPEECH.fullmatch(text) or len(text) > _MAX_OUTPUT_CHARS:
            continue
        out.append(SpeechSegment(start, end, text))
        end_previous = end
        if len(out) >= _MAX_OUTPUT_SEGMENTS:
            break
    return out


def _decode(tag: str, cli: str, model: str, cli_sha: str, model_sha: str) -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (17, 18))
    resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024 * 1024,) * 2)
    if (not _trusted_local_file(cli, cli_sha, _MAX_ENGINE_BYTES, executable=True)
            or not _trusted_local_file(model, model_sha, _MAX_MODEL_BYTES)):
        print(json.dumps({"status": "unavailable"}))
        return
    if tag == "pcm":
        pcm = sys.stdin.buffer.read(SAMPLE_RATE * 2 * MAX_SECONDS + 1)
    else:
        limit = _MAX_PCM_BYTES if tag.startswith("pcm-") else MAX_COMPRESSED_BYTES
        pcm = _normalize_pcm(sys.stdin.buffer.read(limit + 1), tag)
        if pcm is None:
            return  # FFmpeg helper already supplied explicit status.
    if not 0 < len(pcm) <= SAMPLE_RATE * 2 * MAX_SECONDS or len(pcm) % 2:
        print(json.dumps({"status": "invalid_audio"}))
        return
    duration = len(pcm) / (SAMPLE_RATE * 2)
    if not any(pcm):
        print(json.dumps({"duration_sec": duration, "segments": []}))
        return
    pcm, source_offset = _trim_digital_lead(pcm)
    wav_bytes = io.BytesIO()
    with wave.open(wav_bytes, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    try:
        locally_read = subprocess.run(
            [cli, "-m", model, "-f", "-", "-l", "en", "-t", "2", "-ng", "-np", "-nf", "-oj", "-of", "-"],
            input=wav_bytes.getvalue(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"},
            timeout=_ENGINE_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        print(json.dumps({"status": "timeout"}))
        return
    if locally_read.returncode:
        print(json.dumps({"status": "timeout" if locally_read.returncode == -signal.SIGXCPU else "failed"}))
        return
    try:
        segments = _segments(locally_read.stdout, duration, source_offset)
    except (KeyError, TypeError, ValueError, RecursionError):
        print(json.dumps({"status": "failed"}))
        return
    print(json.dumps({"duration_sec": duration, "segments": [asdict(segment) for segment in segments]},
                     allow_nan=False))


if (__name__ == "__main__" and len(sys.argv) == 7 and sys.argv[1] == "--decode"
        and sys.argv[2] in ({"pcm", "mp3", "webm", "mp4"} | {
            f"pcm-{rate}-{channels}" for rate in _PCM_RATES for channels in (1, 2)
        })):
    _decode(*sys.argv[2:])
