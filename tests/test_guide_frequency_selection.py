"""Unfilled project frequency does not borrow 60 Hz from auxiliary equipment."""

import hashlib
import json
from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
FILE = "ufgs-26-13-13.pdf"


def _row(spec, offer=60):
    supplier = DocumentInput(
        role="alternate", name="submittal.txt",
        text=f"Manufacturer: Example Switchgear\nModel: SG-1\nFrequency: {offer} Hz",
    )
    result = core.check_submittal(
        CaseInput(equipment_type="switchgear", documents=[spec, supplier]), Store(":memory:"),
    )
    return next(item for item in result.requirements if item.field == "frequency_hz")


def _text(*lines, offer=60):
    return _row(DocumentInput(
        role="spec", name="project.txt",
        text="Switchgear electrical specifications\n" + "\n".join(lines),
    ), offer)


def test_pinned_switchgear_guide_requires_issued_frequency():
    path = ROOT / ".cache" / "public_docs" / FILE
    if not path.is_file():
        pytest.skip(f"manifest-pinned {FILE} not available")
    manifest = json.loads((ROOT / "data/public_docs_manifest.json").read_text())
    source = next(entry for entry in manifest if entry["file"] == FILE)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"]
    row = _row(DocumentInput(role="spec", path=str(path)))
    assert row.verdict == "needs_review" and row.requirement is None
    evidence = [(item.page, item.quote) for item in row.requirement_evidence]
    assert (8, "d. Frequency [_____]") in evidence
    assert (14, "g. System voltage: [_____] KV nominal, three-phase [grounded]") in evidence
    assert (14, "[ungrounded], [60 hertz][50 hertz].") in evidence
    assert all(item.verified and item.sha256 == source["sha256"] for item in row.requirement_evidence)


@pytest.mark.parametrize("frequency", [
    "d. Frequency: [_____] Hz.",
    "Rated frequency: [50 Hz] [60 Hz]",
    "System voltage: 15 kV, three-phase, [50 hertz][60 hertz].",
    "System voltage: 15 kV, three-phase [grounded]\n[ungrounded], [50 hertz][60 hertz].",
])
def test_unfilled_or_unselected_main_frequency_needs_review(frequency):
    row = _text(frequency, "AC power supply: 120 V, 60 Hz.")
    assert row.verdict == "needs_review" and row.requirement is None
    assert all(item.verified for item in row.requirement_evidence)
    assert all("AC power supply" not in item.quote for item in row.requirement_evidence)


@pytest.mark.parametrize("offer,verdict", [(50, "deviates"), (60, "complies")])
def test_issued_frequency_is_compared(offer, verdict):
    row = _text("System frequency: 60 Hz.", "Frequency meter scale range: [_____] to [_____] Hz.",
                "Instrument operating frequency: [50 hertz][60 hertz].", offer=offer)
    assert row.verdict == verdict


@pytest.mark.parametrize("separator", [
    "\fSeparate chapter\n",
    "\n****************\nNOTE: Editorial material.\n****************\n",
])
def test_wrap_does_not_join_independent_lines_across_boundary(separator):
    # Spelled-out hertz in the unrelated section is not treated as a system frequency.
    row = _text("System frequency: 60 Hz.",
                "System voltage: 15 kV, three-phase [grounded]" + separator + "[ungrounded], [50 hertz][60 hertz].")
    assert row.verdict == "complies"
