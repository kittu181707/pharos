"""Mixed-unit geometry cannot clear a smaller envelope on a unit guessing error."""

import base64
import hashlib
from io import BytesIO
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

BUYER = "Maximum overall dimensions (L x W x H): 2100 x 1500 x 2200 mm"
MIXED = "Overall dimensions (L x W x H): 2100 mm x 60 in x 2200 mm"


def _check(offer: str | DocumentInput, buyer=BUYER):
    docs = [
        DocumentInput(role="spec", name="buyer.txt", text=buyer),
        DocumentInput(role="alternate", name="offer.txt", text=offer) if isinstance(offer, str) else offer,
    ]
    result = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
    return next(row for row in result.requirements if row.field == "dimensions_mm")


def test_native_pdf_mixed_units_no_longer_false_clear_width():
    out = BytesIO()
    pdf = Canvas(out)
    pdf.drawString(42, 743, MIXED)
    pdf.save()
    data = out.getvalue()
    alt = DocumentInput(role="alternate", name="offered.pdf", content_base64=base64.b64encode(data).decode())
    result = _check(alt)
    assert result.verdict == "deviates" and result.requirement["width"] == 1500
    assert result.submittal_value == {"length": 2100, "width": 1524, "height": 2200}
    ev, = result.submittal_evidence
    assert ev.verified and ev.page == 1 and ev.sha256 == hashlib.sha256(data).hexdigest() and ev.quote == MIXED


@pytest.mark.parametrize("offer", [
    "Overall dimensions: L 2100 mm W 60 in H 2200 mm",
    "Overall dimensions (mm): L 2100 x W 60 in x H 2200",
    "Overall dimensions (L x W x H): 2100 x 60 in x 2200 (mm)",
    "Overall dimensions (L x W x H): 2.1 m x 60 IN x 220 CM",
    "Overall dimensions (L x W x H): 2,1 m x 60 in x 2,2 m",
])
def test_per_axis_units_override_a_clear_default_or_decimal_notation(offer):
    item = _check(offer)
    assert item.verdict == "deviates"
    assert item.submittal_value == pytest.approx({"length": 2100, "width": 1524, "height": 2200})
    assert item.submittal_evidence[0].quote == offer
    assert item.submittal_evidence[0].verified


@pytest.mark.parametrize("offer", [
    "Overall dimensions (L x W x H): 2100 mm x 60 x 220 cm",
    "Overall dimensions (L x W x H): 2100 x 60 in x 2200 mm",
    "Overall dimensions (L x W x H): 2 100 mm x 60 in x 2200 mm",
    'Overall dimensions (L x W x H): 2\u202f100.5" x 60 in x 2200 mm',
    "Overall dimensions (L x W x H): 2100 mm x 60 in x 2’200 mm",
    'Overall dimensions (L x W x H): 6\' 10" x 60 in x 2200 mm',
    "Overall dimensions (L x W x H): 0 mm x 60 in x 2200 mm",
])
def test_incomplete_mixed_grouping_or_compound_axes_are_held_with_exact_citation(offer):
    item = _check(offer)
    assert item.verdict == "conflicting" and item.submittal_value is None
    assert any(word in item.notes[0].lower() for word in ("ambiguous", "confirmation"))
    assert item.submittal_evidence[0].quote == offer and item.submittal_evidence[0].verified


def test_ambiguous_buyer_dimensions_are_not_omitted_from_the_requirement_list():
    buyer = "Overall dimensions (L x W x H): 2100 x 60 in x 2200 mm"
    item = _check(MIXED, buyer)
    assert item.verdict == "conflicting" and item.requirement is None
    ev, = item.requirement_evidence
    assert ev.quote == buyer and ev.verified
    assert "require review" in item.basis and "ambiguous" in item.notes[0]


