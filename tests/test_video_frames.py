from __future__ import annotations

import os
import shutil
import struct
import subprocess

import pytest

from pharos import video_frames


def _generate(tmp_path, extension, codec, *, frame_count=3, fast_start=True):
    ffmpeg = shutil.which("ffmpeg", path=os.defpath)
    if ffmpeg is None:
        pytest.skip("FFmpeg is optional")
    output = tmp_path / f"clip-{codec}.{extension}"
    options = ["-movflags", "+faststart"] if extension in {"mp4", "mov"} and fast_start else []
    generated = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=6",
         "-an", "-frames:v", str(frame_count), "-c:v", codec, "-threads", "1", *options, str(output)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5, check=False,
    )
    if generated.returncode and b"Unknown encoder" in generated.stderr:
        pytest.skip(f"Fixture needs optional {codec} encoder")
    assert generated.returncode == 0, generated.stderr
    return output.read_bytes()


@pytest.mark.parametrize(("extension", "codec"), [
    ("ivf", "libvpx"), ("mp4", "libx264"), ("mov", "libx264"), ("webm", "libvpx"), ("webm", "libvpx-vp9"),
])
def test_real_first_and_explicit_index(tmp_path, extension, codec):
    requirements = ["prlimit"] if extension == "ivf" else ["prlimit", "ffprobe"]
    if any(shutil.which(binary, path=os.defpath) is None for binary in requirements):
        pytest.skip("Bounded decoder dependencies are optional")
    video = _generate(tmp_path, extension, codec)
    frames = [video_frames.extract_video_frame(video, index) for index in range(3)]
    assert len(set(frames)) == 3
    assert video_frames.extract_video_frame(video) == frames[0]
    for image in frames:
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack_from(">II", image, 16) == (64, 64)
    with pytest.raises(video_frames.VideoFrameError, match="index"):
        video_frames.extract_video_frame(video, 3)


def _header(width=1, height=1):
    return struct.pack("<4sHH4sHHIIII", b"DKIF", 0, 32, b"VP80", width, height, 2, 1, 1, 0)


def _structural_still():
    vp8_keyframe = b"\x10\0\0\x9d\x01\x2a\x01\0\x01\0"
    return _header() + struct.pack("<IQ", len(vp8_keyframe), 0) + vp8_keyframe


