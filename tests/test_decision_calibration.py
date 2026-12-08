import json

import pytest

from eval.decision_calibration import EVENT, evaluate


def inputs():
    p_meta = {"producer": "fixture generator", "probability_method": "hand-picked test values",
              "constraints": "Synthetic outcome semantics; not real procurement.", "artifact": "prob-fixture-v1"}
    y_meta = {"adjudicator": "same fixture generator", "label_method": "hand-picked unit test outcomes",
              "constraints": p_meta["constraints"], "artifact": "label-fixture-v1", "independence_declared": False}
    props = {"cohort_id": "toy", "cohort_kind": "synthetic_harness_validation", "event": EVENT}
    predictions = {**props, "provenance": p_meta, "approval_threshold": 0.6,
                   "constant_baseline": {"probability": 0.5, "origin": "toy coin-flip",
                                         "fixed_before_label_access": True},
                   "rows": [{"id": c, "probability": p} for c, p in
                            zip("abcdef", (0.9, 1.0, 0.2, 0.3, None, None), strict=True)]}
    labels = {**props, "provenance": y_meta,
              "rows": [{"id": c, "eligible": eligible, "critical_if_incorrectly_approved": critical}
                       for c, eligible, critical in (
                           ("f", True, False), ("e", False, True), ("c", False, True),
                           ("d", True, False), ("b", False, True), ("a", True, False),
                       )]}
    return predictions, labels


def _eval(p, y):
    return evaluate(json.dumps(p).encode(), json.dumps(y).encode())


def test_case_join_critical_false_approvals_and_explicit_abstentions():
    report = _eval(*inputs())
    selected = report["selective_decision"]
    assert selected["matched_cases"] == 6 and selected["scored_cases"] == 4
    assert selected["coverage"] == pytest.approx(4 / 6)
    assert selected["counts"] == {
        "true_positive": 1, "false_positive": 1, "true_negative": 1, "false_negative": 1,
        "abstained_eligible": 1, "abstained_ineligible": 1, "abstained_critical_negatives": 1,
        "critical_negatives_rejected": 1, "critical_false_approvals": 1,
    }
    assert selected["critical_false_approval_fraction_of_all_critical_negatives"] == pytest.approx(1 / 3)
    assert selected["critical_false_approval_fraction_of_scored_critical_negatives"] == 0.5
    metrics = report["probability_scores_on_nonabstentions"]
    assert metrics["brier"] == pytest.approx((0.01 + 1 + 0.04 + 0.49) / 4)
    assert metrics["log_loss"] is None and metrics["log_loss_infinite_certainty_errors"] == 1
    assert metrics["ece"] is None
    assert metrics["equal_width_bins"][-1]["upper_inclusive"] and metrics["equal_width_bins"][-1]["n"] == 2
    assert metrics["equal_width_bins"][-1]["mean_probability"] is None
    assert report["baseline"]["scores"]["n"] == metrics["n"] == 4
    assert report["baseline"]["scores"]["brier"] == 0.25
    assert not report["source_provenance"]["independence_verified"]


def test_ece_requires_all_occupied_bins_to_have_support():
    p, y = inputs()
    p["rows"] = [{"id": f"r{i}", "probability": 0.75} for i in range(20)]
    y["rows"] = [{"id": f"r{i}", "eligible": i < 15, "critical_if_incorrectly_approved": False}
                 for i in range(20)]
    assert _eval(p, y)["probability_scores_on_nonabstentions"]["ece"] == 0
    p["rows"][0]["probability"] = 0.05
    assert _eval(p, y)["probability_scores_on_nonabstentions"]["ece"] is None


def test_all_abstentions_are_visible_not_zero_error_or_perfect_calibration():
    p, y = inputs()
    for row in p["rows"]:
        row["probability"] = None
    report = _eval(p, y)
    assert report["selective_decision"]["coverage"] == 0
    assert report["probability_scores_on_nonabstentions"]["brier"] is None
    assert report["selective_decision"]["critical_false_approval_fraction_of_scored_critical_negatives"] is None


def test_reject_duplicate_missing_and_evidence_score_inputs():
    p, y = inputs()
    y["rows"][0]["id"] = "replacement"
    with pytest.raises(ValueError, match="IDs must match"):
        _eval(p, y)
    p, y = inputs()
    y["rows"].append(y["rows"][0])
    with pytest.raises(ValueError, match="Duplicate case"):
        _eval(p, y)
    p, y = inputs()
    p["rows"][0]["evidence_coverage"] = p["rows"][0].pop("probability")
    with pytest.raises(ValueError, match="Evidence scores"):
        _eval(p, y)
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        evaluate(b'{"rows":[],"rows":[]}', json.dumps(y).encode())
    p, y = inputs()
    p["rows"][0]["probability"] = True
    with pytest.raises(ValueError, match="finite"):
        _eval(p, y)


def test_provenance_is_required_but_not_claimed_as_verified():
    p, y = inputs()
    p["cohort_kind"] = y["cohort_kind"] = "adjudicated_evaluation"
    with pytest.raises(ValueError, match="independence"):
        _eval(p, y)
    y["provenance"]["independence_declared"] = True
    y["provenance"]["adjudicator"] = p["provenance"]["producer"]
    with pytest.raises(ValueError, match="separately attributed"):
        _eval(p, y)
    y["provenance"]["adjudicator"] = "description of a separate entity"
    result = _eval(p, y)
    assert result["source_provenance"]["independence_declared"] is True
    assert result["source_provenance"]["independence_verified"] is False
    del y["provenance"]["label_method"]
    with pytest.raises(ValueError, match="missing manifest fields"):
        _eval(p, y)


def test_cross_event_and_critical_positive_rejected():
    p, y = inputs()
    y["event"] = "some_other_event"
    with pytest.raises(ValueError, match="stated event"):
        _eval(p, y)
    p, y = inputs()
    y["rows"][0]["critical_if_incorrectly_approved"] = True
    with pytest.raises(ValueError, match="only negatives"):
        _eval(p, y)
