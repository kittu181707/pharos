import pytest
from pydantic import ValidationError

from pharos.telemetry import ReviewedOutput, ToolOutput


def test_tool_evidence_score_never_implies_calibrated_decision_probability():
    output = ReviewedOutput(confidence=1.0, confidence_basis="Supplied fixtures are complete.")
    assert output.model_dump()["confidence_semantics"] == "evidence_heuristic"
    assert output.model_dump()["decision_confidence"] is None
    with pytest.raises(ValidationError):
        ToolOutput(decision_confidence=0.99)
