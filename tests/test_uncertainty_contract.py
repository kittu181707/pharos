import pytest
from pydantic import ValidationError

from pharos.telemetry import ReviewedOutput, ToolOutput


def test_tool_evidence_score_never_implies_calibrated_decision_probability():
    output = ReviewedOutput(confidence=1.0, confidence_basis="Supplied fixtures are complete.")
    assert output.model_dump()["confidence_semantics"] == "evidence_heuristic"
    assert output.model_dump()["decision_confidence"] is None
    with pytest.raises(ValidationError):
        ToolOutput(decision_confidence=0.99)


def test_hashed_caller_assertion_cannot_self_label_as_verified_document_quote():
    from pharos.schemas import Evidence

    row = Evidence(document="project_facts", role="facts", sha256="a" * 64, page=0,
                   quote="Supplied buyer statement", verified=True, provenance_kind="local_document_quote")
    assert row.provenance_kind == "caller_assertion"
    assert not row.verified
    doc = Evidence(document="submittal.pdf", role="alternate", sha256="b" * 64,
                   page=1, quote="Synthetic datum", verified=True, provenance_kind="caller_assertion")
    assert doc.provenance_kind == "local_document_quote"
    assert doc.verified
