"""Buyer footnote coverage: the same evidence hold applies to submittals and libraries."""

import base64
from io import BytesIO
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

RATING = "Transformer rated capacity: 2,500 kVA"
NOTE = "At 1,500 m elevation only; confirm nameplate applicability for the delivery site."
OFFER = "Manufacturer: Example Equipment\nModel: EX-2500\nRated capacity: 2,500 kVA"


def _check(text, offer=OFFER):
    buyer = DocumentInput(role="spec", name="spec.txt", text=text)
    alternate = DocumentInput(role="alternate", name="offer.txt", text=offer)
    return core.check_submittal(CaseInput(documents=[buyer, alternate]), Store(":memory:"))


def _rating(requirements):
    return next(row for row in requirements if row.field == "rated_kva")


def test_cross_page_native_pdf_note_withholds_asserted_compliance():
    output = BytesIO()
    pdf = Canvas(output)
    pdf.drawString(50, 750, RATING + " (see Note 2).")
    pdf.showPage()
    pdf.drawString(50, 65, "Note 2: " + NOTE)
    pdf.save()
    buyer = DocumentInput(role="spec", name="buyer-spec.pdf", content_base64=base64.b64encode(output.getvalue()).decode())
    result = core.check_submittal(CaseInput(documents=[
        buyer, DocumentInput(role="alternate", name="offer.txt", text=OFFER),
    ]), Store(":memory:"))
    item = _rating(result.requirements)
    assert item.verdict == "needs_review" and item.confidence == 0
    assert item.requirement == item.submittal_value == 2500
    assert {(ev.page, ev.quote) for ev in item.requirement_evidence} == {
        (1, RATING + " (see Note 2)."), (2, "Note 2: " + NOTE),
    }
    assert all(e.verified and e.sha256 == item.requirement_evidence[0].sha256 for e in item.requirement_evidence)
    assert result.confidence == 0 and result.counts["complies"] == 0


@pytest.mark.parametrize("definition, text", [
    ("", "not located"),
    ("\n[A] " + NOTE, "qualifies"),
    ("\n[A] " + NOTE + "\fFootnote A: At sea level only.", "competing definitions"),
])
def test_bracket_note_absent_present_or_ambiguous_never_claims_compliance(definition, text):
    item = _rating(_check(RATING + " [A]" + definition).requirements)
    assert item.verdict == "needs_review"
    assert any(text in note for note in item.notes)
    expected = 3 if "competing" in text else 1 if "not located" in text else 2
    assert len(item.requirement_evidence) == expected
    assert all(e.verified for e in item.requirement_evidence)


def test_irrelevant_numbered_note_and_supplier_marker_do_not_change_buyer_verdict():
    result = _check(RATING + "\nNote 2: Product catalog released March 2023.", OFFER + " [2]")
    assert _rating(result.requirements).verdict == "complies"


def test_linked_qualifier_leaves_missing_supplier_evidence_missing():
    result = _check(RATING + " [1]\n[1] " + NOTE, "Manufacturer: Example Equipment\nModel: EX-2500\nWarranty: 5 years")
    item = _rating(result.requirements)
    assert item.verdict == "missing"
    assert item.submittal_value is None and item.searched["readable_pages"] == [1]
    assert len(item.requirement_evidence) == 2


def test_qualified_requirement_does_not_misreport_provisional_shortfall_as_definitive():
    item = _rating(_check(RATING + " [1]\n[1] " + NOTE, OFFER.replace("2,500 kVA", "1,500 kVA")).requirements)
    assert item.verdict == "needs_review"
    assert item.requirement == 2500 and item.submittal_value == 1500
    assert "note review required (1)" in item.basis


def test_library_alternative_does_not_bypass_buyer_note_review():
    buyer = DocumentInput(role="spec", name="spec.txt", text=RATING + " [1]\n[1] " + NOTE)
    catalog = DocumentInput(role="library", name="catalog.csv", text="model,rated_kva\nEX-2500,2500\n")
    result = core.find_alternatives(CaseInput(documents=[buyer, catalog]), Store(":memory:"))
    candidate, = result.candidates
    assert result.none_supported and candidate.verdict == "needs_confirmation"
    assert _rating(candidate.requirements).verdict == "needs_review"


def test_recovery_offer_is_gated_by_qualified_rating():
    package = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff"
    spec = Path(package, "spec.txt").read_text(encoding="utf-8").replace("2,500 kVA", "2,500 kVA [2]")
    spec += "\n[2] " + NOTE + "\n"
    docs = [DocumentInput(role="spec", name="buyer.txt", text=spec)] + [
        DocumentInput(role=role, path=str(package / f"{role}.{extension}"))
        for role, extension in [("alternate", "txt"), ("original", "txt"), ("logistics", "txt"), ("schedule", "json")]
    ]
    result = core.decide_and_ask(CaseInput(recovery_target_weeks=2, documents=docs), Store(":memory:"))
    assert _rating(result.requirement_checks).verdict == "needs_review"
    assert not next(option for option in result.options if option["id"] == "substitute")["eligible_for_recommendation"]
    assert result.buyer_action == "ask"
