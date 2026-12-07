import hashlib
from io import BytesIO

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos.bid_documents import _scan, preview_bid_document
from pharos.ingest import Page, ParsedDocument


def test_native_pdf_flags_excluded_footnote_and_never_accepts_bid_amounts():
    out = BytesIO()
    pdf = Canvas(out)
    pdf.drawString(60, 740, "Unit price: 2500.00")
    pdf.drawString(60, 710, "Payment terms: 10% deposit")
    pdf.showPage()
    pdf.drawString(60, 50, "[3] Freight is excluded; delivery is by others.")
    pdf.save()
    original = out.getvalue()
    report = preview_bid_document("quote.pdf", original)
    assert report.sha256 == hashlib.sha256(original).hexdigest()
    assert report.pages == 2
    excluded, = [r for r in report.signals if r.kind == "exclusion"]
    assert excluded.page == 2 and excluded.extraction == "document_text" and "[3]" in excluded.quote
    assert "No amount" in report.notice and "amount" not in report.model_dump()


def test_unreadable_and_ocr_are_explicit_review_only():
    doc = ParsedDocument(role="bid", name="scan.pdf", sha256="a" * 64, kind="pdf", pages=[
        Page(number=1, status="unreadable", text="", ocr_text="Warranty: check source"),
        Page(number=2, status="unreadable", text=""),
    ])
    report = _scan(doc)
    assert report.unavailable_text_pages == [1, 2] and report.ocr_review_pages == [1]
    assert report.signals[0].extraction == "ocr_requires_review"
    with pytest.raises(ValueError, match="PDF header"):
        preview_bid_document("fake.pdf", b"not a PDF")
