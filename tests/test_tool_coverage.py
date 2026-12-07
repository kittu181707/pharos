import json
from pathlib import Path

import pytest

from eval.tool_coverage import bundle, summarize


def _data(rows):
    return json.dumps({"scenarios": rows, "label": "synthetic audit logic unit test"}).encode()


def _row(sid, kind, values, **extra):
    return {
        "id": sid, "kind": kind, "package": "same-source-record",
        "checks": {k: {"expected": w, "got": g, "ok": ok} for k, (w, g, ok) in values.items()},
        **extra,
    }


def test_confusion_retains_null_crash_and_explicit_deferral_as_distinct():
    raw = _data([
        _row("a", "check_submittal", {"a": ("needs_review", None, False), "b": ("unreadable", "missing", False),
                                     "c": ("complies", "needs_review", False), "d": ("missing", "missing", True)}),
        _row("b", "check_submittal", {"d": ("missing", None, False)}, error="retained runtime failure"),
        _row("c", "check_submittal", {"e": ("deviates", "complies", False)}),
    ])
    run = summarize(raw, ["check_submittal", "prequalify_vendor"])
    tool = run["by_tool"]["check_submittal"]
    assert tool["source_packages"] == 1
    assert tool["scenarios_with_execution_error"] == 1
    assert tool["checks"] == 6 and tool["checks_passing"] == 1
    field = tool["checks_by_field"]["verdict"]
    assert field["expected_to_observed"]['"needs_review"'] == {"<null>": 1}
    assert field["expected_to_observed"]['"missing"'] == {'"missing"': 1, "<execution error>": 1}
    assert field["observed_null"] == 1
    assert field["explicit_deferrals"] == {
        "expected": 4, "observed": 3, "matched_class": 1, "both_explicit_other_class": 1,
        "unexpected_deferral": 1, "omitted_expected_deferral": 2, "substantive_when_deferral_expected": 0,
    }
    assert tool["error_categories"]["unexpected_compliance"] == 1
    zero = run["by_tool"]["prequalify_vendor"]
    assert zero["coverage"] == "zero_retained_labels" and zero["check_pass_fraction"] is None


def test_numeric_tolerance_is_preserved_and_phrase_checks_are_not_category_classes():
    raw = _data([_row("a", "decide", {
        "max_recoverable_weeks": (4, 4.4, True),
        "baseline_slack_weeks": (None, None, True),
        "next_call_contains": (["wait"], "wait for confirmation", True),
        "buyer_action": ("ask", "ask", True),
    })])
    output = summarize(raw, ["recovery_brief"])
    fields = output["by_tool"]["recovery_brief"]["checks_by_field"]
    assert fields["max_recoverable_weeks"]["passing"] == 1
    assert fields["max_recoverable_weeks"]["mean_absolute_error_on_pairs"] == pytest.approx(0.4)
    assert fields["baseline_slack_weeks"]["numeric_pairs"] == 0
    assert fields["baseline_slack_weeks"]["observed_null"] == 1
    assert fields["next_call_contains"]["type"] == "phrase"
    assert "expected_to_observed" not in fields["next_call_contains"]
    assert fields["buyer_action"]["explicit_deferrals"]["matched_class"] == 1


def test_candidate_membership_does_not_guess_unlabeled_true_negatives():
    raw = _data([_row("a", "find_alternatives", {"supported": (["A", "B"], ["A", "C"], False)})])
    tool = summarize(raw, ["find_alternatives"])["by_tool"]["find_alternatives"]
    assert tool["checks_by_field"]["supported"]["string_set_membership"] == {
        "comparable_checks": 1, "matched_members": 1, "unexpected_members": 1, "missed_members": 1,
    }


def test_reports_not_pooled_even_when_scenario_repeats(tmp_path):
    data = _data([_row("a", "assess_delivery_risk", {"scenario_status": ("needs_dates", "needs_dates", True)})])
    a, b = [tmp_path / name for name in ("a.json", "b.json")]
    a.write_bytes(data)
    b.write_bytes(data + b"\n")
    report = bundle([a, b], ["assess_delivery_risk", "estimate_arrival"])
    assert report["covered_by_any_supplied_report"] == ["assess_delivery_risk"]
    assert [run["labeled_scenarios"] for run in report["runs_not_pooled"]] == [1, 1]
    with pytest.raises(ValueError, match="same source report"):
        bundle([a, a], ["assess_delivery_risk"])


def test_checked_in_public_first_run_matches_the_retained_denominator():
    root = Path(__file__).resolve().parents[1]
    data = (root / "eval/results/blind-track03-public-records-first.json").read_bytes()
    audited = summarize(data, ["assess_delivery_risk", "recovery_brief", "estimate_arrival"])
    assert audited["labeled_scenarios"] == 9
    assert audited["labeled_tools"] == 2
    assert sum(row["checks"] for row in audited["by_tool"].values()) == 50
    assert sum(row["checks_passing"] for row in audited["by_tool"].values()) == 47