@pytest.mark.parametrize("raw,reason", [
    (b"x" * 8_000_001, "8 MB"),
    (b"#EXTM3U\n# This playlist is not supported.\n", "self-contained"),
    (_header(641), "dimensions"),
    (_header() + b"\x01\0", "frame header"),
    (_structural_still() + b"trailing container data", "Unexpected bytes"),
    (b"\x1aE\xdf\xa3\x84\x00\0\0\0", "WebM"),
    (b"\0\0\0\x08ftyp", "MP4/MOV"),
])
def test_bad_or_unsupported_formats_rejected_before_decode(raw, reason, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid input must not start decoding.")

    monkeypatch.setattr(video_frames.subprocess, "run", forbidden)
    with pytest.raises(video_frames.VideoFrameError, match=reason):
        video_frames.extract_video_frame(raw)


def test_mp4_needs_inline_self_contained_track_reference(tmp_path, monkeypatch):
    video = _generate(tmp_path, "mp4", "libx264")
    assert b"url \x00\x00\x00\x01" in video
    # Clear the track's self-contained flag; no URI or path is provided.
    non_inline = video.replace(b"url \x00\x00\x00\x01", b"url \x00\x00\x00\x00", 1)

    def forbidden(*args, **kwargs):
        pytest.fail("A non-inline reference must not be passed to FFmpeg.")
    monkeypatch.setattr(video_frames.subprocess, "run", forbidden)
    with pytest.raises(video_frames.VideoFrameError, match="External MP4/MOV"):
        video_frames.extract_video_frame(non_inline)


@pytest.mark.parametrize("extension", ["mp4", "mov"])
def test_tail_header_mp4_mov_use_real_seekable_decode(tmp_path, extension):
    for name in ("ffmpeg", "ffprobe", "prlimit"):
        program = shutil.which(name, path=os.defpath)
        if program is None or not hasattr(os, "memfd_create"):
            pytest.skip("Tail-header decoding requires FFmpeg, ffprobe, prlimit and memfd")
        if name != "prlimit":
            protocols = subprocess.run([program, "-hide_banner", "-protocols"], capture_output=True, check=True, timeout=5)
            if b"fd" not in protocols.stdout.split():
                pytest.skip("The local FFmpeg build lacks the seekable fd protocol")
    video = _generate(tmp_path, extension, "libx264", fast_start=False)
    names = [kind for kind, _ in video_frames._boxes(memoryview(video))]
    assert names.index(b"moov") > names.index(b"mdat")
    images = [video_frames.extract_video_frame(video, i) for i in range(3)]
    assert len(set(images)) == 3 and all(image.startswith(b"\x89PNG\r\n\x1a\n") for image in images)
    with pytest.raises(video_frames.VideoFrameError, match="index"):
        video_frames.extract_video_frame(video, 3)


def test_tail_probe_uses_only_a_sealed_anonymous_stdin(tmp_path, monkeypatch):
    if not hasattr(os, "memfd_create"):
        pytest.skip("Tail-header input is a Linux memfd")
    import fcntl

    raw = _generate(tmp_path, "mp4", "libx264", fast_start=False)
    monkeypatch.setattr(video_frames.shutil, "which", lambda name, **kwargs: f"/usr/bin/{name}")
    captured = []

    def fake(argv, **kwargs):
        assert argv[5] == "/usr/bin/ffprobe"
        assert argv[argv.index("-protocol_whitelist") + 1] == "fd,pipe"
        assert argv[argv.index("-enable_drefs") + 1] == argv[argv.index("-use_absolute_path") + 1] == "0"
        assert argv[-1] == "fd:" and "input" not in kwargs
        stream = kwargs["stdin"]
        captured.append(stream)
        seals = fcntl.fcntl(stream, getattr(fcntl, "F_GET_SEALS", 1034))
        assert seals & 0x0F == 0x0F
        assert stream.read() == raw
        return subprocess.CompletedProcess(argv, 1, stdout=b"")

    monkeypatch.setattr(video_frames.subprocess, "run", fake)
    with pytest.raises(video_frames.VideoFrameError, match="local seekable decoder"):
        video_frames.extract_video_frame(raw)
    assert captured and captured[0].closed


def test_tail_header_still_rejects_nonselfcontained_track(tmp_path, monkeypatch):
    raw = _generate(tmp_path, "mov", "libx264", fast_start=False)
    marker = b"alis\x00\x00\x00\x01" if b"alis\x00\x00\x00\x01" in raw else b"url \x00\x00\x00\x01"
    assert marker in raw
    raw = raw.replace(marker, marker[:-1] + b"\x00", 1)

    def forbidden(*args, **kwargs):
        pytest.fail("Non-self-contained input must not start decoding.")
    monkeypatch.setattr(video_frames.subprocess, "run", forbidden)
    with pytest.raises(video_frames.VideoFrameError, match="External MP4/MOV"):
        video_frames.extract_video_frame(raw)


def test_missing_optional_tools_and_concurrency_limit(monkeypatch):
    monkeypatch.setattr(video_frames.shutil, "which", lambda *args, **kwargs: None)
    with pytest.raises(video_frames.VideoFrameError, match="requires system FFmpeg and prlimit"):
        video_frames.extract_video_frame(_structural_still())
    monkeypatch.setattr(video_frames.shutil, "which", lambda name, **kwargs: f"/usr/bin/{name}")
    assert video_frames._SLOTS.acquire(blocking=False)
    assert video_frames._SLOTS.acquire(blocking=False)
    try:
        with pytest.raises(video_frames.VideoFrameError, match="busy"):
            video_frames.extract_video_frame(_structural_still())
    finally:
        video_frames._SLOTS.release()
        video_frames._SLOTS.release()


def test_fixed_decoder_args_environment_and_limits(monkeypatch):
    raw = _structural_still()
    monkeypatch.setattr(video_frames.shutil, "which", lambda name, **kwargs: f"/usr/bin/{name}")

    def fake(argv, **kwargs):
        assert argv[:5] == ["/usr/bin/prlimit", "--as=805306368", "--cpu=4", "--nofile=32", "--"]
        assert argv[argv.index("-protocol_whitelist") + 1] == "pipe"
        assert argv[argv.index("-format_whitelist") + 1] == "ivf"
        assert [arg for arg in argv if arg.startswith("pipe:")] == ["pipe:0", "pipe:1"]
        assert argv.count("-threads") == 2 and "-an" in argv
        assert kwargs["input"] == raw and kwargs["timeout"] == 6
        assert kwargs["env"] == {"LANG": "C", "PATH": os.defpath}
        raise subprocess.TimeoutExpired(argv, timeout=6)

    monkeypatch.setattr(video_frames.subprocess, "run", fake)
    with pytest.raises(video_frames.VideoFrameError, match="timed out"):
        video_frames.extract_video_frame(raw)


def test_mp4_probe_receives_no_external_refs(tmp_path, monkeypatch):
    raw = _generate(tmp_path, "mp4", "libx264")
    monkeypatch.setattr(video_frames.shutil, "which", lambda name, **kwargs: f"/usr/bin/{name}")

    def fake(argv, **kwargs):
        assert argv[5] == "/usr/bin/ffprobe"
        for option, expected in [("-protocol_whitelist", "pipe"), ("-enable_drefs", "0"), ("-use_absolute_path", "0")]:
            assert argv[argv.index(option) + 1] == expected
        assert argv[-1] == "pipe:0"
        return subprocess.CompletedProcess(argv, 0, stdout=b'{"streams":[{"codec_name":"h264","width":1281,"height":64}]}')

    monkeypatch.setattr(video_frames.subprocess, "run", fake)
    with pytest.raises(video_frames.VideoFrameError, match="resolution"):
        video_frames.extract_video_frame(raw)


def test_ivf_timeline_spans_verified_first_and_last_indices(tmp_path):
    if shutil.which("prlimit", path=os.defpath) is None or not hasattr(os, "memfd_create"):
        pytest.skip("Bounded timeline dependencies are optional")
    raw = _generate(tmp_path, "ivf", "libvpx", frame_count=12)
    timeline = video_frames.extract_video_timeline(raw)
    assert len(timeline.frames) == 8
    assert timeline.frames[0].decoded_index == 0 and timeline.frames[-1].decoded_index == 11
    assert timeline.frames[0].png == video_frames.extract_video_frame(raw)
    assert timeline.frames[-1].png == video_frames.extract_video_frame(raw, 11)
    assert timeline.frames[-1].timestamp_seconds == 11 / 6


@pytest.mark.parametrize("extension,codec,fast_start", [
    ("mp4", "libx264", True), ("mov", "libx264", False), ("webm", "libvpx-vp9", False),
])
def test_variable_presentation_times_and_source_identity(tmp_path, monkeypatch, extension, codec, fast_start):
    import hashlib
    import json
    from fractions import Fraction

    binaries = {name: shutil.which(name, path=os.defpath) for name in ("ffmpeg", "ffprobe", "prlimit")}
    if not all(binaries.values()) or not hasattr(os, "memfd_create"):
        pytest.skip("Bounded timeline dependencies are optional")
    ffmpeg, ffprobe = binaries["ffmpeg"], binaries["ffprobe"]
    if extension == "mov":
        for binary in (ffmpeg, ffprobe):
            protocols = subprocess.run([binary, "-hide_banner", "-protocols"], capture_output=True, check=True, timeout=5)
            if b"fd" not in protocols.stdout.split():
                pytest.skip("FFmpeg fd protocol unavailable")
    path = tmp_path / f"varying.{extension}"
    options = ["-movflags", "+faststart"] if fast_start else []
    generated = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=12:duration=2",
         "-vf", "select='eq(n,0)+eq(n,2)+eq(n,9)+eq(n,10)+eq(n,16)+eq(n,20)'", "-fps_mode", "vfr",
         "-an", "-c:v", codec, "-threads", "1", *options, str(path)], capture_output=True, check=False, timeout=5,
    )
    if generated.returncode and b"Unknown encoder" in generated.stderr:
        pytest.skip(f"Fixture needs optional {codec} encoder")
    assert generated.returncode == 0, generated.stderr
    direct = json.loads(subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_frames", "-show_entries",
         "frame=pts:stream=time_base", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=5,
    ).stdout)
    expected_pts = [int(frame["pts"]) for frame in direct["frames"]]
    timebase = Fraction(direct["streams"][0]["time_base"])
    assert len(set(b - a for a, b in zip(expected_pts[:-1], expected_pts[1:], strict=True))) > 1

    raw = path.read_bytes()
    processes = []
    run = subprocess.run

    def track(argv, **kwargs):
        processes.append(argv)
        return run(argv, **kwargs)

    monkeypatch.setattr(video_frames.subprocess, "run", track)
    timeline = video_frames.extract_video_timeline(raw)
    assert [os.path.basename(argv[argv.index("--") + 1]) for argv in processes] == ["ffprobe", "ffmpeg"]
    assert "--fsize=2000000" in processes[1]
    assert all(argv[argv.index("-protocol_whitelist") + 1] in {"pipe", "fd,pipe"} for argv in processes)
    assert timeline.sha256 == hashlib.sha256(raw).hexdigest()
    assert (timeline.width, timeline.height) == (64, 64)
    assert 4 <= len(timeline.frames) <= 8
    assert timeline.frames[0].decoded_index == 0 and timeline.frames[-1].decoded_index == 5
    assert len({frame.png for frame in timeline.frames}) == len(timeline.frames)
    for frame in timeline.frames:
        assert frame.pts == expected_pts[frame.decoded_index]
        assert Fraction(frame.time_base) == timebase
        assert frame.timestamp_seconds == float(timebase * frame.pts)