@pytest.mark.parametrize("sign", ["-", "−"])
def test_signed_negative_axis_is_not_reinterpreted_as_positive(sign):
    offer = f"Overall dimensions (L x W x H): {sign}2100 mm x 60 in x 2200 mm"
    item = _check(offer)
    assert item.verdict == "conflicting" and item.submittal_value is None
    assert "negative" in item.notes[0] and item.submittal_evidence[0].quote == offer


@pytest.mark.parametrize("width", ["Width: -60 in", "Width: − 60 in", "Width: 1 200 mm", "Width: 6 ft 10 in", "Width: 6 ft 1 inch"])
def test_unsafe_standalone_axis_cannot_be_merged_into_a_numeric_group(width):
    offer = f"Length: 2100 mm\n{width}\nHeight: 2200 mm"
    item = _check(offer)
    assert item.verdict == "conflicting" and item.submittal_value is None
    evidence, = item.submittal_evidence
    assert evidence.verified and evidence.quote == width


def test_standalone_positive_axes_keep_their_own_units():
    offer = "Length: 2100 mm\nWidth: 60 in\nHeight: 2200 mm"
    item = _check(offer)
    assert item.verdict == "deviates" and item.submittal_value["width"] == 1524


def test_library_does_not_bypass_a_buyer_unit_hold():
    buyer = "Rated capacity: 2500 kVA\nOverall dimensions (L x W x H): 2100 x 60 in x 2200 mm"
    library = ("Manufacturer: Example Equipment\nModel: T2500\nRated capacity: 2500 kVA\n" + MIXED)
    docs = [
        DocumentInput(role="spec", name="buyer.txt", text=buyer),
        DocumentInput(role="library", name="vendor.txt", text=library),
    ]
    result = core.find_alternatives(CaseInput(documents=docs), Store(":memory:"))
    candidate, = result.candidates
    assert result.none_supported and candidate.verdict == "needs_confirmation"
    item = next(row for row in candidate.requirements if row.field == "dimensions_mm")
    assert item.verdict == "conflicting" and item.requirement_evidence[0].verified


def test_second_clean_line_does_not_erase_the_unresolved_dimension_statement():
    offer = "Overall dimensions (L x W x H): 2100 mm x 60 x 220 cm\n" + MIXED
    item = _check(offer)
    assert item.verdict == "conflicting" and item.submittal_value is None
    assert len(item.submittal_evidence) == 2 and all(ev.verified for ev in item.submittal_evidence)


def test_homogeneous_trailing_unit_still_converts_shared_dimensions():
    offer = "Overall dimensions (L x W x H): 210 x 150 x 220 cm"
    item = _check(offer)
    assert item.verdict == "complies"
    assert item.requirement == item.submittal_value == {"length": 2100, "width": 1500, "height": 2200}


def test_bad_dimensions_block_recovery_and_the_door_clearance():
    pkg = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff"
    spec = (pkg / "spec.txt").read_text() + "\n" + BUYER + "\n"
    alt = (pkg / "alternate.txt").read_text().replace("Overall dimensions (L x W x H): 2,100 x 1,500 x 2,200 mm", MIXED)
    docs = [
        DocumentInput(role="spec", name="spec.txt", text=spec),
        DocumentInput(role="alternate", name="offer.txt", text=alt),
        *[
            DocumentInput(role=role, path=str(pkg / f"{role}.{extension}"))
            for role, extension in [("original", "txt"), ("logistics", "txt"), ("schedule", "json")]
        ],
    ]
    result = core.decide_and_ask(CaseInput(
        recovery_target_weeks=2, documents=docs, project_facts={"door_width_mm": 1500, "door_height_mm": 2300},
    ), Store(":memory:"))
    assert next(row for row in result.requirement_checks if row.field == "dimensions_mm").verdict == "deviates"
    assert next(f for f in result.findings if f.key == "dims:door").label == "conclusive"
    assert not next(option for option in result.options if option["id"] == "substitute")["eligible_for_recommendation"]
