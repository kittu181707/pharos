"""Active-file printed revisions must not silently lose to uploaded labels."""

import base64
import hashlib
from io import BytesIO
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

BUYER = "Transformer rated capacity: 2,500 kVA"
VENDOR = "Manufacturer: Example Equipment\nModel: EX-2500\nRated capacity: 2,500 kVA"


def _docs(spec=BUYER, supplier=VENDOR, spec_rev=None, supplier_rev=None):
    return [
        DocumentInput(role="spec", name="buyer.txt", text=spec, revision=spec_rev),
        DocumentInput(role="alternate", name="offer.txt", text=supplier, revision=supplier_rev),
    ]


def _rating(requirements):
    return next(row for row in requirements if row.field == "rated_kva")


def _conflicts(requirements):
    return [row for row in requirements if row.field.startswith("unassessed:revision:")]


@pytest.mark.parametrize("role", ["spec", "alternate"])
def test_uploaded_revision_label_cannot_override_a_verified_header_claim(role):
    docs = _docs("Revision: A\n" + BUYER, "Revision: A\n" + VENDOR)
    flagged = next(doc for doc in docs if doc.role == role)
    flagged.revision = "B"
    result = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
    issue, = _conflicts(result.requirements)
    item = _rating(result.requirements)
    assert item.verdict == "needs_review" and item.confidence == result.confidence == 0
    assert item.requirement == item.submittal_value == 2500
    assert issue.verdict == "needs_review" and issue.field == f"unassessed:revision:{role}"
    assert "prints revision A" in issue.basis and "upload metadata labels it B" in issue.basis
    evidence, = issue.requirement_evidence if role == "spec" else issue.submittal_evidence
    assert evidence.verified and evidence.page == 1 and evidence.quote == "Revision: A"
    assert evidence.revision is None and evidence.sha256 == hashlib.sha256(flagged.text.encode()).hexdigest()
    affected = item.requirement_evidence if role == "spec" else item.submittal_evidence
    unaffected = item.submittal_evidence if role == "spec" else item.requirement_evidence
    assert all(e.revision is None for e in affected)
    assert all(e.revision == "A" for e in unaffected)


def test_distinct_explicit_pdf_page_headers_are_cited_without_assigning_priority():
    out = BytesIO()
    pdf = Canvas(out)
    pdf.drawString(50, 748, "Document revision: P-01")
    pdf.drawString(50, 721, BUYER)
    pdf.showPage()
    pdf.drawString(50, 746, "Document revision: P-02")
    pdf.drawString(50, 722, "Transformer installation instructions for the mechanical and electrical contractor")
    pdf.save()
    binary = out.getvalue()
    docs = [
        DocumentInput(role="spec", name="buyer.pdf", content_base64=base64.b64encode(binary).decode()),
        _docs()[1],
    ]
    result = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
    issue, = _conflicts(result.requirements)
    assert issue.verdict == "needs_review" and "P-01, P-02" in issue.basis
    assert {(ev.page, ev.quote) for ev in issue.requirement_evidence} == {
        (1, "Document revision: P-01"), (2, "Document revision: P-02"),
    }
    assert all(ev.verified and ev.revision is None and ev.sha256 == hashlib.sha256(binary).hexdigest()
               for ev in issue.requirement_evidence)
    assert _rating(result.requirements).verdict == "needs_review"


def test_matching_labels_within_each_file_can_differ_between_buyer_and_supplier():
    spec = "Revision Log\nRev. a\n" + BUYER + "\fDocument revision: A\nMechanical contractor instructions"
    offer = "Revision: B\n" + VENDOR + "\nReference drawing revision: X"
    result = core.check_submittal(CaseInput(documents=_docs(spec, offer, "REV A", "b")), Store(":memory:"))
    assert _conflicts(result.requirements) == []
    assert _rating(result.requirements).verdict == "complies"


def test_explicit_upload_of_clean_revised_document_does_not_treat_history_as_a_conflict():
    store = Store(":memory:")
    before = CaseInput(case_id="procurement", documents=_docs(supplier="Revision: A\n" + VENDOR, supplier_rev="A"))
    assert _rating(core.check_submittal(before, store).requirements).verdict == "complies"
    updated = DocumentInput(role="alternate", name="offer-b.txt", text="Revision: B\n" + VENDOR, revision="B")
    result = core.check_submittal(CaseInput(case_id="procurement", revised_documents=[updated]), store)
    assert _rating(result.requirements).verdict == "complies"
    assert _conflicts(result.requirements) == []
    assert [doc["revision"] for doc in store.document_revisions("procurement") if doc["role"] == "alternate"] == ["A", "B"]


def test_text_catalogue_with_conflicting_revision_cannot_be_marked_supported():
    buyer = _docs()[0]
    candidate = DocumentInput(role="library", name="catalog.txt", text="Revision: A\n" + VENDOR, revision="B")
    result = core.find_alternatives(CaseInput(documents=[buyer, candidate]), Store(":memory:"))
    catalog, = result.candidates
    issue, = _conflicts(catalog.requirements)
    assert issue.field == "unassessed:revision:library" and issue.submittal_evidence[0].verified
    assert result.none_supported and catalog.verdict == "needs_confirmation"


def test_recovery_gates_substitute_until_offered_revision_is_resolved():
    package = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff"
    offer = (package / "alternate.txt").read_text(encoding="utf-8")
    # Explicit synthetic conflicting header, keeping the real fixture's otherwise
    # eligible numerical offer and schedule controls unchanged.
    offer = "Document revision: A\n" + offer
    docs = [DocumentInput(role="alternate", name="offer.txt", text=offer, revision="B")] + [
        DocumentInput(role=role, path=str(package / f"{role}.{extension}"))
        for role, extension in [("spec", "txt"), ("original", "txt"), ("logistics", "txt"), ("schedule", "json")]
    ]
    result = core.decide_and_ask(CaseInput(recovery_target_weeks=2, documents=docs), Store(":memory:"))
    assert _conflicts(result.requirement_checks)
    assert result.buyer_action == "ask"
    assert not next(option for option in result.options if option["id"] == "substitute")["eligible_for_recommendation"]
