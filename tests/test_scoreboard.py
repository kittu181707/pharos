import json
from pathlib import Path
import tempfile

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
    assert scoreboard.main(["--write-tracked"]) == expected_exit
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


@pytest.mark.parametrize("mode", ["--sealed-free", "--fixture-only"])
def test_policy_prunes_sealed_before_enumeration_and_keeps_public_gates(tmp_path, monkeypatch, mode):
    import os

    root = scoreboard.ROOT
    sealed = scoreboard.EVAL / "sealed"
    real_scandir = os.scandir
    real_read = Path.read_text

    def check(path):
        if isinstance(path, (str, os.PathLike)) and Path(path).is_relative_to(sealed):
            pytest.fail(f"Sealed data accessed at {path}")

    def scandir(path):
        check(path)
        return real_scandir(path)

    def read(path, *args, **kwargs):
        check(path)
        return real_read(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(Path, "read_text", read)
    assert scoreboard.main([
        mode, "--subset", "public-procurement", "--subset", "round1-failure-disposition",
        "--subset", "track03-public-records", "--subset", "false-approval-checks",
        "--out-dir", str(tmp_path),
    ]) == 0
    board = scoreboard.read_json(tmp_path / "SCOREBOARD.json")
    by_name = {row["name"]: row for row in board["sets"]}
    assert board["selection"] == mode[2:]
    assert set(board["inapplicable_thresholds"]) == {"independent-round1", "track03-public-records",
                                                   "citation-audit", "false-approval-checks"}
    public = by_name.pop("public-procurement")
    assert public["cases"] == public["passed"] == 4
    assert all(row["status"] == "policy_excluded" and row["cases"] is None for row in by_name.values())
    assert "## Inapplicable thresholds" in (tmp_path / "SCOREBOARD.md").read_text(encoding="utf-8")
    inventory = dict((name, runner) for name, _, runner in scoreboard.run_inventory(
        tmp_path, root / "data/nonexistent.csv", fixture_only=mode == "--fixture-only", sealed_free=True))
    assert isinstance(inventory["publisher-pdfs"], scoreboard.PolicyExclusion) == (mode == "--fixture-only")


@pytest.mark.parametrize("p95_ms, compliant", [(5537.995, False), (2414.984, True)])
def test_scoreboard_surfaces_benchmark_p95_miss_without_redefining_gates(monkeypatch, p95_ms, compliant):
    from eval import benchmark_extended

    breach = [] if compliant else [f"p95 latency {p95_ms:.3f}ms exceeds SLO 2500.000ms"]
    monkeypatch.setattr(benchmark_extended, "run_extended_benchmark", lambda: {
        "security_probe": {"total_checks": 5, "passed_checks": 5},
        "slo_compliance": {"compliant": compliant, "p95_ms": p95_ms, "breaches": breach},
        "provenance_summary": {"is_acyclic": True},
        "fabrication_audit": {"passed": True},
    })
    row, = scoreboard.collect([("extended-benchmark", "eval/benchmark_extended.py", scoreboard.benchmark_score)])
    assert row["passed"] == (8 if compliant else 7)
    assert row["details"]["slo_compliance"]["breaches"] == breach
    board = scoreboard.build_scoreboard([row], {})
    assert board["thresholds_passed"]
    report = scoreboard.markdown(board)
    assert f"latency SLO {'PASS' if compliant else 'MISS'}" in report
    assert not breach or breach[0] in report


def test_real_inventory_subset_stdout_and_explicit_output(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(scoreboard, "gettempdir", lambda: str(tmp_path))
    tracked = {path: path.read_bytes() for path in (scoreboard.EVAL / "results").glob("SCOREBOARD.*")}
    args = ["--subset", "lead-time-backtest", "--subset", "scms-walkforward",
            "--forecast-csv", str(tmp_path / "absent.csv")]
    assert scoreboard.main([*args, "--stdout"]) == 0
    stdout = capsys.readouterr().out
    assert "| lead-time-backtest |" in stdout
    assert "**scms-walkforward** (skipped). The pinned USAID SCMS delivery CSV is absent. " in stdout
    assert list(tmp_path.iterdir()) == []

    destination = tmp_path / "reports"
    assert scoreboard.main([*args, "--out-dir", str(destination)]) == 0
    board = scoreboard.read_json(destination / "SCOREBOARD.json")
    lead, scms = board["sets"]
    assert lead["source"] == "eval/lead_time_backtest.py" and lead["status"] == "completed"
    assert lead["cases"] > 0 and lead["details"]["reference"]["n"] == lead["cases"]
    assert scms["source"] == "eval/scms_walkforward.py" and scms["status"] == "skipped"
    assert scms["reason"] == "The pinned USAID SCMS delivery CSV is absent. Supply it with --forecast-csv."
    assert {p.name for p in destination.iterdir()} == {"SCOREBOARD.json", "SCOREBOARD.md"}
    assert {path: path.read_bytes() for path in tracked} == tracked


def test_real_scms_adapter_runs_when_csv_is_supplied(tmp_path):
    csv = tmp_path / "scms.csv"
    csv.write_text("PO Sent to Vendor Date,Scheduled Delivery Date,Delivered to Client Date,Vendor,Product Group\n"
                   + "2012-01-01,2012-02-01,2012-02-01,Supplier,A\n" * 30
                   + "2013-02-01,2013-03-01,2013-03-01,Supplier,A\n", encoding="utf-8")
    assert scoreboard.main(["--subset", "scms-walkforward", "--forecast-csv", str(csv),
                            "--out-dir", str(tmp_path)]) == 0
    row, = scoreboard.read_json(tmp_path / "SCOREBOARD.json")["sets"]
    assert row["status"] == "completed" and row["cases"] == 1
    assert row["details"]["eligible_shipments"] == 31


def test_default_output_falls_back_when_temp_is_unwritable(tmp_path, monkeypatch):
    monkeypatch.setattr(scoreboard, "ROOT", tmp_path)
    monkeypatch.setattr(scoreboard, "EVAL", tmp_path / "eval")
    scoreboard.EVAL.mkdir()
    (scoreboard.EVAL / "thresholds.json").write_text("{}")
    monkeypatch.setattr(scoreboard, "gettempdir", lambda: str(tmp_path / "missing-temp"))
    def inventory(scratch, forecast):
        def run_nested():
            with tempfile.TemporaryDirectory() as nested:
                assert Path(nested).parent == scratch
            return scoreboard.score(1, 1)

        yield "sample", "eval/sample", run_nested

    monkeypatch.setattr(scoreboard, "run_inventory", inventory)
    assert scoreboard.main([]) == 0
    fallback = tmp_path / ".pharos-eval-out"
    run, = fallback.iterdir()
    assert {p.name for p in run.iterdir()} == {"SCOREBOARD.json", "SCOREBOARD.md"}
    assert scoreboard.read_json(run / "SCOREBOARD.json")["thresholds_passed"]
    assert not (scoreboard.EVAL / "results").exists()


def test_explicit_output_cannot_overwrite_tracked_files_without_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(scoreboard, "EVAL", tmp_path)
    destination = tmp_path / "results"
    destination.mkdir()
    tracked = destination / "SCOREBOARD.json"
    tracked.write_bytes(b"original")
    with pytest.raises(SystemExit) as exc:
        scoreboard.main(["--out-dir", str(destination)])
    assert exc.value.code == 2
    assert tracked.read_bytes() == b"original"
