"""Unseen discovery controls: no favourable value gets picked from a conflicted identity."""

from contextlib import closing

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def _discover(*sheets, max_candidates=10):
    documents = [
        DocumentInput(role="spec", text="Transformer\nMinimum rated power: 1800 kVA", name="rfq.txt"),
        *(DocumentInput(role="library", text=text, name=name) for name, text in sheets),
    ]
    with closing(Store(":memory:")) as store:
        return core.find_alternatives(CaseInput(documents=documents), store, max_candidates=max_candidates)


def test_opposing_rows_hold_as_one_identity_before_shortlist_cutoff():
    result = _discover((
        "offers.csv",
        "manufacturer,model,rated_kva\nAster-Well Electric,AW-29C,2000\naster well electric,aw29c,1500\n",
    ), max_candidates=1)
    candidate, = result.candidates
    assert result.none_supported and result.confidence == 0
    assert candidate.verdict == "needs_confirmation" and candidate.matched == 0 and candidate.confidence == 0
    check, = candidate.requirements
    assert check.verdict == "conflicting" and check.submittal_value is None
    assert {(ev.document, ev.page, ev.quote, ev.verified) for ev in check.submittal_evidence} == {
        ("offers.csv", 1, "Aster-Well Electric,AW-29C,2000", True),
        ("offers.csv", 2, "aster well electric,aw29c,1500", True),
    }
    assert "exact order code" in result.needs_human[0]


def test_conflict_in_a_nonrequired_ratings_field_also_holds():
    result = _discover((
        "offers.csv",
        "manufacturer,model,rated_kva,primary_voltage_v\nAurora Works,AX-210,2000,4160\nAurora Works,AX-210,2000,12470\n",
    ))
    candidate, = result.candidates
    assert candidate.verdict == "needs_confirmation" and result.none_supported
    note = next(point for point in candidate.open_points if "primary_voltage_v" in point)
    assert "4160" in note and "12470" in note


def test_same_model_code_from_distinct_makers_is_not_a_collision():
    result = _discover((
        "offers.csv",
        "manufacturer,model,rated_kva\nAster Power,AX-22,1900\nBramble Works,AX-22,1600\n",
    ))
    assert {c.manufacturer: c.verdict for c in result.candidates} == {
        "Aster Power": "supported", "Bramble Works": "falls_short",
    }


def test_explicit_order_codes_and_product_revisions_distinguish_variants():
    result = _discover((
        "offers.csv",
        "manufacturer,model,ordering_code,model_revision,rated_kva\n"
        "Cinder Grid,CD-47,CD470A,R1,1750\n"
        "Cinder Grid,CD-47,CD470A,R2,2000\n"
        "Cinder Grid,CD-47,CD470B,R2,2250\n",
    ))
    assert sorted(c.verdict for c in result.candidates) == ["falls_short", "supported", "supported"]
    assert any("order code: CD470B" in note for c in result.candidates for note in c.notes)


def test_unlabelled_record_cannot_be_assigned_to_explicit_configuration():
    result = _discover((
        "offers.csv",
        "manufacturer,model,configuration_code,rated_kva\nCinder Grid,CD-47,CK-4B,2100\nCinder Grid,CD-47,,1550\n",
    ))
    candidate, = result.candidates
    assert candidate.verdict == "needs_confirmation"


def test_aliases_with_agreeing_claims_deduplicate_by_exact_order_identity():
    result = _discover((
        "offers.csv",
        "manufacturer,model,part_number,rated_kva\nPine Current,PX47B,PN-041,2025\n"
        "Pine Current,Family PX,PN-041,2025\n",
    ))
    candidate, = result.candidates
    assert candidate.verdict == "supported" and not result.none_supported


def test_text_catalogues_hold_conflicting_unversioned_datasheets():
    result = _discover(
        ("maker.pdf.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 2100 kVA"),
        ("vendor.pdf.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 1450 kVA"),
    )
    candidate, = result.candidates
    assert candidate.verdict == "needs_confirmation"
    check, = candidate.requirements
    assert {(ev.document, ev.quote) for ev in check.submittal_evidence} == {
        ("maker.pdf.txt", "Rated power: 2100 kVA"), ("vendor.pdf.txt", "Rated power: 1450 kVA"),
    }


def test_text_catalogues_distinguish_sourced_configuration_codes():
    result = _discover(
        ("maker.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nConfiguration code: FIR-7\nRated power: 2100 kVA"),
        ("vendor.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nConfiguration code: ASH-9\nRated power: 1450 kVA"),
    )
    assert {c.verdict for c in result.candidates} == {"falls_short", "supported"}
    assert any("Configuration code: FIR-7" in note for c in result.candidates for note in c.notes)


def test_equal_voltage_numbers_on_incompatible_stated_bases_hold():
    candidate, = _discover(
        ("line.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 2100 kVA"
                     "\nPrimary system voltage: 13.2 kV line-to-line"),
        ("neutral.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 2100 kVA"
                        "\nPrimary system voltage: 13.2 kV line-to-neutral on a wye system"),
    ).candidates
    assert candidate.verdict == "needs_confirmation"
    note = next(point for point in candidate.open_points if "primary_voltage_v" in point)
    assert "line-to-line" in note and "line-to-neutral" in note


def test_equivalent_balanced_wye_voltage_bases_are_not_a_conflict():
    candidate, = _discover(
        ("line.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 2100 kVA"
                     "\nPrimary system voltage: 13.2 kV line-to-line"),
        ("neutral.txt", "Manufacturer: Ember Circuitry\nModel: ECR-72\nRated power: 2100 kVA"
                        "\nPrimary system voltage: 7.62 kV line-to-neutral on a wye system"),
    ).candidates
    assert candidate.verdict == "supported"
