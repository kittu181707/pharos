"""Download and SHA-256 verify the pinned whisper.cpp ggml-base.en model."""
from __future__ import annotations

import argparse
import hashlib
import os
import urllib.request
from pathlib import Path

MODEL_REVISION = "5359861c739e955e79d9a303bcbc70fb988958b1"
MODEL_FILENAME = "ggml-base.en.bin"
MODEL_URL = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{MODEL_REVISION}/{MODEL_FILENAME}"
MODEL_SHA256 = "a03779c86df3323075f5e796cb2ce5029f00ec8869eee3fdfb897afe36c6d002"
DEFAULT_DEST = Path(os.environ.get("PHAROS_WHISPER_MODEL_DIR", r"D:\early-access\whisper_models")) / MODEL_FILENAME


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_model(dest: Path = DEFAULT_DEST) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256_file(dest) == MODEL_SHA256:
        print(f"Verified existing model: {dest} ({MODEL_SHA256})")
        return dest
    tmp = dest.with_suffix(".tmp")
    print(f"Downloading {MODEL_URL} -> {dest}")
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "pharos-eval/0.2"})
    with urllib.request.urlopen(req, timeout=180) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    digest = sha256_file(tmp)
    if digest != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"SHA-256 mismatch for {MODEL_FILENAME}: expected {MODEL_SHA256}, got {digest}")
    tmp.replace(dest)
    print(f"Downloaded and verified: {dest} ({digest})")
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args()
    fetch_model(args.dest)
