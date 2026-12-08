"""Controlled OCR stress: term and number recovery, not jobsite accuracy."""
import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pharos.frame_text import _back_project, locate_frame_text, locate_text


def synthetic_plate(case):
    palette = (181, 145) if case == "low" else (245, 20)
    bg, fg = palette
    template = Image.new("RGB", (640, 208), (bg,) * 3)
    if case != "blank":
        draw = ImageDraw.Draw(template)
        draw.text((30, 38), "PUMP TAG 26", fill=(fg,) * 3, font=ImageFont.load_default(size=37))
        draw.text((30, 102), "SHIP WEIGHT 40 KG", fill=(fg,) * 3, font=ImageFont.load_default(size=37))
    if case == "small":
        template = template.resize((320, 104), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(.55))
    if case in {"90", "180", "270"}:
        template = template.rotate(int(case), expand=True)
    encoded = io.BytesIO()
    template.save(encoded, "PNG")
    return template.width, template.height, encoded.getvalue()


@pytest.mark.parametrize("case", ["clean", "low", "small", "90", "180", "270", "blank"])
def test_cardinal_ocr_recovers_critical_words_without_moving_boxes(case):
    if not shutil.which("tesseract"):
        pytest.skip("Local Tesseract is optional")
    width, height, img = synthetic_plate(case)
    expected = {"PUMP", "TAG", "26", "SHIP", "WEIGHT", "40", "KG"}
    baseline, raw = locate_text(img, width, height)
    status, words, turn = locate_frame_text(img, width, height)
    if baseline == "unavailable":
        pytest.skip("Local English Tesseract language resources are optional")
    if case == "blank":
        assert status == "no_text" and not words and turn == 0
        return
    assert status == "review_only"
    assert expected <= {row.text.upper() for row in words}
    if case in {"90", "180", "270"}:
        assert turn == (360 - int(case)) % 360
        assert len(expected & {row.text.upper() for row in raw}) < len(expected)
    else:
        assert turn == 0
    for word in words:
        l, t, r, b = word.box
        assert 0 <= l < r <= 1 and 0 <= t < b <= 1


@pytest.mark.parametrize(("angle", "expected"), [
    (90, (0.3, 0.1, 0.8, 0.4)), (180, (0.6, 0.3, 0.9, 0.8)), (270, (0.2, 0.6, 0.7, 0.9)),
])
def test_coordinate_inverse_uses_original_raster(angle, expected):
    assert _back_project((0.1, 0.2, 0.4, 0.7), angle) == pytest.approx(expected)
