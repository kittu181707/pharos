"""References in buyer specifications are not independently verified requirements."""

from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

RATING = "Transformer rated capacity: 2,500 kVA"
OFFER = "Manufacturer: Example Equipment\nModel: EX-2500\nRated capacity: 2,500 kVA"


def _check(spec, supplier=OFFER):
    fields = [
        DocumentInput(role="spec", name="buyer.txt", text=spec),
        DocumentInput(role="alternate", name="offer.txt", text=supplier),
    ]
    return core.check_submittal(CaseInput(documents=fields), Store(":memory:"))


def _rating(requirements):
    return next(row for row in requirements if row.field == "rated_kva")


@pytest.mark.parametrize(("clause", "expected"), [
    ("in accordance with IEC 60076-1:2011", "IEC 60076-1 (printed edition year 2011)"),
    ("per IEEE Std. C57.12.00-2021", "IEEE C57.12.00 (printed edition year 2021)"),
    ("tested to NFPA 70 (2023 edition)", "NFPA 70 (printed edition year 2023)"),
    ("tested to NFPA 70, 2023 edition", "NFPA 70 (printed edition year 2023)"),
    ("per ISO 19011", "ISO 19011 (edition not identified"),
    ("as shown on drawing E-421 Rev. B", "Drawing E-421 (printed Rev. B)"),
    ("as shown on drawing sheet M602, issue C2", "Drawing M602 (printed issue C2)"),
    ("as specified in specification section 26 12 00, revision C", "Specification section 26 12 00 (printed revision C)"),
    ("as shown on project drawings", "drawings (document identifier not specified)"),
])
def test_a_bare_matching_value_cannot_prove_the_referenced_condition(clause, expected):
    spec = f"{RATING}, {clause}."
    result = _check(spec)
    item = _rating(result.requirements)
    assert item.verdict == "needs_review" and item.confidence == 0
    assert item.requirement == item.submittal_value == 2500
    assert expected in item.basis and expected in item.notes[-1]
    evidence, = item.requirement_evidence
    assert evidence.verified and evidence.page == 1 and evidence.quote == spec
    assert result.counts["complies"] == 0


def test_nonmodal_reference_is_accounted_for_and_keeps_period_abbreviation():
    obligation = "Impedance: per IEEE Std. C57.12.00-2021"
    result = _check(f"{RATING}\n{obligation}")
    item, = [entry for entry in result.requirements if entry.field.startswith("unassessed:")]
    assert item.verdict == "needs_review" and "2021" in item.basis
    assert item.requirement is None and item.submittal_value is None
    evidence, = item.requirement_evidence
    assert evidence.quote == obligation and evidence.verified
    assert _rating(result.requirements).verdict == "complies"


def test_standalone_governing_drawing_is_explicitly_unevaluated():
    obligation = "Governing drawing: E-421 Rev. B"
    result = _check(f"{RATING}\n{obligation}")
    item, = [entry for entry in result.requirements if entry.field.startswith("unassessed:")]
    assert item.verdict == "needs_review" and "E-421 (printed Rev. B)" in item.basis
    assert item.requirement_evidence[0].quote == obligation


def test_informational_and_supplier_only_references_are_not_buyer_obligations():
    spec = RATING + "\nSee drawing E-421, Rev. B, for illustration only.\nHistorical notes: IEC 60076-1:2011."
    result = _check(spec, OFFER + " per IEC 60076-1:2011")
    assert _rating(result.requirements).verdict == "complies"
    assert not any(entry.field.startswith("unassessed:") for entry in result.requirements)


def test_matching_self_claim_and_apparent_shortfall_still_leave_edition_review():
    spec = RATING + ", complies with IEC 60076-1:2011"
    supplier = OFFER.replace("2,500 kVA", "1,500 kVA") + " per IEC 60076-1:2011"
    item = _rating(_check(spec, supplier).requirements)
    assert item.verdict == "needs_review"
    assert item.requirement == 2500 and item.submittal_value == 1500
    assert "No referenced contents" in item.notes[-1]


def test_blank_supplier_value_keeps_its_missing_status_with_review_note():
    spec = RATING + " per IEC 60076-1:2011"
    item = _rating(_check(spec, "Manufacturer: Example Equipment\nModel: EX-2500\nWarranty: 5 years").requirements)
    assert item.verdict == "missing" and item.submittal_value is None
    assert item.searched["readable_pages"] == [1]
    assert "2011" in item.notes[-1]


def test_alternative_declines_support_for_an_unverified_edition():
    buyer = DocumentInput(role="spec", name="spec.txt", text=RATING + " per IEC 60076-1:2011")
    library = DocumentInput(role="library", name="catalog.csv", text="model,rated_kva\nEX-2500,2500\n")
    result = core.find_alternatives(CaseInput(documents=[buyer, library]), Store(":memory:"))
    candidate, = result.candidates
    assert result.none_supported and candidate.verdict == "needs_confirmation"
    assert _rating(candidate.requirements).verdict == "needs_review"


def test_recovery_holds_substitute_and_carries_the_edition_in_followup():
    package = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff"
    spec = Path(package, "spec.txt").read_text(encoding="utf-8").replace("2,500 kVA", "2,500 kVA per IEC 60076-1:2011")
    docs = [DocumentInput(role="spec", name="buyer.txt", text=spec)] + [
        DocumentInput(role=role, path=str(package / f"{role}.{extension}"))
        for role, extension in [("alternate", "txt"), ("original", "txt"), ("logistics", "txt"), ("schedule", "json")]
    ]
    result = core.decide_and_ask(CaseInput(recovery_target_weeks=2, documents=docs), Store(":memory:"))
    assert _rating(result.requirement_checks).verdict == "needs_review"
    assert not next(option for option in result.options if option["id"] == "substitute")["eligible_for_recommendation"]
    assert result.buyer_action == "ask" and "2011" in result.next_call["why"]
