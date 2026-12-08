import json

import pytest

from eval.issue_taxonomy import audit, classify


def test_taxonomy_preserves_highest_impact_observed_symptoms():
    assert classify("check_submittal", "rating", "deviates", "complies") == "unexpected_compliance"
    assert classify("decide", "answer", "only_if", "yes") == "unexpected_unconditional_recovery"
    assert classify("find_alternatives", "supported", ["A"], ["A", "B"]) == "unexpected_supported_candidate"
    assert classify("find_alternatives", "supported", ["A"], []) == "missed_supported_candidate"
    assert classify("level_bids", "normalized", 5, 6) == "numeric_mismatch"


def test_taxonomy_refuses_malformed_checks_without_inventing_a_score():
    data = {"scenarios": [{"id": "fixture", "kind": "decide", "checks": {
        "answer": {"ok": False, "expected": "only_if", "got": "yes"},
        "count": {"ok": True, "expected": 2, "got": 2},
    }}]}
    result = audit(json.dumps(data).encode())
    assert result["by_tool"]["decide"] == {"checks": 2, "unexpected_unconditional_recovery": 1, "correct": 1}
    data["scenarios"][0]["checks"]["answer"]["ok"] = "False"
    with pytest.raises(ValueError, match="Boolean"):
        audit(json.dumps(data).encode())
