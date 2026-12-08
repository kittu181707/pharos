"""Offline, bounded still-frame extraction from a curated set of video containers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
from contextlib import nullcontext
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from threading import BoundedSemaphore
from typing import BinaryIO, Literal

_MAX_INPUT = 8_000_000
_MAX_FRAMES = 12
_MAX_TIMELINE_FRAMES = 8
_MAX_TRACKING_FRAMES = 16
MAX_TRACKING_SECONDS = 6
_MAX_TRACKING_PACKETS = 721  # 120 fps over six seconds, including both endpoints
_MAX_PACKET_LOG = 65_536
_TRACKING_SIZE = (896, 504)
_TRACKING_PERIODS = tuple(f"0.{ms:03d}" for ms in range(1, 376))
_TRACKING_SCALE = (
    ",scale=w='max(1,trunc(iw*min(1,min(896/iw,504/ih))))':"
    "h='max(1,trunc(ih*min(1,min(896/iw,504/ih))))'"
)
_MAX_TIMELINE_LOG = 2_000_000
_SAMPLE_PERIODS = (
    "0.01", "0.02", "0.04", "0.06", "0.08", "0.1", "0.13", "0.16", "0.2", "0.25", "0.32", "0.4",
    "0.5", "0.65", "0.8", "1", "1.25", "1.6", "2", "2.5", "3.25", "4.25",
)
_TIMEOUT_SECONDS = 6
_PNG = b"\x89PNG\r\n\x1a\n"
_SLOTS = BoundedSemaphore(2)


class VideoFrameError(ValueError):
    """The submitted format is unsupported or a bounded decode did not complete."""


@dataclass(frozen=True)
class VideoTimelineFrame:
    png: bytes
    decoded_index: int
    pts: int
    time_base: str
    timestamp_seconds: float


@dataclass(frozen=True)
class VideoTimeline:
    sha256: str
    width: int
    height: int
    duration_seconds: float | None
    duration_source: str | None
    frames: tuple[VideoTimelineFrame, ...]
    sampling: str
    profile: Literal["timeline", "tracking"] = "timeline"
    frame_width: int | None = None
    frame_height: int | None = None


@dataclass(frozen=True)
class _VideoInfo:
    codec: str
    width: int
    height: int
    duration: float | None = None
    duration_source: str | None = None


@dataclass(frozen=True)
class _VideoPacketExtent:
    span: Fraction
    duration: Fraction | None


@dataclass(frozen=True)
class _Media:
    demuxer: str
    whitelist: str
    allowed: frozenset[str]
    args: tuple[str, ...] = ()
    width: int | None = None
    height: int | None = None
    count: int | None = None
    seekable: bool = False
    presentation_span: Fraction | None = None


def _validate_ivf(raw: bytes) -> _Media:
    if not 32 <= len(raw) <= 2_000_000:
        raise VideoFrameError("Supply 32 bytes to 2 MB of inline IVF video.")
    magic, version, size, codec, width, height, rate, scale, count, reserved = struct.unpack_from("<4sHH4sHHIIII", raw)
    if (magic, version, size, codec, reserved) != (b"DKIF", 0, 32, b"VP80", 0):
        raise VideoFrameError("Only self-contained version 0 IVF with VP8 is supported.")
    if not (1 <= width <= 640 and 1 <= height <= 360 and 1 <= count <= _MAX_FRAMES
            and 1 <= rate <= 100_000 and 1 <= scale <= 100_000 and 1 <= rate / scale <= 120):
        raise VideoFrameError("IVF exceeds accepted frame count, dimensions, or time base.")
    pos, previous = 32, -1
    first = 0
    for index in range(count):
        if len(raw) - pos < 12:
            raise VideoFrameError("Missing IVF frame header.")
        packet_size, timestamp = struct.unpack_from("<IQ", raw, pos)
        pos += 12
        if not 3 <= packet_size <= len(raw) - pos or not previous < timestamp or timestamp * scale > 30 * rate:
            raise VideoFrameError("Invalid IVF frame size or timestamp.")
        tag = int.from_bytes(raw[pos:pos + 3], "little")
        is_keyframe = not tag & 1
        header_size = 10 if is_keyframe else 3
        if ((tag >> 1) & 7) > 3 or not tag & 16 or header_size + (tag >> 5) > packet_size:
            raise VideoFrameError("Invalid or hidden VP8 frame.")
        if not index and not is_keyframe:
            raise VideoFrameError("The video must start with a VP8 keyframe.")
        if is_keyframe:
            if packet_size < 10 or raw[pos + 3:pos + 6] != b"\x9d\x01\x2a":
                raise VideoFrameError("Invalid VP8 keyframe header.")
            if struct.unpack_from("<HH", raw, pos + 6) != (width, height):
                raise VideoFrameError("Resolution changes and VP8 scaling are unsupported.")
        pos += packet_size
        if index == 0:
            first = timestamp
        previous = timestamp
    if pos != len(raw):
        raise VideoFrameError("Unexpected bytes after the IVF frame sequence.")
    return _Media("ivf", "ivf", frozenset({"vp8"}), width=width, height=height, count=count,
                  presentation_span=Fraction((previous - first) * scale, rate))


def _boxes(raw: memoryview):
    """Read a bounded sequence of ordinary or 64-bit ISO container boxes."""
    pos = 0
    for _ in range(20_000):
        if pos == len(raw):
            return
        if len(raw) - pos < 8:
            break
        size, name = struct.unpack_from(">I4s", raw, pos)
        header = 8
        if size == 1 and len(raw) - pos >= 16:
            size, = struct.unpack_from(">Q", raw, pos + 8)
            header = 16
        if not header <= size <= len(raw) - pos:
            break
        yield name, raw[pos + header:pos + size]
        pos += size
    raise VideoFrameError("Malformed or excessive MP4/MOV boxes.")


def _one(parent, name):
    found = [part for key, part in parent if key == name]
    if len(found) != 1:
        raise VideoFrameError("MP4/MOV requires exactly one reviewed track metadata box at each level.")
    return found[0]


def _validate_mp4(raw: bytes) -> _Media:
    top = list(_boxes(memoryview(raw)))
    names = [key for key, _ in top]
    if (not top or names[0] != b"ftyp" or len(top[0][1]) < 8
            or any(name not in {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"} for name in names)
            or names.count(b"ftyp") != 1 or names.count(b"moov") != 1 or names.count(b"mdat") != 1):
        raise VideoFrameError("Use an ordinary, self-contained MP4/MOV without fragment or reference extensions.")
    expected_brands = {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"qt  ", b"M4V "}
    if bytes(top[0][1][:4]) not in expected_brands:
        raise VideoFrameError("Unsupported MP4/MOV brand.")
    tail_header = names.index(b"moov") > names.index(b"mdat")
    movie = list(_boxes(_one(top, b"moov")))
    if any(key in {b"rmra", b"rmda", b"rdrf", b"mvex", b"cmov"} for key, _ in movie):
        raise VideoFrameError("Reference, fragmented, and compressed movie headers are unsupported.")
    tracks = [value for key, value in movie if key == b"trak"]
    if not 1 <= len(tracks) <= 4:
        raise VideoFrameError("Use a movie with one video track and up to three ordinary audio tracks.")
    videos = 0
    for track in tracks:
        media = list(_boxes(_one(list(_boxes(track)), b"mdia")))
        selector = _one(media, b"hdlr")
        if len(selector) < 12 or bytes(selector[8:12]) not in {b"vide", b"soun"}:
            raise VideoFrameError("Only ordinary video and audio tracks are accepted.")
        is_video = bytes(selector[8:12]) == b"vide"
        videos += is_video
        info = list(_boxes(_one(media, b"minf")))
        reference = _one(list(_boxes(_one(info, b"dinf"))), b"dref")
        if len(reference) < 8 or bytes(reference[:4]) != b"\0" * 4:
            raise VideoFrameError("Invalid track data reference.")
        entries = list(_boxes(reference[8:]))
        if not entries or int.from_bytes(reference[4:8], "big") != len(entries) or len(entries) > 4:
            raise VideoFrameError("Invalid track data reference count.")
        if any(kind != b"url " or bytes(value) != b"\0\0\0\1" for kind, value in entries):
            # A few normal QuickTime writers use a self-contained 'alis'
            # entry; accept only its exact no-payload, self-contained form.
            if any(kind not in {b"url ", b"alis"} or bytes(value) != b"\0\0\0\1" for kind, value in entries):
                raise VideoFrameError("External MP4/MOV data references are unsupported.")
        descriptions = _one(list(_boxes(_one(info, b"stbl"))), b"stsd")
        if len(descriptions) < 8 or bytes(descriptions[:4]) != b"\0" * 4:
            raise VideoFrameError("Malformed MP4/MOV sample description.")
        samples = list(_boxes(descriptions[8:]))
        if len(samples) != 1 or int.from_bytes(descriptions[4:8], "big") != 1:
            raise VideoFrameError("Changing track sample descriptions are unsupported.")
        sample_type, sample = samples[0]
        data_ref = int.from_bytes(sample[6:8], "big")
        if len(sample) < 8 or not 1 <= data_ref <= len(entries):
            raise VideoFrameError("Invalid sample data reference.")
        if is_video and sample_type not in {b"avc1", b"avc3"}:
            raise VideoFrameError("The approved MP4/MOV video codec is H.264.")
        if not is_video and sample_type not in {b"mp4a", b"alac", b"sowt", b"twos"}:
            raise VideoFrameError("Unsupported audio track type. Audio is never decoded.")
    if videos != 1:
        raise VideoFrameError("Exactly one video track is required.")
    return _Media("mov", "mov,mp4,m4a,3gp,3g2,mj2", frozenset({"h264"}),
                  ("-enable_drefs", "0", "-use_absolute_path", "0"), seekable=tail_header)


def _ebml_number(raw: memoryview, pos: int, *, ident: bool):
    if pos >= len(raw) or not raw[pos]:
        raise VideoFrameError("Malformed WebM element.")
    start = raw[pos]
    size = 9 - start.bit_length()
    if size > (4 if ident else 8) or pos + size > len(raw):
        raise VideoFrameError("Invalid WebM element width.")
    value = int.from_bytes(raw[pos:pos + size], "big")
    if not ident:
        mask = (1 << (7 * size)) - 1
        value &= mask
        if value == mask:
            value = None
    return value, pos + size


_CLUSTER = 0x1F43B675
_SEGMENT_CHILDREN = {0x114D9B74, 0xEC, 0x1549A966, 0x1654AE6B, _CLUSTER, 0x1C53BB6B, 0x1254C367, 0xBF}
_CLUSTER_CHILDREN = {0xE7, 0xA7, 0xAB, 0xA3, 0xA0, 0xEC, 0xBF}
_LIVE_CLUSTER_BOUNDARIES = _SEGMENT_CHILDREN - _CLUSTER_CHILDREN


def _end_of_live_cluster(raw: memoryview, pos: int) -> int:
    """Resolve only schema-bounded unknown-length MediaRecorder clusters."""
    for _ in range(20_000):
        if pos == len(raw):
            return pos
        start = pos
        element, pos = _ebml_number(raw, pos, ident=True)
        if element in _LIVE_CLUSTER_BOUNDARIES:
            return start
        length, pos = _ebml_number(raw, pos, ident=False)
        if element not in _CLUSTER_CHILDREN or length is None or length > len(raw) - pos:
            break
        pos += length
    raise VideoFrameError("Malformed or excessive WebM live cluster.")


def _ebml(raw: memoryview, *, segment_unknown=False, clusters_unknown=False):
    pos = 0
    for _ in range(20_000):
        if pos == len(raw):
            return
        ident, pos = _ebml_number(raw, pos, ident=True)
        length, pos = _ebml_number(raw, pos, ident=False)
        if length is None and segment_unknown and ident == 0x18538067:
            length = len(raw) - pos
        elif length is None and clusters_unknown and ident == _CLUSTER:
            length = _end_of_live_cluster(raw, pos) - pos
        if length is None or length > len(raw) - pos:
            break
        yield ident, raw[pos:pos + length]
        pos += length
    raise VideoFrameError("Malformed or excessive WebM elements.")


def _validate_webm(raw: bytes) -> _Media:
    top = list(_ebml(memoryview(raw), segment_unknown=True))
    if [key for key, _ in top] != [0x1A45DFA3, 0x18538067]:
        raise VideoFrameError("A self-contained WebM header and segment are required.")
    if bytes(_one(list(_ebml(top[0][1])), 0x4282)) != b"webm":
        raise VideoFrameError("Only WebM is supported, not general Matroska.")
    segment = list(_ebml(top[1][1], clusters_unknown=True))
    if any(key not in _SEGMENT_CHILDREN for key, _ in segment):
        raise VideoFrameError("WebM attachments, chapters, and external segment extensions are unsupported.")
    info = list(_ebml(_one(segment, 0x1549A966)))
    if any(key in {0x7384, 0x3CB923, 0x3C83AB, 0x3EB923, 0x3E83BB, 0x4444, 0x6924} for key, _ in info):
        raise VideoFrameError("Linked WebM segments are unsupported.")
    tracks = [data for key, data in _ebml(_one(segment, 0x1654AE6B)) if key == 0xAE]
    if not 1 <= len(tracks) <= 4:
        raise VideoFrameError("Use one WebM video track and up to three ordinary audio tracks.")
    codecs = {b"V_VP8": "vp8", b"V_VP9": "vp9"}
    video = []
    for track in tracks:
        fields = list(_ebml(track))
        mode = bytes(_one(fields, 0x83))
        codec = bytes(_one(fields, 0x86))
        if any(key in {0x6D80, 0x6FAB, 0x6624, 0xE2} for key, _ in fields):
            raise VideoFrameError("Encoded, external, or linked WebM tracks are unsupported.")
        if mode == b"\1" and codec in codecs:
            video.append(codecs[codec])
        elif not (mode == b"\2" and codec in {b"A_OPUS", b"A_VORBIS"}):
            raise VideoFrameError("Use VP8 or VP9 video and ordinary WebM audio, which is ignored.")
    if len(video) != 1 or not any(key == 0x1F43B675 for key, _ in segment):
        raise VideoFrameError("Exactly one WebM video track and inline media are required.")
    return _Media("matroska", "matroska,webm", frozenset(video))


def _split_pngs(
    raw: bytes, *, width: int, height: int, count: int | None, maximum: int = _MAX_FRAMES,
) -> tuple[bytes, ...]:
    offset = 0
    frames = []
    while offset < len(raw):
        start = offset
        if len(frames) >= maximum or raw[offset:offset + 8] != _PNG:
            raise VideoFrameError("Incomplete or unexpected local decode output.")
        offset += 8
        valid = False
        while len(raw) - offset >= 12:
            length, kind = struct.unpack_from(">I4s", raw, offset)
            end = offset + 12 + length
            if end > len(raw):
                break
            if not valid:
                if kind != b"IHDR" or length != 13 or struct.unpack_from(">II", raw, offset + 8) != (width, height):
                    raise VideoFrameError("Unexpected decoded PNG dimensions or resolution change.")
                valid = True
            offset = end
            if kind == b"IEND":
                if length:
                    raise VideoFrameError("Invalid decoded PNG terminator.")
                frames.append((start, end))
                break
        if not frames or frames[-1][0] != start:
            raise VideoFrameError("Incomplete decoded PNG.")
    if count is not None and len(frames) != count:
        raise VideoFrameError("The decoder did not return one still per declared frame.")
    return tuple(raw[start:end] for start, end in frames)


def _read_pngs(raw: bytes, *, width: int, height: int, count: int | None, index: int) -> bytes:
    frames = _split_pngs(raw, width=width, height=height, count=count)
    if index >= len(frames):
        raise VideoFrameError("Frame index is outside the decoded video frames.")
    return frames[index]


def _sealed_stdin(raw: bytes):
    """Create a new anonymous Linux descriptor containing only the submitted bytes."""
    if not hasattr(os, "memfd_create") or not hasattr(os, "MFD_ALLOW_SEALING"):
        raise VideoFrameError("Tail-header MP4/MOV requires a local anonymous seekable input descriptor.")
    import fcntl

    try:
        fd = os.memfd_create("pharos-video", flags=os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    except OSError as exc:
        raise VideoFrameError("Could not create a bounded anonymous video input.") from exc
    try:
        stream = os.fdopen(fd, "w+b")
    except OSError as exc:
        os.close(fd)
        raise VideoFrameError("Could not open the anonymous video input.") from exc
    try:
        stream.write(raw)
        stream.flush()
        # Linux Python builds do not always export these constants. They are
        # fixed Linux UAPI values; memfd_create above gates this branch.
        add_seals = getattr(fcntl, "F_ADD_SEALS", 1033)
        immutable = (getattr(fcntl, "F_SEAL_SEAL", 0x01) | getattr(fcntl, "F_SEAL_SHRINK", 0x02)
                     | getattr(fcntl, "F_SEAL_GROW", 0x04) | getattr(fcntl, "F_SEAL_WRITE", 0x08))
        fcntl.fcntl(stream, add_seals, immutable)
        stream.seek(0)
        return stream
    except OSError as exc:
        stream.close()
        raise VideoFrameError("Could not seal the anonymous video input.") from exc


def _run(
    raw: bytes, limiter: str, program: str, args: tuple[str, ...], *, maximum: int, seekable: bool = False,
    timing_log: BinaryIO | None = None, bounded_output: BinaryIO | None = None,
) -> bytes:
    limits = ["--as=805306368", "--cpu=4", "--nofile=32"]
    if timing_log is not None or bounded_output is not None:
        limits.append(f"--fsize={maximum if bounded_output is not None else _MAX_TIMELINE_LOG}")
    argv = [limiter, *limits, "--", program, *args]
    # fd: reads only child stdin, which is a freshly sealed anonymous memfd.
    # FFmpeg never receives a name or handle resolving an application file.
    with _sealed_stdin(raw) if seekable else nullcontext(None) as stream:
        feed = {"stdin": stream} if seekable else {"input": raw}
        try:
            completed = subprocess.run(
                argv, **feed, stdout=bounded_output if bounded_output is not None else subprocess.PIPE,
                stderr=timing_log if timing_log is not None else subprocess.DEVNULL,
                env={"LANG": "C", "PATH": os.defpath}, timeout=_TIMEOUT_SECONDS, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VideoFrameError("The bounded local video decoder was unavailable or timed out.") from exc
    data = completed.stdout
    if bounded_output is not None:
        bounded_output.seek(0)
        data = bounded_output.read(maximum + 1)
    if completed.returncode or len(data) > maximum:
        if seekable:
            raise VideoFrameError(
                "The local seekable decoder could not read this tail-header MP4/MOV. It requires FFmpeg and ffprobe "
                "with the fd protocol; alternatively provide a fast-start file."
            )
        raise VideoFrameError("The bounded local video decoder could not read the submitted video.")
    return data


def _input_url(media: _Media) -> str:
    return "fd:" if media.seekable else "pipe:0"


def _input_options(media: _Media) -> tuple[str, ...]:
    return (
        "-max_alloc", "33554432", "-protocol_whitelist", "fd,pipe" if media.seekable else "pipe",
        "-format_whitelist", media.whitelist,
        "-probesize", "1048576", "-analyzeduration", "2000000", *media.args, "-f", media.demuxer,
    )


def _video_info(raw: bytes, limiter: str, media: _Media) -> _VideoInfo:
    probe = shutil.which("ffprobe", path=os.defpath)
    if not probe:
        raise VideoFrameError("MP4, MOV, and WebM extraction also requires system ffprobe.")
    output = _run(
        raw, limiter, probe,
        ("-hide_banner", "-loglevel", "error", *_input_options(media), "-threads", "1", "-max_pixels", "921600",
         "-select_streams", "v:0", "-show_entries", "stream=codec_name,width,height,bit_rate,duration:format=bit_rate,duration",
         "-of", "json", _input_url(media)), maximum=4096, seekable=media.seekable,
    )
    try:
        result = json.loads(output)
        stream, = result["streams"]
        codec, width, height = stream["codec_name"], stream["width"], stream["height"]
        duration = result.get("format", {}).get("duration")
        stream_duration = stream.get("duration")
        chosen_duration = stream_duration if stream_duration not in (None, "N/A") else duration
        duration_source = "video_stream" if stream_duration not in (None, "N/A") else "container"
        bitrate = result.get("format", {}).get("bit_rate") or stream.get("bit_rate")
        if (any(value not in (None, "N/A") and not 0 < float(value) <= 30 for value in (duration, stream_duration))
                or (bitrate not in (None, "N/A") and not 0 < int(bitrate) <= 50_000_000)):
            raise ValueError
        if (codec not in media.allowed or type(width) is not int or type(height) is not int
                or not 1 <= width <= 1280 or not 1 <= height <= 720):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise VideoFrameError("Unsupported video codec, resolution, duration or declared bitrate.") from exc
    established_duration = float(chosen_duration) if chosen_duration not in (None, "N/A") else None
    return _VideoInfo(codec, width, height, established_duration, duration_source if established_duration is not None else None)


_PACKET_VALUES = re.compile(rb"packet\|(-?\d{1,19})\|(N/A|\d{1,19})")
_PACKET_TIME_BASE = re.compile(rb"stream\|(\d{1,10})/(\d{1,10})")


def _webm_packet_extent(raw: bytes, limiter: str, media: _Media) -> _VideoPacketExtent:
    """Check every video packet, independent of optional browser Duration metadata."""
    probe = shutil.which("ffprobe", path=os.defpath)
    if not probe:
        raise VideoFrameError("WebM tracking requires system ffprobe.")
    with _timing_log() as output, _timing_log() as errors:
        data = _run(
            raw, limiter, probe,
            ("-hide_banner", "-loglevel", "error", *_input_options(media), "-threads", "1", "-max_pixels", "921600",
             "-select_streams", "v:0", "-show_entries", "stream=time_base:packet=pts,duration",
             "-of", "compact=p=1:nk=1", _input_url(media)),
            maximum=_MAX_PACKET_LOG, bounded_output=output, timing_log=errors,
        )
        errors.seek(0)
        if errors.read(1):
            raise VideoFrameError("WebM packet timing could not be verified through the end of the clip.")
    lines = data.splitlines()
    if not 2 <= len(lines) <= _MAX_TRACKING_PACKETS + 1 or not (base := _PACKET_TIME_BASE.fullmatch(lines[-1])):
        raise VideoFrameError("WebM tracking requires bounded, measurable video packet timestamps.")
    numerator, denominator = map(int, base.groups())
    if not numerator or not denominator:
        raise VideoFrameError("WebM video packet time base is invalid.")
    time_base = Fraction(numerator, denominator)
    stamps: list[int] = []
    durations: list[int | None] = []
    for line in lines[:-1]:
        if not (row := _PACKET_VALUES.fullmatch(line)):
            raise VideoFrameError("WebM video packet timing is missing or incomplete.")
        pts, duration = int(row[1]), None if row[2] == b"N/A" else int(row[2])
        if (stamps and pts < stamps[-1]) or not -30 <= pts * time_base <= 30:
            raise VideoFrameError("WebM video packet timestamps are nonmonotonic or exceed the clip budget.")
        stamps.append(pts)
        durations.append(duration)
    span = (stamps[-1] - stamps[0]) * time_base
    end = max((stamp - stamps[0] + (duration or 0)) * time_base
              for stamp, duration in zip(stamps, durations, strict=True))
    if end > MAX_TRACKING_SECONDS:
        raise VideoFrameError("Tracking supports clips up to six seconds. Use timeline for longer clips.")
    # A packet PTS is not the end of its display interval. Preserve the
    # distinction for live browser input where packet duration is often absent.
    return _VideoPacketExtent(span, end if durations[-1] else None)


def _media(raw: bytes) -> _Media:
    if not isinstance(raw, bytes) or not 8 <= len(raw) <= _MAX_INPUT:
        raise VideoFrameError("Supply inline video bytes under the 8 MB limit.")
    if raw.startswith(b"DKIF"):
        return _validate_ivf(raw)
    if raw[4:8] == b"ftyp":
        return _validate_mp4(raw)
    if raw.startswith(b"\x1aE\xdf\xa3"):
        return _validate_webm(raw)
    raise VideoFrameError("Use self-contained IVF/VP8, MP4 or MOV/H.264, or WebM/VP8 or VP9.")


def extract_video_frame(raw: bytes, frame_index: int = 0) -> bytes:
    """Return a PNG indexed from zero in actual decoded display order (first 12 frames)."""
    if type(frame_index) is not int or not 0 <= frame_index < _MAX_FRAMES:
        raise VideoFrameError("Frame index must be between 0 and 11.")
    media = _media(raw)
    if media.count is not None and frame_index >= media.count:
        raise VideoFrameError("Frame index is outside the declared video frames.")
    ffmpeg = shutil.which("ffmpeg", path=os.defpath)
    limiter = shutil.which("prlimit", path=os.defpath)
    if not ffmpeg or not limiter:
        raise VideoFrameError("Local frame extraction requires system FFmpeg and prlimit.")
    if not _SLOTS.acquire(blocking=False):
        raise VideoFrameError("Local video extraction is busy; try again shortly.")
    try:
        if media.width is None or media.height is None:
            info = _video_info(raw, limiter, media)
        else:
            info = _VideoInfo("vp8", media.width, media.height)
        result = _run(
            raw, limiter, ffmpeg,
            ("-hide_banner", "-loglevel", "error", "-nostdin", "-xerror", *_input_options(media),
             "-threads", "1", "-max_pixels", "921600", "-noautorotate", "-c:v", info.codec, "-i", _input_url(media),
             "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
             "-filter_threads", "1", "-threads", "1", "-fps_mode", "passthrough",
             "-frames:v", "12", "-fs", "36000000", "-pix_fmt", "rgb24", "-c:v", "png", "-f", "image2pipe", "pipe:1"),
            maximum=36_000_000, seekable=media.seekable,
        )
        return _read_pngs(result, width=info.width, height=info.height, count=media.count, index=frame_index)
    finally:
        _SLOTS.release()


_TIMEBASE = re.compile(rb"^\[showinfo@(decoded|sampled) @ (0x[0-9a-fA-F]+)\] config in time_base: (\d{1,10})/(\d{1,10}),")
_PRESENTATION = re.compile(rb"^\[showinfo@(decoded|sampled) @ (0x[0-9a-fA-F]+)\] n:\s*(\d{1,6})\s+pts:\s*(-?\d{1,19})\s")
_EXPECTED_TIMING = re.compile(rb"^\[showinfo@(decoded|sampled) @ 0x[0-9a-fA-F]+\] (?:n:|config in time_base:)")


_SOURCE_SIZE = re.compile(rb"\bs:(\d{1,5})x(\d{1,5})\b")


def _timeline_rows(
    raw_log: bytes, images: tuple[bytes, ...], *,
    maximum: int = _MAX_TIMELINE_FRAMES, span_limit: int = 30, source_size: tuple[int, int] | None = None,
    allow_repeated_decoded_pts: bool = False,
) -> tuple[VideoTimelineFrame, ...]:
    if not 1 <= len(images) <= maximum or len(raw_log) > _MAX_TIMELINE_LOG:
        raise VideoFrameError("Incomplete or excessive local timeline output.")
    bases: dict[bytes, tuple[bytes, Fraction, str]] = {}
    rows: dict[bytes, list[int]] = {b"decoded": [], b"sampled": []}
    for line in raw_log.splitlines():
        if match := _TIMEBASE.match(line):
            role, instance, num, den = match.groups()
            if role in bases or not int(num) or not int(den):
                raise VideoFrameError("Video time base changed, or was unavailable during timeline extraction.")
            bases[role] = (instance, Fraction(int(num), int(den)), f"{int(num)}/{int(den)}")
        elif match := _PRESENTATION.match(line):
            role, instance, index, pts = match.groups()
            target = rows[role]
            if source_size and role == b"decoded":
                dims = _SOURCE_SIZE.search(line)
                if not dims or (int(dims[1]), int(dims[2])) != source_size:
                    raise VideoFrameError("Decoded source dimensions changed or could not be verified.")
            if role not in bases or bases[role][0] != instance or int(index) != len(target):
                raise VideoFrameError("Video presentation indices are incomplete or inconsistent.")
            if target and (
                int(pts) < target[-1]
                or (int(pts) == target[-1] and not (allow_repeated_decoded_pts and role == b"decoded"))
            ):
                raise VideoFrameError("Video presentation timestamps are not strictly increasing.")
            target.append(int(pts))
        elif _EXPECTED_TIMING.match(line):
            raise VideoFrameError("Video timing records are incomplete or malformed.")
    if len(bases) != 2 or any(not row for row in rows.values()) or len(rows[b"sampled"]) != len(images):
        raise VideoFrameError("Video timestamps could not be matched to the decoded PNGs.")
    decoded, sampled = rows[b"decoded"], rows[b"sampled"]
    if bases[b"decoded"][1] != bases[b"sampled"][1]:
        raise VideoFrameError("Sampled timestamps could not be traced to the original time base.")
    _, time_base, time_base_label = bases[b"decoded"]
    indices = {}
    for n, pts in enumerate(decoded):
        # Bucket selection only keeps the first frame at a presentation time.
        indices.setdefault(pts, n)
    if any(pts not in indices for pts in sampled) or sampled[0] != decoded[0]:
        raise VideoFrameError("Sampled timestamps did not match decoded presentation frames.")
    if time_base * (decoded[-1] - decoded[0]) > span_limit:
        raise VideoFrameError(f"Video timeline exceeds the {span_limit}-second presentation budget.")
    return tuple(
        VideoTimelineFrame(image, indices[pts], pts, time_base_label, float(time_base * pts))
        for image, pts in zip(images, sampled, strict=True)
    )


def _timing_log():
    if not hasattr(os, "memfd_create"):
        raise VideoFrameError("Video timelines require an anonymous, bounded local timing log.")
    try:
        fd = os.memfd_create("pharos-video-timing", flags=os.MFD_CLOEXEC)
    except OSError as exc:
        raise VideoFrameError("Could not open an anonymous local video timing log.") from exc
    try:
        return os.fdopen(fd, "w+b")
    except OSError as exc:
        os.close(fd)
        raise VideoFrameError("Could not open an anonymous local video timing log.") from exc


def _sampling(media: _Media, duration: float | None, *, tracking: bool) -> tuple[str, str]:
    maximum = _MAX_TRACKING_FRAMES if tracking else _MAX_TIMELINE_FRAMES
    if media.count is not None:
        count = media.count
        target = min(count, maximum)
        indices = [(i * (count - 1)) // max(target - 1, 1) for i in range(target)]
        return "+".join(f"eq(n,{index})" for index in indices), "Verified IVF frame indices including first and last."
    # Durations choose only a finite internal sampling profile. Neither this
    # metadata nor a nominal frame rate is used to report a timestamp.
    if duration is None:
        return (
            "isnan(prev_selected_t)+gte(t-prev_selected_t,1)",
            "First frame and at least one second between samples; source duration unknown.",
        )
    if tracking:
        period = _TRACKING_PERIODS[max(1, min(len(_TRACKING_PERIODS), ceil(duration * 1000 / maximum))) - 1]
    else:
        desired = duration / maximum
        period = next((candidate for candidate in _SAMPLE_PERIODS if float(candidate) >= desired), _SAMPLE_PERIODS[-1])
    return (
        f"isnan(prev_selected_t)+gt(floor((t-start_t)/{period}),floor((prev_selected_t-start_t)/{period}))",
        f"First displayed frame per {period}-second presentation bucket; not a frame-by-frame review.",
    )


def _png_size(raw: bytes) -> tuple[int, int]:
    if len(raw) < 33 or not raw.startswith(_PNG) or raw[8:16] != b"\0\0\0\rIHDR":
        raise VideoFrameError("Incomplete or unexpected local PNG output.")
    return struct.unpack_from(">II", raw, 16)


def extract_video_timeline(
    raw: bytes, *, profile: Literal["timeline", "tracking"] = "timeline",
) -> VideoTimeline:
    """Decode up to eight PNGs, or 16 for short clips, with their exact presentation timestamps."""
    if profile != "timeline" and profile != "tracking":
        raise VideoFrameError("Choose the timeline or tracking profile.")
    tracking = profile == "tracking"
    maximum = _MAX_TRACKING_FRAMES if tracking else _MAX_TIMELINE_FRAMES
    media = _media(raw)
    ffmpeg = shutil.which("ffmpeg", path=os.defpath)
    limiter = shutil.which("prlimit", path=os.defpath)
    if not ffmpeg or not limiter:
        raise VideoFrameError("Local frame extraction requires system FFmpeg and prlimit.")
    if not _SLOTS.acquire(blocking=False):
        raise VideoFrameError("Local video extraction is busy; try again shortly.")
    try:
        info = (
            _video_info(raw, limiter, media) if media.width is None or media.height is None
            else _VideoInfo("vp8", media.width, media.height)
        )
        packet_extent = _webm_packet_extent(raw, limiter, media) if tracking and media.demuxer == "matroska" else None
        if tracking and packet_extent is None and (media.presentation_span if media.count is not None else info.duration) is None:
            raise VideoFrameError("Tracking needs a verified clip duration. Use timeline for clips with unknown duration.")
        if tracking and (
            (media.presentation_span is not None and media.presentation_span > MAX_TRACKING_SECONDS)
            or (info.duration is not None and info.duration > MAX_TRACKING_SECONDS)
        ):
            raise VideoFrameError("Tracking supports clips up to six seconds. Use timeline for longer clips.")
        duration, duration_source = info.duration, info.duration_source
        sampling_duration = duration
        if packet_extent is not None:
            if packet_extent.duration:
                duration, duration_source = float(packet_extent.duration), "video_packet_timestamps"
            # Container Duration can understate the actual timestamp span; do
            # not allow it to crowd all dense samples into the beginning.
            sampling_duration = float(packet_extent.duration or packet_extent.span)
        selection, description = _sampling(media, sampling_duration, tracking=tracking)
        if media.demuxer == "matroska":
            description += " Frames sharing a timestamp are sampled only once."
        if packet_extent is not None and duration is None:
            description += " Video packet presentation span verified; final frame duration unknown."
        # Strip side data before logging, and only parse exact filter timing
        # lines. The size-limited log is an anonymous descriptor, not stdout.
        chain = ("sidedata=mode=delete,showinfo@decoded=checksum=0,"
                 f"select='{selection}',showinfo@sampled=checksum=0")
        downsized = tracking and (info.width > _TRACKING_SIZE[0] or info.height > _TRACKING_SIZE[1])
        if downsized:
            # Keep the pre-existing 25 MB output limit even with 16 RGB PNGs.
            # The decoder still reports the untouched source dimensions.
            chain += _TRACKING_SCALE
        with _timing_log() as timing:
            image_bytes = _run(
                raw, limiter, ffmpeg,
                ("-hide_banner", "-nostats", "-loglevel", "info", "-nostdin", "-xerror", "-copyts", *_input_options(media),
                 "-threads", "1", "-max_pixels", "921600", "-noautorotate", "-c:v", info.codec, "-i", _input_url(media),
                 "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-filter_threads", "1", "-vf", chain,
                 "-threads", "1", "-fps_mode", "passthrough", "-frames:v", "16" if tracking else "8",
                 "-fs", "25000000", "-pix_fmt", "rgb24", "-c:v", "png", "-f", "image2pipe", "pipe:1"),
                maximum=25_000_000, seekable=media.seekable, timing_log=timing,
            )
            timing.seek(0)
            log_bytes = timing.read(_MAX_TIMELINE_LOG + 1)
        sample_width, sample_height = _png_size(image_bytes) if downsized else (info.width, info.height)
        if downsized and not (
            1 <= sample_width <= min(info.width, _TRACKING_SIZE[0])
            and 1 <= sample_height <= min(info.height, _TRACKING_SIZE[1])
        ):
            raise VideoFrameError("Tracking PNG dimensions exceeded their bounded source scale.")
        images = _split_pngs(image_bytes, width=sample_width, height=sample_height, count=None, maximum=maximum)
        rows = _timeline_rows(
            log_bytes, images, maximum=maximum, span_limit=MAX_TRACKING_SECONDS if tracking else 30,
            source_size=(info.width, info.height),
            allow_repeated_decoded_pts=media.demuxer == "matroska",
        )
        return VideoTimeline(
            hashlib.sha256(raw).hexdigest(), info.width, info.height, duration, duration_source,
            rows, description, profile, sample_width, sample_height,
        )
    finally:
        _SLOTS.release()
