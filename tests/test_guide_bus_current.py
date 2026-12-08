"""Unissued guide bus ratings cannot borrow the control-bus current."""

import hashlib
import json
from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
FILE = "ufgs-26-11-13.00-20.pdf"


def _decision(spec, supplier="Manufacturer: Example Switchgear\nModel: SYN-SG1\nMain bus rating: 100 A"):
    submittal = DocumentInput(role="alternate", name="switchgear.txt", text=supplier)
    return core.check_submittal(CaseInput(equipment_type="switchgear", documents=[spec, submittal]), Store(":memory:"))


def _row(result):
    return next(item for item in result.requirements if item.field == "main_bus_a")


def test_pinned_guide_does_not_borrow_dc_control_bus_current():
    path = ROOT / ".cache" / "public_docs" / FILE
    if not path.is_file():
        pytest.skip(f"manifest-pinned {FILE} not available")
    manifest = json.loads((ROOT / "data/public_docs_manifest.json").read_text())
    source = next(entry for entry in manifest if entry["file"] == FILE)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"]
    row = _row(_decision(DocumentInput(role="spec", path=str(path))))
    assert row.verdict == "needs_review" and row.requirement is None
    page_evidence = [item for item in row.requirement_evidence if item.page == 24]
    assert len(page_evidence) == 2
    assert page_evidence[0].quote.endswith("Bus bars")
    assert page_evidence[1].quote.startswith("must be rated [_____] amperes")
    assert all(item.verified and item.sha256 == source["sha256"] for item in page_evidence)


@pytest.mark.parametrize("lines", [
    "Phase bus must be rated [_____] amperes.\nDC bus rating: 100 A",
    "Main bus bars:\nmust be rated [_____] amperes.\nBus must be rated 100 amperes at 125 Vdc.",
])
def test_explicit_and_wrapped_blanks_hold(lines):
    text = "Equipment requirements and documented project criteria\n" + lines
    row = _row(_decision(DocumentInput(role="spec", name="guide.txt", text=text)))
    assert row.verdict == "needs_review" and row.requirement is None
    assert all(item.verified for item in row.requirement_evidence)


def test_a_dc_supplier_rating_does_not_satisfy_issued_main_bus():
    text = "Equipment requirements and documented project criteria\nMain bus rating: 100 A"
    spec = DocumentInput(role="spec", name="issued.txt", text=text)
    good = _row(_decision(spec))
    assert good.verdict == "complies"
    row = _row(_decision(spec, "Manufacturer: Example Switchgear\nModel: SYN-SG1\nDC control bus rating: 100 A"))
    assert row.verdict != "complies" and row.submittal_value is None


def test_control_bus_blank_does_not_hold_unrelated_issued_main_bus():
    text = ("Equipment requirements and documented project criteria\nMain bus rating: 100 A\n"
            "DC bus bars:\nmust be rated [_____] amperes.")
    assert _row(_decision(DocumentInput(role="spec", name="issued.txt", text=text))).verdict == "complies"


@pytest.mark.parametrize("separator", [
    "\fIndependent chapter and separate equipment requirements\n",
    "\n*************\nNOTE: These editing notes are not an issued project requirement.\n*************\n",
])
def test_wrapped_blank_does_not_join_unrelated_page_or_across_note(separator):
    text = ("Equipment requirements and documented project criteria\nMain bus rating: 100 A\n"
            "Phase bus bars" + separator + "must be rated [_____] amperes on the equipment schedule.")
    assert _row(_decision(DocumentInput(role="spec", name="issued.txt", text=text))).verdict == "complies"
