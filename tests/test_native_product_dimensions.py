"""Natural aligned-product layout plus precise geometric abstention controls."""

import base64
import hashlib
from io import BytesIO
import json
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
SUPPLIER_FILE = "eaton-v48m28t75nv.pdf"
NATIVE_MODEL = "V48M28T75NV"
EXPECTED_MM = {"length": 594.868, "width": 716.788, "height": 1183.132}


@pytest.fixture
def pinned_supplier_pdf():
    manifest = json.loads((ROOT / "data/public_docs_manifest.json").read_text(encoding="utf-8"))
    source = next(item for item in manifest if item["file"] == SUPPLIER_FILE)
    pdf = ROOT / ".cache/public_docs" / SUPPLIER_FILE
    if not pdf.is_file():
        pytest.skip("exact manifest-pinned Eaton V48M28T75NV PDF not available in the public document cache")
    data = pdf.read_bytes()
    assert hashlib.sha256(data).hexdigest() == source["sha256"], "manufacturer PDF does not match pinned manifest checksum"
    return pdf, source


def _cap(height=1180):
    return DocumentInput(role="spec", name="envelope.txt",
                         text=f"Maximum overall dimensions (L x W x H): 600 x 720 x {height} mm")


def _dimension(requirements):
    return next(row for row in requirements if row.field == "dimensions_mm")


def test_native_manufacturer_alignment_produces_exact_page_evidence_and_height_deviation(pinned_supplier_pdf):
    pdf, source = pinned_supplier_pdf
    st = Store(":memory:")
    case = CaseInput(case_id="natural-aligned", offered_model=NATIVE_MODEL.lower(),
                     documents=[_cap(), DocumentInput(role="alternate", path=str(pdf))])
    row = _dimension(core.check_submittal(case, st).requirements)
    assert row.verdict == "deviates" and row.submittal_value == pytest.approx(EXPECTED_MM)
    assert {ev.quote for ev in row.submittal_evidence} == {
        "Catalog Number: V48M28T75NV",
        "Product Length/Depth | 23.42 in",
        "Product Width | 28.22 in",
        "Product Height | 46.58 in",
    }
    assert all(ev.verified and ev.page == 1 and ev.sha256 == source["sha256"] for ev in row.submittal_evidence)
    assert _dimension(core.check_submittal(CaseInput(case_id="natural-aligned"), st).requirements) == row


def test_native_manufacturer_dimensions_bind_to_the_library_model(pinned_supplier_pdf):
    pdf, _ = pinned_supplier_pdf
    result = core.find_alternatives(CaseInput(
        documents=[_cap(height=1200), DocumentInput(role="library", path=str(pdf))],
    ), Store(":memory:"))
    candidate, = result.candidates
    assert candidate.model == NATIVE_MODEL and candidate.verdict == "supported"
    assert _dimension(candidate.requirements).submittal_value == pytest.approx(EXPECTED_MM)


def test_requested_other_model_does_not_receive_the_natural_product_dimensions(pinned_supplier_pdf):
    pdf, _ = pinned_supplier_pdf
    result = core.check_submittal(CaseInput(
        offered_model="DIFFERENT-75", documents=[_cap(), DocumentInput(role="alternate", path=str(pdf))],
    ), Store(":memory:"))
    row = _dimension(result.requirements)
    assert row.verdict in {"missing", "unreadable"} and row.submittal_value is None


def _geometric_pdf(case):
    out = BytesIO()
    pdf = Canvas(out, invariant=True)

    def model(name="SYN-750"):
        pdf.drawString(55, 730, "Transformer catalogue drawing review fixture")
        pdf.drawString(55, 711, f"Catalog Number: {name}")

    def lane(x, y, label, value, offset=0):
        pdf.drawString(x, y, label)
        pdf.drawString(x + offset, y - 16, value)

    model()
    lane(55, 674, "Product Length/Depth", "500 mm")
    lane(340, 674, "Product Height", "700 mm", offset=35 if case == "misaligned" else 0)
    if case == "split_axes":
        pdf.showPage()
        model()
    lane(55, 500 if case == "far_apart" else 635, "Package Width" if case == "packaging" else "Product Width", "600 mm")
    if case == "parallel_model":
        pdf.showPage()
        model("SYN-900")
    elif case == "duplicate_dimension":
        lane(340, 635, "Product Height", "900 mm")
    elif case == "plain_conflict":
        pdf.drawString(55, 589, "Overall dimensions (L x W x H): 500 x 600 x 900 mm")
    pdf.save()
    return DocumentInput(role="alternate", name="synthetic.pdf", content_base64=base64.b64encode(out.getvalue()).decode())


@pytest.mark.parametrize("case", ["misaligned", "split_axes", "far_apart", "packaging", "duplicate_dimension", "parallel_model"])
def test_partial_distant_ambiguous_and_wrong_scope_stacks_are_not_combined(case):
    result = core.check_submittal(CaseInput(documents=[_cap(), _geometric_pdf(case)]), Store(":memory:"))
    row = _dimension(result.requirements)
    assert row.verdict in {"missing", "unreadable"} and row.submittal_value is None


def test_synthetic_stack_and_disagreeing_plain_dimensions_do_not_silently_choose_one():
    row = _dimension(core.check_submittal(CaseInput(
        documents=[_cap(), _geometric_pdf("plain_conflict")],
    ), Store(":memory:")).requirements)
    assert row.verdict == "conflicting" and row.submittal_value is None
    quotes = {ev.quote for ev in row.submittal_evidence if ev.verified}
    assert "Overall dimensions (L x W x H): 500 x 600 x 900 mm" in quotes
    assert "Product Height | 700 mm" in quotes
