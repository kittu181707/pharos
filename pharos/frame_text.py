"""Bounded local OCR word boxes in displayed image coordinates, for review."""
from __future__ import annotations

import csv
import io
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from time import monotonic

from PIL import Image, ImageOps, UnidentifiedImageError

_SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"
_MAX_PIXELS = 4_000_000


@dataclass(frozen=True)
class OCRWord:
    text: str
    box: tuple[float, float, float, float]
    engine_score: float
    line: str


def normalized_photo(raw: bytes) -> tuple[bytes, int, int] | None:
    """Accept one bounded PNG/JPEG and strip EXIF before sending pixels to helpers."""
    try:
        with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as src:
            if min(src.size) < 1 or src.width * src.height > _MAX_PIXELS or getattr(src, "n_frames", 1) != 1:
                return None
            image = ImageOps.exif_transpose(src).convert("RGBA")
            canvas = Image.new("RGBA", image.size, "white")
            raster = Image.alpha_composite(canvas, image).convert("RGB")
            out = io.BytesIO()
            raster.save(out, "PNG")
            return out.getvalue(), raster.width, raster.height
    except (Image.DecompressionBombError, UnidentifiedImageError, OSError, ValueError):
        return None


def parse_words(raw: bytes, width: int, height: int) -> list[OCRWord]:
    result: list[OCRWord] = []
    if width <= 0 or height <= 0:
        return result
    rows = csv.DictReader(io.StringIO(raw[:96_000].decode("utf-8", errors="replace")), delimiter="\t")
    for row in rows:
        if len(result) == 120:
            break
        try:
            if row["level"] != "5":
                continue
            text = re.sub(r"[\x00-\x1f\x7f]+", " ", row["text"]).strip()
            x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
            score = float(row["conf"]) / 100
            if not (text and len(text) <= 160 and math.isfinite(score) and 0 <= score <= 1):
                continue
            if not (0 <= x < x + w <= width and 0 <= y < y + h <= height):
                continue
            line = ".".join(str(int(row[k])) for k in ("page_num", "block_num", "par_num", "line_num"))
        except (ValueError, KeyError, TypeError):
            continue
        result.append(OCRWord(text, (x / width, y / height, (x + w) / width, (y + h) / height), score, line))
    return result


def locate_text(frame: bytes, width: int, height: int, *, timeout: float = 4,
                single_line: bool = False) -> tuple[str, list[OCRWord]]:
    exe = shutil.which("tesseract", path=_SYSTEM_PATH)
    if exe is None:
        return "unavailable", []
    if timeout <= 0.1:
        return "budget_exhausted", []
    try:
        data = subprocess.run(
            [exe, "stdin", "stdout", "-l", "eng", "--psm", "7" if single_line else "11", "tsv"],
            input=frame, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=min(4, timeout),
            check=True, env={"LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1"},
        ).stdout
        if len(data) > 96_000:
            return "budget_exhausted", []
        words = parse_words(data, width, height)
        return ("review_only" if words else "no_text"), words
    except subprocess.TimeoutExpired:
        return "timeout", []
    except (OSError, subprocess.SubprocessError):
        return "unavailable", []


def _quality(words: list[OCRWord]) -> float:
    return sum(min(length, 18) * max(0, row.engine_score - 0.55)
               for row in words if (length := sum(c.isalnum() for c in row.text)) >= 2)


def _back_project(box: tuple[float, float, float, float], turn: int) -> tuple[float, float, float, float]:
    l, t, r, b = box
    return {90: (1 - b, l, 1 - t, r), 180: (1 - r, 1 - b, 1 - l, 1 - t), 270: (t, 1 - r, b, 1 - l)}[turn]


def locate_frame_text(frame: bytes, width: int, height: int, *, timeout: float = 8,
                      try_cardinal: bool = True) -> tuple[str, list[OCRWord], int]:
    """Recover sideways labels without moving the source-coordinate evidence."""
    deadline = monotonic() + timeout
    status, words = locate_text(frame, width, height, timeout=timeout)
    quality = _quality(words)
    credible = sum(len(row.text) for row in words if row.engine_score >= 0.8 and row.text.isalpha())
    if not try_cardinal or status in {"unavailable", "timeout", "budget_exhausted"} or (quality >= 7 and credible >= 10):
        return status, words, 0
    with Image.open(io.BytesIO(frame), formats=("PNG",)) as image:
        low, high = image.convert("L").getextrema()
        if high - low < 12:
            return status, words, 0
        candidates = []
        for turn in (90, 270, 180):
            remaining = deadline - monotonic()
            if remaining < 0.2:
                break
            rotated = image.rotate(turn, expand=True)
            out = io.BytesIO()
            rotated.save(out, "PNG")
            found, rotated_words = locate_text(out.getvalue(), rotated.width, rotated.height, timeout=remaining)
            if found == "review_only":
                candidates.append((_quality(rotated_words), turn, rotated_words))
    candidates.sort(key=lambda row: (-row[0], row[1]))
    if not candidates or candidates[0][0] < max(4.5, quality * 1.25 + 1.5):
        return status, words, 0
    first_score, turn, selected = candidates[0]
    # Two competitive orientations can contain different strings. Do not
    # silently switch to a marginally higher uncalibrated engine score.
    if len(candidates) > 1 and candidates[1][0] >= 0.85 * first_score:
        return ("orientation_uncertain" if not words else status), words, 0
    return "review_only", [
        OCRWord(row.text, _back_project(row.box, turn), row.engine_score, row.line) for row in selected
    ], turn


def locate_label(frame: bytes, width: int, height: int, region: tuple[float, float, float, float],
                 *, timeout: float = 4) -> tuple[str, list[OCRWord]]:
    l, t, r, b = region
    x1, y1, x2, y2 = (round(l * width), round(t * height), round(r * width), round(b * height))
    if x2 - x1 < 8 or y2 - y1 < 7:
        return "region_too_small", []
    with Image.open(io.BytesIO(frame), formats=("PNG",)) as image:
        crop = image.crop((x1, y1, x2, y2))
    # Padding keeps characters touching a crop edge from disappearing.
    pad = 4
    prepared = ImageOps.expand(crop, border=pad, fill="white")
    scale = min(4.0, 1400 / max(prepared.size))
    prepared = prepared.resize((max(1, round(prepared.width * scale)), max(1, round(prepared.height * scale))),
                               Image.Resampling.LANCZOS)
    out = io.BytesIO()
    prepared.save(out, "PNG")
    status, words = locate_text(out.getvalue(), prepared.width, prepared.height, timeout=timeout, single_line=True)
    cw, ch = crop.size
    remapped = []
    for word in words:
        a, d, c, e = word.box
        xyxy = ((x1 + max(0.0, a * (cw + 2 * pad) - pad)) / width,
                (y1 + max(0.0, d * (ch + 2 * pad) - pad)) / height,
                (x1 + min(float(cw), c * (cw + 2 * pad) - pad)) / width,
                (y1 + min(float(ch), e * (ch + 2 * pad) - pad)) / height)
        if xyxy[0] < xyxy[2] and xyxy[1] < xyxy[3]:
            remapped.append(OCRWord(word.text, xyxy, word.engine_score, word.line))
    return ("no_text" if status == "review_only" and not remapped else status), remapped
