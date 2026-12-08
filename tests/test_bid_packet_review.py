"""Quote packet regression tests exercise actual PDF parsing and the local CLI."""
import hashlib
from io import BytesIO
import json

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos import bid_documents
from pharos.bid_documents import main, preview_bid_document, preview_bid_packet


def _pdf(*pages):
    data = BytesIO()
    canvas = Canvas(data)
    for lines in pages:
        for row, line in enumerate(lines):
            canvas.drawString(60, 730 - 20 * row, line)
        canvas.showPage()
    canvas.save()
    return data.getvalue()


def test_cited_annex_is_not_assumed_present_or_cleared():
    quotation = _pdf(["Grand total: USD 28,900", "Warranty as specified in Annex C."],
                     ["[1] Delivery is contingent upon approved release."])
    annex = _pdf(["Annex C - commercial terms"], ["[2] Our promise does not cover field labor.",
                                                    "[3] Replacement is limited to parts.",
                                                    "[4] Removal remains at buyer's expense."])
    report = preview_bid_packet(("quote.pdf", quotation), (("additional.pdf", annex),))
    ref, = [s for s in report.quotation.signals if s.kind == "attachment_reference"]
    assert ref.page == 1 and ref.sha256 == hashlib.sha256(quotation).hexdigest()
    assert ref.quote == "Warranty as specified in Annex C."
    assert any(s.page == 2 and s.kind == "conditions" for s in report.quotation.signals)
    attached, = report.supplied_attachments
    assert attached.document == "additional.pdf" and attached.sha256 == hashlib.sha256(annex).hexdigest()
    assert {(s.kind, s.page, s.quote) for s in attached.signals} >= {
        ("exclusion", 2, "[2] Our promise does not cover field labor."),
        ("conditions", 2, "[3] Replacement is limited to parts."),
        ("exclusion", 2, "[4] Removal remains at buyer's expense."),
    }
    assert any("not matched automatically" in item for item in report.needs_human)
    assert any("No price, warranty, scope or executable offer" in item for item in report.needs_human)
    dumped = report.model_dump()
    assert not {"price", "warranty_months", "award_eligible", "executable_offer"} & dumped.keys()
    standalone = preview_bid_document("quote.pdf", quotation)
    assert any("Obtain and verify referenced annexes" in item for item in standalone.needs_human)


def test_long_footnote_retains_qualifier_at_end():
    text = "Repeated layout artefact " * 100 + "Warranty does not cover field labor."
    result = preview_bid_document("quote.txt", text.encode())
    signal, = [s for s in result.signals if s.kind == "exclusion"]
    assert len(signal.quote) == bid_documents.MAX_QUOTE
    assert "does not cover field labor" in signal.quote
    assert signal.quote in text


def test_attachment_cli_keeps_per_document_provenance(tmp_path, capsys):
    primary = tmp_path / "quote.txt"
    terms = tmp_path / "terms.txt"
    primary.write_text("Base price: 25000. See attached terms.", encoding="utf-8")
    terms.write_text("Payment terms: net 30, provided that the credit review passes.", encoding="utf-8")
    assert main([str(primary), "--attachment", str(terms)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["quotation"]["document"] == "quote.txt"
    assert result["supplied_attachments"][0]["document"] == "terms.txt"
    assert any(s["kind"] == "conditions" for s in result["supplied_attachments"][0]["signals"])


def test_packets_fail_before_parsing_when_count_or_combined_bytes_exceeded(monkeypatch):
    small_text = ("quote.txt", b"Warranty is limited to building materials.")
    with pytest.raises(ValueError, match="files per bid packet"):
        preview_bid_packet(small_text, (small_text,) * bid_documents.MAX_PACKET_DOCUMENTS)
    monkeypatch.setattr(bid_documents, "MAX_PACKET_BYTES", len(small_text[1]) + 1)
    with pytest.raises(ValueError, match="byte limit"):
        preview_bid_packet(small_text, (small_text,))


def test_damaged_attachment_remains_in_review_as_unreadable():
    quotation = ("offer.txt", b"Grand total: 25000 USD. Subject to Annex C.")
    damaged = ("Annex-C.pdf", b"%PDF-1.7\nnot a readable PDF")
    result = preview_bid_packet(quotation, (damaged,))
    annex, = result.supplied_attachments
    assert annex.sha256 == hashlib.sha256(damaged[1]).hexdigest()
    assert annex.unavailable_text_pages == [1] and annex.signals == []
    assert any("without reliable native text" in hint for hint in annex.needs_human)
    assert any(signal.kind == "attachment_reference" for signal in result.quotation.signals)
