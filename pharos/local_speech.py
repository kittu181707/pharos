"""Optional, bounded local English speech recognition for inline audio."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import wave
from contextlib import contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from importlib.util import find_spec
from math import isfinite
from pathlib import Path
from threading import BoundedSemaphore
from typing import BinaryIO, Iterator, Literal

SAMPLE_RATE = 16_000
MAX_SECONDS = 30
_WAV_RATES = frozenset({16_000, 44_100, 48_000})
_MAX_WAV_PCM_BYTES = 48_000 * 2 * 2 * MAX_SECONDS
MAX_WAV_BYTES = _MAX_WAV_PCM_BYTES + 16_384
MAX_COMPRESSED_BYTES = 1_048_576
AudioFormat = Literal["wav", "mp3", "webm", "mp4"]
_MAX_FRAMES = SAMPLE_RATE * MAX_SECONDS
_WALL_SECONDS = 14
_CPU_SOFT_SECONDS = 11
_WORKER_MEMORY = 768 * 1024 * 1024
_MAX_SEGMENTS = 30
_MAX_SEGMENT_CHARS = 400
_CONCURRENCY = BoundedSemaphore(1)
SpeechStatus = Literal["review_only", "no_speech", "unavailable", "invalid_audio", "busy", "timeout", "failed"]
_SPEECH_INSTALL_HINT = 'python -m pip install ".[speech]"'


@dataclass(frozen=True)
class SpeechSegment:
    """A rough speech-activity interval, not word-level timing."""

    start_sec: float
    end_sec: float
    text: str


@dataclass(frozen=True)
class SpeechResult:
    status: SpeechStatus
    duration_sec: float | None = None
    segments: tuple[SpeechSegment, ...] = ()
    source_sha256: str | None = None
    engine: str = "pocketsphinx"
    language: str = "eng"
    independently_verified: bool = False
    install_hint: str | None = field(default=None, kw_only=True)

    def __post_init__(self):
        if self.status == "unavailable":
            object.__setattr__(self, "install_hint", _SPEECH_INSTALL_HINT)


def _read_pcm(raw: bytes) -> tuple[bytes, int, int] | None:
    if not isinstance(raw, bytes) or not 44 <= len(raw) <= MAX_WAV_BYTES:
        return None
    try:
        with wave.open(io.BytesIO(raw), "rb") as wav:
            length = wav.getnframes()
            rate, channels = wav.getframerate(), wav.getnchannels()
            if (wav.getcomptype() != "NONE" or channels not in {1, 2} or wav.getsampwidth() != 2
                    or rate not in _WAV_RATES or not 0 < length <= rate * MAX_SECONDS):
                return None
            pcm = wav.readframes(length)
            if len(pcm) != length * 2 * channels:
                return None
    except (EOFError, OSError, ValueError, wave.Error):
        return None
    return pcm, rate, channels


def transcribe_pcm_wav(raw: bytes) -> SpeechResult:
    """Run installed PocketSphinx locally with no uploads, external fetches or caller-supplied paths.

    Accept 16-bit PCM WAV at 16, 44.1 or 48 kHz, mono/stereo, up to
    30 seconds. Formats other than 16 kHz mono need local FFmpeg resampling.
    The recognized text is review-only; no source is verified and no
    field, record, or engineering claim is produced from it.
    """
    validated = _read_pcm(raw)
    if validated is None:
        return SpeechResult("invalid_audio")
    pcm, rate, channels = validated
    duration = len(pcm) / (rate * 2 * channels)
    sha = hashlib.sha256(raw).hexdigest()
    if not any(pcm):
        return SpeechResult("no_speech", duration, source_sha256=sha)
    if rate == SAMPLE_RATE and channels == 1:
        return _transcribe_payload(pcm, duration, sha, "pcm")
    return _transcribe_payload(pcm, None, sha, f"pcm-{rate}-{channels}")


def _valid_compressed_audio(raw: bytes, format: AudioFormat) -> bool:
    if not isinstance(raw, bytes) or not 4 <= len(raw) <= MAX_COMPRESSED_BYTES:
        return False
    if format == "mp3":
        return raw.startswith(b"ID3") or (raw[0] == 0xFF and raw[1] & 0xE0 == 0xE0)
    if format == "webm":
        return raw.startswith(b"\x1a\x45\xdf\xa3") and b"\x42\x82\x84webm" in raw[:4096]
    if format == "mp4":
        return len(raw) >= 16 and raw[4:8] == b"ftyp" and 16 <= int.from_bytes(raw[:4], "big") <= len(raw)
    return False


def transcribe_audio(raw: bytes, format: AudioFormat = "wav") -> SpeechResult:
    """Accept explicit WAV, MP3, WebM/Opus or MP4/AAC audio."""
    if format == "wav":
        return transcribe_pcm_wav(raw)
    if not _valid_compressed_audio(raw, format):
        return SpeechResult("invalid_audio")
    return _transcribe_payload(raw, None, hashlib.sha256(raw).hexdigest(), format)


def _transcribe_payload(raw: bytes, duration: float | None, sha: str, input_format: str) -> SpeechResult:
    # This worker's hard CPU and address-space limits use Linux rlimits.
    if sys.platform != "linux" or not sys.executable or find_spec("pocketsphinx") is None:
        return SpeechResult("unavailable", duration, source_sha256=sha)
    if not _CONCURRENCY.acquire(blocking=False):
        return SpeechResult("busy", duration, source_sha256=sha)
    try:
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).resolve()), "--decode", input_format],
            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"},
            timeout=_WALL_SECONDS, check=False,
        )
        if result.returncode:
            status: SpeechStatus = "timeout" if result.returncode == -signal.SIGXCPU else "failed"
            return SpeechResult(status, duration, source_sha256=sha)
        payload = json.loads(result.stdout)
        worker_status = payload.get("status")
        if worker_status in {"unavailable", "invalid_audio", "timeout", "failed"}:
            return SpeechResult(worker_status, duration, source_sha256=sha)
        if duration is None:
            measured = payload["duration_sec"]
            if type(measured) not in {int, float} or not isfinite(measured) or not 0 < measured <= MAX_SECONDS:
                raise ValueError("invalid decoded duration")
            duration = float(measured)
        rows = payload["segments"]
        if not isinstance(rows, list) or len(rows) > _MAX_SEGMENTS:
            raise ValueError("worker output exceeds the segment limit")
        segments: list[SpeechSegment] = []
        last_end = 0.0
        for row in rows:
            start, end, words = row["start_sec"], row["end_sec"], row["text"]
            if (type(start) not in {int, float} or type(end) not in {int, float}
                    or not isfinite(start) or not isfinite(end) or not last_end <= start < end <= duration
                    or not isinstance(words, str) or not words.strip() or len(words) > _MAX_SEGMENT_CHARS):
                raise ValueError("invalid worker segment")
            segments.append(SpeechSegment(float(start), float(end), words))
            last_end = end
        return SpeechResult("review_only" if segments else "no_speech", duration, tuple(segments), sha)
    except subprocess.TimeoutExpired:
        return SpeechResult("timeout", duration, source_sha256=sha)
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RecursionError):
        return SpeechResult("failed", duration, source_sha256=sha)
    finally:
        _CONCURRENCY.release()


@contextmanager
def _seekable_audio(raw: bytes) -> Iterator[BinaryIO]:
    """Keep MP4 seekable for tail-indexed files, with no pathname or external references."""
    import fcntl

    fd = os.memfd_create("pharos-audio", flags=os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    try:
        with os.fdopen(fd, "w+b", closefd=False) as stream:
            stream.write(raw)
            stream.flush()
            fcntl.fcntl(stream, getattr(fcntl, "F_ADD_SEALS", 1033), 0x0F)  # Immutable Linux memfd.
            stream.seek(0)
            yield stream
    finally:
        os.close(fd)


def _normalize_pcm(raw: bytes, input_format: str) -> bytes | None:
    executable = shutil.which("ffmpeg", path="/usr/local/bin:/usr/bin:/bin")
    if executable is None:
        print(json.dumps({"status": "unavailable"}))
        return None
    pcm_input = input_format.startswith("pcm-")
    if not raw or len(raw) > (_MAX_WAV_PCM_BYTES if pcm_input else MAX_COMPRESSED_BYTES):
        print(json.dumps({"status": "invalid_audio"}))
        return None
    mp4 = input_format == "mp4"
    if mp4 and not (hasattr(os, "memfd_create") and hasattr(os, "MFD_ALLOW_SEALING")):
        print(json.dumps({"status": "unavailable"}))
        return None
    if pcm_input:
        _, rate, channels = input_format.split("-")
        demuxer, codec = "s16le", "pcm_s16le"
        parameters = ["-ar", rate, "-ac", channels]
    elif mp4:
        demuxer, codec = "mov", "aac"
        parameters = ["-enable_drefs", "0", "-use_absolute_path", "0"]
    else:
        demuxer, codec = ("mp3", "mp3float") if input_format == "mp3" else ("matroska", "opus")
        parameters = []
    try:
        with _seekable_audio(raw) if mp4 else nullcontext() as stream:
            feed = {"stdin": stream} if mp4 else {"input": raw}
            result = subprocess.run(
                [executable, "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-threads", "1", "-max_alloc", "67108864", "-protocol_whitelist", "fd,pipe" if mp4 else "pipe",
                 "-codec_whitelist", codec, "-f", demuxer, "-c:a", codec, *parameters,
                 "-i", "fd:" if mp4 else "pipe:0", "-map", "0:a:0", "-vn", "-sn", "-dn", "-threads", "1",
                 "-t", "30.125", "-fs", "970000", "-ac", "1", "-ar", "16000",
                 "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"],
                **feed, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"}, timeout=5, check=False,
            )
    except subprocess.TimeoutExpired:
        print(json.dumps({"status": "timeout"}))
        return None
    except OSError:
        print(json.dumps({"status": "unavailable"}))
        return None
    if result.returncode or not 0 < len(result.stdout) <= _MAX_FRAMES * 2 or len(result.stdout) % 2:
        print(json.dumps({"status": "invalid_audio"}))
        return None
    return result.stdout


def _decode_worker(input_format: str) -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (_CPU_SOFT_SECONDS, _CPU_SOFT_SECONDS + 1))
    resource.setrlimit(resource.RLIMIT_AS, (_WORKER_MEMORY, _WORKER_MEMORY))
    try:
        from pocketsphinx import Decoder, Segmenter, get_model_path
    except (ImportError, OSError):
        print(json.dumps({"status": "unavailable"}))
        return
    root = Path(get_model_path()) / "en-us"
    acoustic = root / "en-us"
    lm = root / "en-us.lm.bin"
    dictionary = root / "cmudict-en-us.dict"
    if not acoustic.is_dir() or not lm.is_file() or not dictionary.is_file():
        print(json.dumps({"status": "unavailable"}))
        return
    if input_format == "pcm":
        pcm = sys.stdin.buffer.read(_MAX_FRAMES * 2 + 1)
        if len(pcm) > _MAX_FRAMES * 2 or not pcm or len(pcm) % 2:
            raise ValueError("invalid bounded PCM")
    else:
        limit = _MAX_WAV_PCM_BYTES if input_format.startswith("pcm-") else MAX_COMPRESSED_BYTES
        pcm = _normalize_pcm(sys.stdin.buffer.read(limit + 1), input_format)
        if pcm is None:
            return
    duration = len(pcm) / (SAMPLE_RATE * 2)
    decoder = Decoder(hmm=str(acoustic), lm=str(lm), dict=str(dictionary),
                      samprate=SAMPLE_RATE, logfn=os.devnull)
    segments = []
    end_previous = 0.0
    for voice in Segmenter(sample_rate=SAMPLE_RATE).segment(io.BytesIO(pcm)):
        start = max(end_previous, round(voice.start_time, 3))
        end = min(duration, round(voice.end_time, 3))
        if start >= end:
            continue
        decoder.start_utt()
        decoder.process_raw(voice.pcm, no_search=False, full_utt=True)
        decoder.end_utt()
        hypothesis = decoder.hyp()
        text = hypothesis.hypstr.strip() if hypothesis else ""
        if not text or len(text) > _MAX_SEGMENT_CHARS:
            continue
        segments.append(asdict(SpeechSegment(start, end, text)))
        end_previous = end
        if len(segments) >= _MAX_SEGMENTS:
            break
    print(json.dumps({"duration_sec": duration, "segments": segments}, allow_nan=False))


if (__name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--decode"
        and sys.argv[2] in ({"pcm", "mp3", "webm", "mp4"} | {
            f"pcm-{rate}-{channels}" for rate in _WAV_RATES for channels in (1, 2)
        })):
    _decode_worker(sys.argv[2])