def test_timeline_does_not_invent_timestamps_for_missing_log_or_unmatched_png():
    with pytest.raises(video_frames.VideoFrameError, match="timestamps could not be matched"):
        video_frames._timeline_rows(b"", (b"fixture PNG marker",))
    with pytest.raises(video_frames.VideoFrameError, match="presentation indices"):
        video_frames._timeline_rows(
            b"[showinfo@decoded @ 0x1] config in time_base: 1/24, frame_rate: 24/1\n"
            b"[showinfo@decoded @ 0x1] n: 1 pts: 5 pts_time:0.208333\n",
            (b"fixture PNG marker",),
        )



def test_timeline_rejects_explicit_missing_pts_even_if_other_rows_match():
    log = (
        b"[showinfo@decoded @ 0x1] config in time_base: 1/24, frame_rate: 24/1\n"
        b"[showinfo@sampled @ 0x2] config in time_base: 1/24, frame_rate: 24/1\n"
        b"[showinfo@decoded @ 0x1] n: 0 pts: 0 pts_time:0\n"
        b"[showinfo@sampled @ 0x2] n: 0 pts: 0 pts_time:0\n"
        b"[showinfo@decoded @ 0x1] n: 1 pts: NOPTS pts_time:NOPTS\n"
    )
    with pytest.raises(video_frames.VideoFrameError, match="timing records"):
        video_frames._timeline_rows(log, (b"fixture PNG marker",))


