"""Unissued guide alternatives do not create an executable buyer voltage."""

import hashlib
import json
from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = json.loads((ROOT / "data/public_docs_manifest.json").read_text(encoding="utf-8"))
NATURAL_CASES = [
    (
        "ufgs-26-13-00.pdf", 9, 15.5,
        "The voltage rating of the switchgear must be [15.5 kV][27 kV][38 kV][as",
    ),
    (
        "ufgs-26-11-13.00-20.pdf", 51, 4.16,
        "a. System Voltage: [4,160V] [12,470V] [13,200V] [13,800V] [_____].",
    ),
]


def _candidate(kv):
    return DocumentInput(role="alternate", name="switchgear.txt",
                         text=f"Manufacturer: Example Switchgear\nModel: SYN-SG1\nRated maximum voltage: {kv} kV")


def _check(buyer, kv=15.5):
    result = core.check_submittal(
        CaseInput(equipment_type="switchgear", documents=[buyer, _candidate(kv)]), Store(":memory:"),
    )
    return next(item for item in result.requirements if item.field == "rated_voltage_kv")


@pytest.mark.parametrize(("filename", "page", "kv", "quote"), NATURAL_CASES, ids=[c[0] for c in NATURAL_CASES])
def test_pinned_natural_guide_voltages_are_never_first_option_approvals(filename, page, kv, quote):
    path = ROOT / ".cache" / "public_docs" / filename
    if not path.is_file():
        pytest.skip(f"exact manifest-pinned {filename} not available in the public document cache")
    source = next(entry for entry in MANIFEST if entry["file"] == filename)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"], f"publisher bytes changed for {filename}"
    item = _check(DocumentInput(role="spec", path=str(path)), kv)
    assert item.verdict == "needs_review" and item.requirement is None
    assert "unfilled" in item.basis and any("unselected voltage options" in note for note in item.notes)
    ev, = item.requirement_evidence
    assert ev.quote == quote and ev.page == page and ev.verified and ev.sha256 == source["sha256"]


@pytest.mark.parametrize("buyer", [
    "Rated maximum voltage: [15.5 kV][27 kV]",
    "System Voltage: [15.5] [27] kV",
    "The voltage rating of the switchgear must be [15.5 kV] [as indicated on the project drawing].",
    "Rated maximum voltage: [15.5 kV][_____]",
])
def test_adjacent_numeric_and_fallback_options_are_unfilled_not_fuzzy_matches(buyer):
    item = _check(DocumentInput(role="spec", name="guide.txt", text="Equipment requirements\n" + buyer))
    assert item.verdict == "needs_review" and item.requirement is None
    assert item.requirement_evidence[0].quote == buyer and item.requirement_evidence[0].verified


@pytest.mark.parametrize("buyer", [
    "Rated maximum voltage: 15.5 kV.",
    "Rated maximum voltage: 15.5 kV; optional control circuits [120 V][240 V].",
    "Rated maximum voltage: 15.5 kV [60 Hz] [NEMA 3R].",
    "Rated maximum voltage: 15.5 kV.\n*************\nNOTE: System voltage: [15.5 kV][27 kV].\n*************",
])
def test_issued_value_and_unrelated_or_editorial_brackets_are_not_held(buyer):
    item = _check(DocumentInput(role="spec", name="issued.txt", text=buyer))
    assert item.verdict == "complies" and item.requirement == item.submittal_value == 15.5


def test_matching_library_entry_does_not_select_an_unissued_guide_option():
    buyer = DocumentInput(role="spec", name="guide.txt", text="Rated maximum voltage: [15.5 kV][27 kV]")
    supplier = _candidate(15.5)
    supplier.role = "library"
    result = core.find_alternatives(CaseInput(equipment_type="switchgear", documents=[buyer, supplier]), Store(":memory:"))
    candidate, = result.candidates
    item = next(row for row in candidate.requirements if row.field == "rated_voltage_kv")
    assert result.none_supported and candidate.verdict == "needs_confirmation" and item.verdict == "needs_review"
