"""Download real public-domain/CC job-site clips, extract 16 kHz mono WAVs, and verify SHA-256."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES_PATH = ROOT / "eval" / "audio_sources.json"
DEFAULT_DEST = Path(os.environ.get("PHAROS_SITE_AUDIO_DIR", r"D:\early-access\site_audio"))

CLIPS = [
    ("miller_park_crane", "File:Big Blue crane collapse at Miller Park.webm"),
    ("hurricane_electrical_safety", "File:Electrical Safety During a Hurricane.webm"),
    ("smart_grid_doe", "File:What Is the Smart Grid-.webm"),
    ("usace_lock_dam", "File:Corps of Engineers Wraps Up Dredging Contract Near Lock and Dam xlbvQ-hK TE.webm"),
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "pharos-eval/0.2"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "pharos-eval/0.2"})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)


def fetch_all(dest_dir: Path = DEFAULT_DEST, *, write_sources: bool = False) -> list[dict]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if SOURCES_PATH.is_file() and not write_sources:
        entries = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
        for item in entries:
            wav_path = dest_dir / item["filename"]
            if wav_path.is_file() and _sha256(wav_path) == item["sha256"]:
                print(f"Verified existing: {wav_path.name} ({item['sha256'][:12]})")
                continue
            raw_ext = Path(item["direct_url"]).suffix or ".webm"
            raw_path = dest_dir / f"{item['id']}_src{raw_ext}"
            print(f"Downloading {item['direct_url']} -> {wav_path.name}")
            _download_file(item["direct_url"], raw_path)
            subprocess.run([
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(raw_path), "-t", "30", "-vn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16",
                str(wav_path),
            ], check=True)
            raw_path.unlink(missing_ok=True)
            digest = _sha256(wav_path)
            if digest != item["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {wav_path.name}: expected {item['sha256']}, got {digest}")
            print(f"Verified downloaded: {wav_path.name} ({digest[:12]})")
        return entries

    entries = []
    for cid, title in CLIPS:
        qs = urllib.parse.urlencode({
            "action": "query",
            "titles": title,
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata|mime",
            "format": "json",
        })
        data = _fetch_json(f"https://commons.wikimedia.org/w/api.php?{qs}")
        page = next(iter(data["query"]["pages"].values()))
        ii = page["imageinfo"][0]
        em = ii.get("extmetadata", {})
        direct_url = ii["url"].split("?")[0]
        page_url = f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
        raw_ext = Path(direct_url).suffix or ".webm"
        raw_path = dest_dir / f"{cid}_src{raw_ext}"
        wav_path = dest_dir / f"{cid}.wav"
        print(f"Downloading {cid} -> {wav_path.name}")
        _download_file(direct_url, raw_path)
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(raw_path), "-t", "30", "-vn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16",
            str(wav_path),
        ], check=True)
        raw_path.unlink(missing_ok=True)
        sha = _sha256(wav_path)
        dur_out = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(wav_path),
        ], text=True).strip()
        entries.append({
            "id": cid,
            "title": title,
            "filename": wav_path.name,
            "page_url": page_url,
            "direct_url": direct_url,
            "license_name": em.get("LicenseShortName", {}).get("value", "Public domain"),
            "license_url": em.get("LicenseUrl", {}).get("value", "https://creativecommons.org/publicdomain/mark/1.0/"),
            "author": em.get("Artist", {}).get("value", "U.S. Government"),
            "download_date": "2026-12-08",
            "duration_seconds": round(float(dur_out), 2),
            "sample_rate_hz": 16000,
            "channels": 1,
            "sha256": sha,
        })
        print(f"  {wav_path.name}: {dur_out}s, sha256={sha[:12]}")
    SOURCES_PATH.parent.mkdir(parents=True, exist_ok=True)
    SOURCES_PATH.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    return entries


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--write-sources", action="store_true")
    args = parser.parse_args()
    fetch_all(args.dest, write_sources=args.write_sources)
