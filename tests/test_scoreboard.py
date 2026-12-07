import json

import pytest

from scripts import run_all_evals as scoreboard


@pytest.mark.parametrize("model_calls, expected_exit", [(0, 0), (1, 1)])
def test_main_writes_scoreboard_and_returns_gate_status(tmp_path, monkeypatch, model_calls, expected_exit):
    monkeypatch.setattr(scoreboard, "EVAL", tmp_path)
    (tmp_path / "results").mkdir()
    (tmp_path / "thresholds.json").write_text(json.dumps({
        "sample": {"min_accuracy": 0.5, "min_citation_coverage": 0.75,
                   "max_false_approvals": 0, "max_model_calls": 0, "max_cost_usd": 0},
    }), encoding="utf-8")

    def inventory(scratch, forecast):
        yield "sample", "eval/sample", lambda: scoreboard.score(
            2, 1, citation_coverage=0.75, false_approvals=0, model_calls=model_calls)
        yield "external", "eval/external.py", "A local source file is required."

    monkeypatch.setattr(scoreboard, "run_inventory", inventory)
    assert scoreboard.main([]) == expected_exit
    report = scoreboard.read_json(tmp_path / "results/SCOREBOARD.json")
    assert set(report) == {"schema_version", "ran_at_utc", "python_version", "mode", "sets",
                           "thresholds_passed", "failures"}
    assert report["schema_version"] == 1
    assert report["ran_at_utc"].endswith("+00:00")
    assert report["thresholds_passed"] == (expected_exit == 0)
    scored, skipped = report["sets"]
    assert set(scoreboard.METRICS) <= scored.keys() & skipped.keys()
    assert scored["status"] == "completed"
    assert scored["runtime_seconds"] >= 0
    assert skipped["status"] == "skipped" and skipped["cases"] is None
    markdown = (tmp_path / "results/SCOREBOARD.md").read_text(encoding="utf-8")
    assert "| sample | 2 | 1 | 50.00% | 75.00% |" in markdown
    assert "A local source file is required." in markdown
    if expected_exit:
        assert "sample.model_calls" in report["failures"][0]
        assert "## Failed gates" in markdown


def test_thresholds_reject_regressions_and_missing_measurements():
    def crash():
        raise RuntimeError("evaluation failure")

    rows = scoreboard.collect([
        ("scored", "eval/a", lambda: scoreboard.score(3, 2, false_approvals=1)),
        ("skipped", "eval/b", "A source is required."),
        ("crash", "eval/c", crash),
    ])
    failures = scoreboard.threshold_failures(rows, {
        "scored": {"min_accuracy": 0.7, "min_citation_coverage": 1, "max_false_approvals": 0},
        "skipped": {"min_cases": 1}, "missing": {"min_cases": 1},
    })
    assert len(failures) == 6
    for identifier in ("crash", "scored.accuracy", "scored.citation_coverage",
                       "scored.false_approvals", "skipped", "missing"):
        assert any(message.startswith(identifier + ":") for message in failures)
    with pytest.raises(ValueError, match="Invalid threshold"):
        scoreboard.threshold_failures(rows, {"scored": {"min_nonexistent_metric": 0}})


def test_discover_datasets_groups_case_directories(tmp_path):
    for relative in ("sealed/set-a/one/request.json", "sealed/set-a/two/spec.txt",
                     "set-b/three/manifest.json", "sealed/unprepared/README.md"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True)
        path.touch()
        path.with_name("labels.json").touch()
    assert scoreboard.discover_datasets(tmp_path) == [tmp_path / "sealed/set-a", tmp_path / "set-b"]