def test_tracking_selects_more_actual_frames_from_short_vfr_video(tmp_path, monkeypatch):
    import json
    from fractions import Fraction

    for binary in ("ffmpeg", "ffprobe", "prlimit"):
        if shutil.which(binary, path=os.defpath) is None or not hasattr(os, "memfd_create"):
            pytest.skip("Tracking dependencies are optional")
    path = tmp_path / "dense.mp4"
    made = subprocess.run(
        [shutil.which("ffmpeg", path=os.defpath), "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "testsrc2=size=96x64:rate=24:duration=2.5",
         "-vf", "select='not(eq(mod(n,5),2))'", "-fps_mode", "vfr", "-an", "-c:v", "libx264",
         "-threads", "1", "-movflags", "+faststart", str(path)], capture_output=True, timeout=5, check=False,
    )
    if made.returncode and b"Unknown encoder" in made.stderr:
        pytest.skip("Fixture needs libx264 encoder")
    assert made.returncode == 0, made.stderr
    raw = path.read_bytes()
    normal = video_frames.extract_video_timeline(raw)
    scan = json.loads(subprocess.run(
        [shutil.which("ffprobe", path=os.defpath), "-v", "error", "-select_streams", "v:0", "-show_frames",
         "-show_entries", "frame=pts:stream=time_base", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=5,
    ).stdout)
    pts = [int(row["pts"]) for row in scan["frames"]]
    time_base = Fraction(scan["streams"][0]["time_base"])
    assert len({b - a for a, b in zip(pts[:-1], pts[1:], strict=True)}) > 1
    calls = []
    run = subprocess.run

    def track(argv, **kwargs):
        calls.append(argv)
        return run(argv, **kwargs)

    monkeypatch.setattr(video_frames.subprocess, "run", track)
    dense = video_frames.extract_video_timeline(raw, profile="tracking")
    assert dense.profile == "tracking" and normal.profile == "timeline"
    assert len(normal.frames) <= 8 < len(dense.frames) <= 16
    assert len(dense.frames) == 16
    assert dense.frames[0].timestamp_seconds == 0 and dense.frames[-1].timestamp_seconds >= 2.3
    assert len({row.png for row in dense.frames}) == len(dense.frames)
    for row in dense.frames:
        assert row.pts == pts[row.decoded_index]
        assert Fraction(row.time_base) == time_base
        assert row.timestamp_seconds == float(row.pts * time_base)
    assert [os.path.basename(argv[argv.index("--") + 1]) for argv in calls] == ["ffprobe", "ffmpeg"]
    assert calls[1][calls[1].index("-fs") + 1] == "25000000"
    assert all(argv[argv.index("-protocol_whitelist") + 1] == "pipe" for argv in calls)


def test_tracking_preserves_source_geometry_and_bounds_hd_pngs(tmp_path):
    for binary in ("ffmpeg", "ffprobe", "prlimit"):
        if shutil.which(binary, path=os.defpath) is None or not hasattr(os, "memfd_create"):
            pytest.skip("Tracking dependencies are optional")
    output = tmp_path / "hd.mp4"
    generated = subprocess.run(
        [shutil.which("ffmpeg", path=os.defpath), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "testsrc2=size=960x540:rate=6:duration=0.5", "-an", "-c:v", "libx264", "-threads", "1",
         "-movflags", "+faststart", str(output)], capture_output=True, timeout=5, check=False,
    )
    if generated.returncode and b"Unknown encoder" in generated.stderr:
        pytest.skip("Fixture needs libx264 encoder")
    assert generated.returncode == 0, generated.stderr
    raw = output.read_bytes()
    dense = video_frames.extract_video_timeline(raw, profile="tracking")
    assert (dense.width, dense.height) == (960, 540)
    assert (dense.frame_width, dense.frame_height) == (896, 504)
    assert all(struct.unpack_from(">II", item.png, 16) == (896, 504) for item in dense.frames)


def test_tracking_refuses_unknown_or_long_duration_before_decode(tmp_path, monkeypatch):
    raw = _generate(tmp_path, "mp4", "libx264")
    monkeypatch.setattr(video_frames.shutil, "which", lambda name, **kwargs: f"/usr/bin/{name}")

    def fail(*a, **kw):
        pytest.fail("Tracking should fail before decoding.")

    monkeypatch.setattr(video_frames, "_run", fail)
    monkeypatch.setattr(video_frames, "_video_info", lambda *a: video_frames._VideoInfo("h264", 64, 64))
    with pytest.raises(video_frames.VideoFrameError, match="unknown duration"):
        video_frames.extract_video_timeline(raw, profile="tracking")
    monkeypatch.setattr(video_frames, "_video_info", lambda *a: video_frames._VideoInfo("h264", 64, 64, 6.1, "video_stream"))
    with pytest.raises(video_frames.VideoFrameError, match="six seconds"):
        video_frames.extract_video_timeline(raw, profile="tracking")
