from __future__ import annotations

import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from pharos import extract
from pharos.ingest import parse_bytes


def scanned_pdf() -> bytes:
    image = Image.new("RGB", (1500, 850), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("DejaVuSans.ttf", 56) if shutil.which("tesseract") else ImageFont.load_default()
    draw.multiline_text((75, 110), "Supplier transformer quotation\nLead time: 30 weeks ARO\nPrimary voltage: 480 V", font=font, fill="black", spacing=20)
    raw = io.BytesIO()
    image.save(raw, "PDF")
    return raw.getvalue()


def verify_review_only(monkeypatch, raw, executable):
    monkeypatch.setenv("PHAROS_OCR_EXECUTABLE", executable)
    doc = parse_bytes("scanned.pdf", raw, "alternate")
    assert doc.ref().ocr_review_pages == [1] and doc.ref().unreadable_pages == [1]
    assert "30 weeks" in doc.pages[0].ocr_text
    fields = extract.extract_document(doc)
    assert fields["lead_time_weeks"].status == "could_not_read"
    assert fields["primary_voltage_v"].value is None


def test_ocr_review_does_not_populate_fields(monkeypatch):
    monkeypatch.setattr("pharos.ingest._ocr_review_text", lambda *_: "Lead time: 30 weeks ARO\nPrimary voltage: 480 V")
    verify_review_only(monkeypatch, scanned_pdf(), "fixture")


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="real Tesseract CLI unavailable")
def test_local_tesseract_reads_image_only_pdf_for_review(monkeypatch):
    verify_review_only(monkeypatch, scanned_pdf(), "tesseract")


def test_ocr_candidates_have_only_transcribed_quotes_and_review_status(monkeypatch):
    from pharos.store import Store

    monkeypatch.setenv("PHAROS_OCR_EXECUTABLE", "fixture")
    monkeypatch.setattr("pharos.ingest._ocr_review_text", lambda *_: "Lead time: 30 weeks ARO\nPrimary voltage: 480 V")
    document = parse_bytes("scan.pdf", scanned_pdf(), "alternate")
    store = Store(":memory:")
    store.ensure_case("scan-test")
    store.add_document("scan-test", document)
    page = store.get_page("scan-test", document.sha256, 1)
    lead = next(c for c in page["ocr_review_candidates"] if c["field"] == "lead_time_weeks")
    assert lead["status"] == "needs_review" and lead["source_type"] == "ocr"
    assert lead["value"] == 30 and lead["evidence_score"] <= 0.5
    assert lead["quotes"] == ["Lead time: 30 weeks ARO"] and page["status"] == "unreadable"


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="real Tesseract CLI unavailable")
def test_rotated_raster_pdf_uses_review_only_ocr_with_process_limits(monkeypatch):
    import os
    if os.name != "posix":
        pytest.skip("isolated PDF worker requires POSIX")
    image = Image.new("RGB", (1300, 800), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("DejaVuSans.ttf", 56)
    draw.multiline_text((75, 110), "Supplier quotation\nLead time: 30 weeks ARO\nPrimary voltage: 480 V",
                        font=font, fill="black", spacing=20)
    raw = io.BytesIO()
    image.rotate(90, expand=True).save(raw, "PDF")
    monkeypatch.setenv("PHAROS_PDF_PROCESS_ISOLATION", "1")
    monkeypatch.setenv("PHAROS_OCR_ROTATION_REVIEW", "1")
    verify_review_only(monkeypatch, raw.getvalue(), shutil.which("tesseract"))
