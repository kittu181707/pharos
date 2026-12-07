"""Replay synthetic, exact-reference local base.en speech and non-speech clips."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import statistics
import subprocess
import time
import wave
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from pharos.whisper_speech import transcribe_whisper_audio

_FFMPEG = "/usr/bin/ffmpeg"
_HUMAN_RECORDING_SHA256 = "59dfb9a4acb36fe2a2affc14bacbee2920ff435cb13cc314a08c13f66ba7860e"
_HUMAN_RECORDING_REFERENCE = (
    "and so my fellow americans ask not what your country can do for you "
    "ask what you can do for your country"
)
_CASES = (
    {"id": "tag-delayed", "reference": "check the tag", "voice": "rms", "delay_ms": 900},
    {"id": "serial-delayed", "reference": "read out the serial number", "voice": "slt", "delay_ms": 1250},
    {"id": "short-urgent", "reference": "stop", "voice": "slt", "pad": 0},
    {"id": "clean-number-unit", "reference": "verify sixty eight inches before moving four thousand pounds",
     "voice": "slt", "critical": ["68 inches", "4000 pounds"]},
    {"id": "low-pink", "reference": "confirm the switchgear enclosure is dry before energizing",
     "voice": "rms", "pace": 0.9, "noise": "pink", "amplitude": 0.01},
    {"id": "mid-white", "reference": "shipment arrives in fourteen weeks not forty weeks",
     "voice": "slt", "pace": 1.15, "noise": "white", "amplitude": 0.05, "critical": ["14 weeks", "not 40 weeks"]},
    {"id": "strong-pink", "reference": "the load limit is fifteen hundred pounds",
     "voice": "awb", "noise": "pink", "amplitude": 0.18, "critical": ["1500 pounds"]},
    {"id": "silence", "reference": "", "lavfi": "anullsrc=r=16000:cl=mono:d=3"},
    {"id": "steady-pink", "reference": "", "lavfi": "anoisesrc=color=pink:amplitude=0.3:r=16000:d=4:seed=7"},
    {"id": "building-hum", "reference": "", "lavfi": "aevalsrc=0.1*sin(2*PI*90*t)+0.04*sin(2*PI*300*t):s=16000:d=5"},
    {"id": "alarm-tone", "reference": "", "lavfi": "sine=f=900:r=16000:d=4"},
    {"id": "brief-noise", "reference": "", "lavfi": "anoisesrc=color=white:amplitude=0.2:r=16000:d=0.25:seed=4"},
)


def fixture(case):
    prefix = [_FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i"]
    if "lavfi" in case:
        command = [*prefix, case["lavfi"], "-af", "apad=pad_dur=0.8"]
    else:
        source = f"flite=text={case['reference']}:voice={case['voice']}"
        edits = []
        if pace := case.get("pace"):
            edits.append(f"atempo={pace}")
        if delay := case.get("delay_ms"):
            edits.append(f"adelay={delay}")
        edits.append(f"apad=pad_dur={case.get('pad', 0.8)}")
        chain = ",".join(edits)
        if noise := case.get("noise"):
            command = [*prefix, source, "-f", "lavfi", "-i",
                       f"anoisesrc=color={noise}:amplitude={case['amplitude']}:r=16000:seed=19",
                       "-filter_complex", f"[0:a]{chain}[s];[s][1:a]amix=inputs=2:duration=first:normalize=0"]
        else:
            command = [*prefix, source, "-af", chain]
    pcm = subprocess.run(command + ["-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"],
                         capture_output=True, check=True, timeout=10).stdout
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)
    return out.getvalue()


def words(s):
    s = s.lower()
    for phrase, replacement in {
        "sixty eight": "68", "four thousand": "4000", "fifteen hundred": "1500",
        "fourteen": "14", "forty": "40", "switch gear": "switchgear",
    }.items():
        s = re.sub(r"\b" + phrase + r"\b", replacement, s)
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    return re.findall(r"[a-z0-9]+", s)


def distance(a, b):
    row = list(range(len(b) + 1))
    for k, x in enumerate(a, 1):
        new = [k]
        for j, y in enumerate(b, 1):
            new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def run(human_recording: Path | None = None):
    interfaces = [line.split(":", 1)[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
    routes = [line.split() for line in Path("/proc/net/route").read_text().splitlines()[1:] if line.strip()]
    if interfaces != ["lo"] or any(row[1] == "00000000" for row in routes):
        raise SystemExit("Run this isolated comparison inside a new no-egress Linux network namespace")
    supplied = [(case, fixture(case)) for case in _CASES]
    if human_recording:
        raw = human_recording.read_bytes()
        if hashlib.sha256(raw).hexdigest() != _HUMAN_RECORDING_SHA256:
            raise SystemExit("Expected the pinned whisper.cpp v1.9.6 samples/jfk.wav")
        supplied.append(({
            "id": "human-archive-jfk", "reference": _HUMAN_RECORDING_REFERENCE, "human": True,
            "source": "https://github.com/ggml-org/whisper.cpp/blob/v1.9.6/samples/jfk.wav",
        }, raw))
    rows = []
    for case, raw in supplied:
        started = time.monotonic()
        result = transcribe_whisper_audio(raw)
        wall = round(1000 * (time.monotonic() - started))
        text = " ".join(seg.text for seg in result.segments)
        normalized_reference = words(case["reference"])
        normalized_text = words(text)
        missing_critical = [phrase for phrase in case.get("critical", []) if not re.search(
            rf"(?<!\w){re.escape(phrase)}(?!\w)", " ".join(normalized_text),
        )]
        rows.append({
            **case, "wav_sha256": hashlib.sha256(raw).hexdigest(), "backend": asdict(result),
            "normalized_reference_words": len(normalized_reference),
            "normalized_word_errors": distance(normalized_reference, normalized_text),
            "critical_phrases_not_recovered": missing_critical, "wall_ms": wall,
        })
    speech = [row for row in rows if row["reference"] and not row.get("human")]
    nonspeech = [row for row in rows if not row["reference"]]
    human_speech = [row for row in rows if row.get("human")]
    errors, refs = sum(row["normalized_word_errors"] for row in speech), sum(row["normalized_reference_words"] for row in speech)
    return {
        "network": "separate Linux network namespace, loopback only and no IPv4 default route",
        "model_scope": "Digest-pinned local CPU. Synthetic task phrases and optional human archive control are reported separately. No jobsite recordings.",
        "model_versions": sorted({row["backend"]["model_version"] for row in rows if row["backend"]["model_version"]}),
        "ffmpeg_version": subprocess.run([_FFMPEG, "-version"], check=True, capture_output=True, text=True).stdout.splitlines()[0],
        "scoring": "Punctuation removed; compound switchgear and specified number spellings normalized. No timestamp or word tolerance in WER.",
        "wall_time_scope": "Single cold worker per case; wall time is illustrative and machine/load dependent.",
        "summary": {
            "speech_clips": len(speech), "normalized_word_errors": errors, "normalized_reference_words": refs,
            "normalized_wer": round(errors / refs, 4), "speech_median_wall_ms": statistics.median(row["wall_ms"] for row in speech),
            "critical_phrases_total": sum(len(row.get("critical", [])) for row in speech),
            "critical_phrases_recovered": sum(
                len(row.get("critical", [])) - len(row["critical_phrases_not_recovered"]) for row in speech
            ),
            "nonspeech_clips": len(nonspeech),
            "nonspeech_false_transcripts": sum(bool(row["backend"]["segments"]) for row in nonspeech),
            "status_counts": dict(sorted(Counter(row["backend"]["status"] for row in rows).items())),
            "nonspeech_confirmed_by_engine": sum(row["backend"]["status"] == "no_speech" for row in nonspeech),
            "human_archive_clips": len(human_speech),
            "human_archive_word_errors": sum(row["normalized_word_errors"] for row in human_speech),
            "human_archive_reference_words": sum(row["normalized_reference_words"] for row in human_speech),
        },
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--human-recording", type=Path, help="Optional pinned human archive fixture from upstream")
    args = parser.parse_args()
    current = run(args.human_recording)
    if args.baseline:
        before = json.loads(args.baseline.read_text(encoding="utf-8"))
        before = before.get("after", before)
        if [(row["id"], row["wav_sha256"]) for row in before["rows"]] != [
            (row["id"], row["wav_sha256"]) for row in current["rows"]
        ]:
            raise SystemExit("Baseline and current clips differ")
        current = {"before": before, "after": current}
    print(json.dumps(current, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
