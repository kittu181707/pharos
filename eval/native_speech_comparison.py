"""Synthetic paired comparison; no live recording or network access."""
import argparse
import hashlib
import io
import json
import os
import re
import statistics
import subprocess
import time
import wave
from dataclasses import asdict
from pathlib import Path

from pharos.local_speech import transcribe_pcm_wav
from pharos.whisper_speech import transcribe_whisper_audio

REFS = (
    "the switchgear delivery is delayed three weeks",
    "freight elevator clearance is sixty eight inches",
    "the purchase order is awaiting supplier confirmation",
    "the transformer nameplate reads eighteen hundred k v a",
    "do not approve the lift until the rigging is verified",
    "verify the serial number and record the damaged enclosure",
    "confirm the switchgear enclosure is dry before energizing",
)
ASSETS = {
    "tiny.en": "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f",
    "base.en": "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002",
}


def normalized(s):
    s = s.lower()
    for phrase, replacement in {"sixty eight": "68", "eighteen hundred": "1800", "three": "3",
                                "k v a": "kva", "switch gear": "switchgear", "name plate": "nameplate"}.items():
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


def fixture(ref, noisy):
    cmd = ["/usr/bin/ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
           f"flite=text={ref}:voice={'rms' if noisy else 'slt'}"]
    if noisy:
        cmd.extend(["-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.01:r=16000:seed=42",
                    "-filter_complex", "[0:a]atempo=0.90,apad=pad_dur=0.8[s];[s][1:a]amix=inputs=2:duration=first:normalize=0"])
    else:
        cmd.extend(["-af", "apad=pad_dur=0.8"])
    pcm = subprocess.run(cmd + ["-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"], capture_output=True,
                         check=True, timeout=12).stdout
    out = io.BytesIO()
    with wave.open(out, "wb") as wrapped:
        wrapped.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wrapped.writeframes(pcm)
    return out.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", required=True, type=Path)
    parser.add_argument("--cli-sha256", required=True)
    parser.add_argument("--tiny", required=True, type=Path)
    parser.add_argument("--base", required=True, type=Path)
    args = parser.parse_args()
    models = {"tiny.en": args.tiny.resolve(), "base.en": args.base.resolve()}
    os.environ.update(PHAROS_WHISPER_CLI=str(args.cli.resolve()), PHAROS_WHISPER_CLI_SHA256=args.cli_sha256)
    rows = []
    for i, ref in enumerate(REFS):
        noisy = i == 6
        raw = fixture(ref, noisy)
        row = {"reference": ref, "fixture": "rms_slow_with_seeded_pink_noise" if noisy else "slt_clean",
               "audio_wav_sha256": hashlib.sha256(raw).hexdigest()}
        for engine in ("pocketsphinx", *ASSETS):
            if engine in ASSETS:
                os.environ.update(PHAROS_WHISPER_MODEL=str(models[engine]),
                                  PHAROS_WHISPER_MODEL_SHA256=ASSETS[engine])
            start = time.monotonic()
            report = (transcribe_pcm_wav if engine == "pocketsphinx" else transcribe_whisper_audio)(raw)
            ms = round((time.monotonic() - start) * 1000)
            assert report.status == "review_only", report
            transcript = " ".join(seg.text for seg in report.segments)
            ref_words = normalized(ref)
            row[engine] = {"status": report.status, "transcript": transcript, "normalized_ref_words": len(ref_words),
                           "normalized_errors": distance(ref_words, normalized(transcript)), "wall_ms": ms,
                           "segments": [asdict(seg) for seg in report.segments]}
        rows.append(row)
    summary = {}
    for engine in ("pocketsphinx", *ASSETS):
        clean = [row[engine] for row in rows[:6]]
        errors, words = sum(r["normalized_errors"] for r in clean), sum(r["normalized_ref_words"] for r in clean)
        summary[engine] = {"six_clean_normalized_errors": errors, "six_clean_normalized_reference_words": words,
                           "six_clean_normalized_word_error_rate": round(errors / words, 4),
                           "six_clean_median_wall_ms": statistics.median(r["wall_ms"] for r in clean),
                           "additional_noisy_normalized_errors": rows[-1][engine]["normalized_errors"],
                           "additional_noisy_normalized_reference_words": rows[-1][engine]["normalized_ref_words"],
                           "additional_noisy_wall_ms": rows[-1][engine]["wall_ms"]}
    print(json.dumps(
        {"protocol": "Same six exact FFmpeg Flite slt jobsite phrases plus separately reported RMS synthetic male "
                     "voice at 0.90 pace and deterministic pink noise. Fresh subprocess per call; true transcript "
                     "given in reference. Normalize punctuation, switchgear/nameplate, kVA, and 3/68/1800 spellings. "
                     "Not human accent/noise validation, independent holdout or jobsite accuracy claim.",
         "assets": ASSETS, "summary": summary, "rows": rows}, indent=2))


if __name__ == "__main__":
    main()
