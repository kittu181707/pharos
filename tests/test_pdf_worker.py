import io
import os

import pytest
from reportlab.pdfgen import canvas

from pharos import pdf_worker
from pharos.ingest import parse_bytes


def fixture_pdf():
    output = io.BytesIO()
    doc = canvas.Canvas(output)
    doc.drawString(80, 720, "Synthetic transformer submittal.")
    doc.drawString(80, 700, "Rated capacity: 75 kVA.")
    doc.showPage()
    doc.save()
    return output.getvalue()


@pytest.mark.skipif(os.name != "posix", reason="PDF process worker requires POSIX")
def test_worker_preserves_readable_text_and_evidence(monkeypatch):
    payload = fixture_pdf()
    baseline = parse_bytes("fixture.pdf", payload, "library")
    monkeypatch.setenv("PHAROS_PDF_PROCESS_ISOLATION", "1")
    limited = parse_bytes("fixture.pdf", payload, "library")
    assert limited.sha256 == baseline.sha256
    assert limited.pages == baseline.pages
    assert limited.pages[0].status == "ok"


@pytest.mark.skipif(os.name != "posix", reason="PDF process worker requires POSIX")
def test_timeout_and_unreadable_pdf_degrade_without_in_process_fallback(monkeypatch):
    monkeypatch.setenv("PHAROS_PDF_PROCESS_ISOLATION", "1")
    result = parse_bytes("bad.pdf", b"%PDF-1.5\nnot a readable document", "library")
    assert result.pages[0].status == "unreadable" and result.parse_error
    monkeypatch.setattr(pdf_worker, "MAX_WALL_SECONDS", 0)
    timeout = parse_bytes("fixture.pdf", fixture_pdf(), "library")
    assert timeout.pages[0].status == "unreadable"
    assert "PDFWorkerError" in timeout.parse_error
