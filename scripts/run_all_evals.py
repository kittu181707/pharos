"""Run the local Pharos evaluation inventory and write the judge scoreboard."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cache
import hashlib
from io import StringIO
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from tempfile import TemporaryDirectory, gettempdir, mkdtemp
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

# The evaluation modules and any children must use the checkout, with no bytecode writes.
ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "eval"
METRICS = ("cases", "passed", "accuracy", "citation_coverage", "false_approvals",
           "model_calls", "cost_usd", "runtime_seconds")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def score(cases, passed, *, accuracy=None, citation_coverage=None,
          false_approvals=None, model_calls=0, cost_usd=0, **details):
    return dict(cases=cases, passed=passed,
                accuracy=passed / cases if accuracy is None and cases and passed is not None else accuracy,
                citation_coverage=citation_coverage, false_approvals=false_approvals,
                model_calls=model_calls, cost_usd=cost_usd, details=details)


def usage(metas):
    metas = list(metas)
    return {key: sum(meta[key] for meta in metas) if all(meta.get(key) is not None for meta in metas) else None
            for key in ("model_calls", "cost_usd")}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_fingerprint():
    return {"files": {
        path.relative_to(ROOT).as_posix(): digest(path)
        for path in sorted((ROOT / "pharos").rglob("*.py"))
    }}


def blind_score(dataset, name, reports):
    from eval.audit_blind import audit
    from pharos import blind_eval

    # The blind runner compares both snapshots even when its Git cleanliness gate is disabled.
    with patch.object(blind_eval, "source_fingerprint", source_fingerprint):
        report = blind_eval.run(name, dataset)
    if report["source_changed_during_run"] or report["dataset_changed_during_run"]:
        raise ValueError("Source or dataset changed during scoring.")
    reports[name] = report
    totals = report["totals"]
    checks = audit(report)
    has_compliance = "check_submittal" in report["by_kind"]
    return score(totals["scenarios"], totals["scenarios_ok"],
                 accuracy=totals["items_ok"] / totals["items"],
                 false_approvals=checks["false_compliance"] if has_compliance else None,
                 **usage(row.get("meta") or {} for row in report["scenarios"]),
                 unit="scenarios", accuracy_unit="labeled checks", labeled_checks=totals["items"],
                 labeled_checks_passed=totals["items_ok"], dataset_sha256=report["dataset_sha256"],
                 by_kind=report["by_kind"], failed_cases=[row["id"] for row in report["scenarios"]
                                                         if not row["scenario_ok"]])


def procurement_audit(dataset):
    from eval import audit_procurement

    metas = []

    # Override the audit module's core reference without changing Pharos itself.
    core_check = audit_procurement.core.check_submittal

    def observed_check(*args, **kwargs):
        result = core_check(*args, **kwargs)
        metas.append(result.meta.model_dump() if result.meta else {})
        return result

    with patch.object(audit_procurement, "core", SimpleNamespace(check_submittal=observed_check)):
        return audit_procurement.audit(dataset), usage(metas)


def citation_score(report, telemetry):
    citations = report["citation_native_text"]
    total, verified = citations.get("total", 0), citations.get("native_text_match", 0)
    return score(total, verified, citation_coverage=verified / total if total else None,
                 unit="emitted citations", **telemetry)


def approval_score(report):
    outcomes = report["outcomes"]
    return score(outcomes["labels"], outcomes["exact"], false_approvals=outcomes.get("false_approvals", 0),
                 unit="labeled submittal checks", false_rejections=outcomes.get("false_rejections", 0),
                 shared_execution="citation-audit", model_calls=None, cost_usd=None)


def run_cli(relative, *args):
    result = subprocess.run([sys.executable, "-B", str(EVAL / relative), *map(str, args)],
                            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                            check=True, timeout=300)
    return result.stdout


def local_runners():
    from eval import (bid_level_scale, kaya_rc_schedule, native_tracking_occlusion,
                      native_tracking_stress, recovery_scope_check, schedule_scale, stress_submittal)
    from pharos import core, vision_tracking
    from pharos.schemas import CaseInput, DocumentInput
    from pharos.store import Store
    from random import Random

    def tracking(groups, occlusion=False):
        cases = passed = 0
        for row in groups.values():
            if occlusion:
                cases += row["clips"]
                passed += row.get("correct_full_tracks", row["clips"] - row.get("false_id_reuses", 0))
            else:
                cases += row.get("expected_tracks", row["clips"])
                passed += row.get("complete_correct_tracks", row.get("clips_without_carryover", 0))
        return score(cases, passed, unit="tracking checks", cohorts=groups)

    def stress():
        rng = Random(7)
        cases = passed = items = correct = false_approvals = 0
        metas = []
        for _ in range(300):
            spec, alternate, expected, _ = stress_submittal.build(rng)
            docs = [DocumentInput(role="spec", text=spec, name="spec.txt"),
                    DocumentInput(role="alternate", text=alternate, name="alternate.txt")]
            result = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
            metas.append(result.meta.model_dump())
            actual = {row.field: row.verdict for row in result.requirements}
            matches = sum(actual.get(field) == want for field, want in expected.items())
            false_approvals += sum(actual.get(field) == "complies" and want != "complies"
                                   for field, want in expected.items())
            cases += 1
            passed += matches == len(expected)
            items += len(expected)
            correct += matches
        return score(cases, passed, accuracy=correct / items, false_approvals=false_approvals,
                     **usage(metas), unit="sample packages", accuracy_unit="labeled checks",
                     labeled_checks=items, labeled_checks_passed=correct)

    def recovery():
        # The evaluator only uses this subprocess call for report metadata.
        with patch.object(recovery_scope_check, "subprocess", SimpleNamespace(check_output=lambda *a, **k: "")):
            result = recovery_scope_check.score(20261201, 20)
        return score(result["cases"], result["exact"], unit="sample recovery cases",
                     model_calls=result["model_calls"], cost_usd=result["model_api_cost_usd"],
                     cohorts=result["by_cohort"])

    def schedule_sim():
        report = kaya_rc_schedule.run()
        cases = len(report["known_distribution"]["trials"]) + len(report["deterministic_chain"]["wall_ms"])
        return score(cases, cases, unit="assertion-checked runs")

    def bid_scale():
        result = bid_level_scale.benchmark(48, 36, 25)
        return score(1, int(not result["violations"]), unit="repeated matrix benchmark",
                     runs=result["runs"], violations=result["violations"])

    def schedule_benchmark():
        for size in (500, 2000, 4000):
            schedule_scale.benchmark(size)
        return score(3, 3, unit="assertion-checked workload sizes")

    def range_check():
        report = json.loads(run_cli("range_negative/check_v37_mock.py"))
        rows = report["rows"]
        return score(len(rows), len(rows), unit="assertion-checked guard controls",
                     injected_responses=sum(row["provider_calls"] for row in rows))

    return {
        "bid_level_scale.py": ("bid-level-scale", bid_scale),
        "kaya_rc_schedule.py": ("schedule-simulation", schedule_sim),
        "native_tracking_occlusion.py": ("tracking-occlusion", lambda: tracking(
            native_tracking_occlusion._score(vision_tracking, 51671, 100), occlusion=True)),
        "native_tracking_stress.py": ("tracking-stress", lambda: tracking(native_tracking_stress._run()["cases"])),
        "range_negative/check_v37_mock.py": ("range-guard-controls", range_check),
        "recovery_scope_check.py": ("recovery-scope", recovery),
        "schedule_scale.py": ("schedule-scale", schedule_benchmark),
        "stress_submittal.py": ("submittal-stress", stress),
    }


class Unavailable(Exception):
    """A fixture or execution dependency is unavailable in the offline run."""


def evaluation_files(directory, pattern, *, sealed_free=False):
    if not sealed_free:
        yield from directory.rglob(pattern)
        return
    for root, dirs, files in os.walk(directory):
        dirs[:] = [name for name in dirs if name.casefold() != "sealed"]
        yield from (Path(root) / name for name in files if Path(name).match(pattern))


def discover_datasets(eval_dir, *, sealed_free=False):
    # Round 3 keeps a flat label list scored by eval/run_round3.py, not the blind_eval directory format.
    labels = [path for path in evaluation_files(eval_dir, "labels.json", sealed_free=sealed_free)
              if not path.read_text(encoding="utf-8").lstrip().startswith("[")]
    datasets = {path.parent.parent for path in labels
                if path.with_name("request.json").is_file() or path.with_name("manifest.json").is_file()
                or any(path.parent.glob("spec.*"))}
    return sorted(datasets)


def round3_score():
    from eval import run_round3

    report = run_round3.build_report()
    return score(report["scenarios_total"], report["scenarios_passed"],
                 accuracy=report["checks_passed"] / report["checks_total"],
                 false_approvals=report["false_approvals"], unit="scenarios", accuracy_unit="labeled checks",
                 labeled_checks=report["checks_total"], labeled_checks_passed=report["checks_passed"],
                 false_rejections=report["false_rejections"],
                 failed_cases=[row["id"] for row in report["scenarios"] if not row["ok"]])


def replay_prepared(prepare, name, scratch, reports):
    dataset = scratch / name
    expected = prepare(dataset)
    result = blind_score(dataset, name, reports)
    if result["cases"] != expected:
        raise ValueError(f"Prepared {expected} cases and scored {result['cases']}.")
    return result


def run_mcp():
    from eval import kaya_rc_mcp

    params = kaya_rc_mcp.StdioServerParameters

    def server_parameters(**kwargs):
        kwargs["args"].insert(0, "-B")
        kwargs["env"].update(PYTHONPATH=str(ROOT), PHAROS_LOCAL_PROVIDER="none")
        return params(**kwargs)

    with (patch.object(kaya_rc_mcp, "revision", lambda root: source_fingerprint()["files"]),
          patch.object(kaya_rc_mcp, "StdioServerParameters", server_parameters)):
        report = asyncio.run(kaya_rc_mcp.run_suite(ROOT))
    summary = report["summary"]
    claims = summary["fixture_claims_checked"]
    return score(summary["attempted_calls"], summary["passed_calls"],
                 citation_coverage=summary["fixture_claims_supported"] / claims if claims else None,
                 **usage(report["calls"]), unit="MCP calls", citation_claims_checked=claims,
                 tools_listed=len(report["tools_listed"]),
                 tools_unexercised=report["listed_unexercised_tools"])


SCMS_REQUIRED = "The pinned USAID SCMS delivery CSV is absent. Supply it with --forecast-csv."


def find_scms_csv(supplied, *, sealed_free=False):
    from eval.forecast_backtest import SOURCE_SHA256

    if supplied is not None:
        return supplied if supplied.is_file() else None
    return next((path for folder in (ROOT / "data", EVAL, ROOT / ".cache")
                 for path in sorted(evaluation_files(folder, "*.csv", sealed_free=sealed_free))
                 if digest(path) == SOURCE_SHA256), None)


def require_scms_csv(supplied):
    if supplied is None:
        raise Unavailable(SCMS_REQUIRED)
    return supplied


def forecast_score(supplied):
    from eval.forecast_backtest import backtest

    result = backtest(require_scms_csv(supplied))
    return score(result["forecast_orders"], None, unit="held-out orders with comparable history",
                 **{key: result[key] for key in ("holdout_orders", "estimate_mae_days",
                                                "scheduled_date_mae_days", "upper_90_coverage", "on_time_brier")})


def lead_time_score(supplied):
    from eval.lead_time_backtest import reference_group_leave_out, scms_walk_forward
    from pharos.forecasting import REFERENCE_PATH

    if not REFERENCE_PATH.is_file():
        raise Unavailable("The bundled lead-time reference table data/lead_time_reference.json is absent.")
    reference = reference_group_leave_out()
    scms = (scms_walk_forward(supplied, max_holdout=300) if supplied is not None
            else {"status": "skipped", "reason": SCMS_REQUIRED})
    return score(reference["scored"], None, unit="held-out quoted lead-time observations",
                 held_out_rows=reference["held_out_rows"], skipped_thin_pool=reference["skipped_thin_pool"],
                 reference=reference["overall"], scms=scms)


def scms_score(supplied):
    from eval.scms_walkforward import run_scms_backtest

    result = run_scms_backtest(require_scms_csv(supplied))
    return score(result["evaluated_shipments"], None, unit="held-out shipments",
                 **{key: result[key] for key in ("eligible_shipments", "holdout_start", "csv_sha256",
                                                "nominal_coverage", "overall")})


def vendor_score():
    from eval import vendor_pdf_probe

    directory = ROOT / ".cache" / "public_docs"
    vendors = [item["file"] for item in read_json(ROOT / "data/public_docs_manifest.json") if "ratings" in item]
    missing = [name for name in vendors if not (directory / name).is_file()]
    if len(missing) == len(vendors):
        raise Unavailable("The pinned publisher PDFs are absent from .cache/public_docs.")
    with patch.object(vendor_pdf_probe, "source_fingerprint", source_fingerprint):
        result = vendor_pdf_probe.probe(directory, allow_missing=missing)["runs"]["rules"]
    totals = result["counts"]
    return score(totals["checks"], totals["correct"], **usage(row["meta"] for row in result["rows"]),
                 unit="publisher PDF field and page checks", missing_documents=missing)


def template_score():
    from eval import public_template_probe

    candidates = sorted((ROOT / ".cache" / "public_docs").glob("*.pdf"))
    pdf = next((path for path in candidates if digest(path) == public_template_probe.SHA256), None)
    if pdf is None:
        raise Unavailable("The pinned UFGS PDF is absent from .cache/public_docs.")
    stdout = StringIO()
    with patch.object(public_template_probe, "source_fingerprint", source_fingerprint), redirect_stdout(stdout):
        public_template_probe.main(pdf)
    result = json.loads(stdout.getvalue())
    return score(result["total"], result["passed"], **usage([result["meta"]]), unit="guide specification checks")


def benchmark_score():
    from eval.benchmark_extended import run_extended_benchmark

    result = run_extended_benchmark()
    security = result["security_probe"]
    slo = result["slo_compliance"]
    return score(security["total_checks"] + 3,
                 security["passed_checks"] + sum((result["slo_compliance"]["compliant"],
                                                  result["provenance_summary"]["is_acyclic"],
                                                  result["fabrication_audit"]["passed"])),
                 unit="benchmark checks", p95_ms=slo["p95_ms"], slo_compliance=slo)


def tool_latency_score():
    from eval.tool_latency_benchmark import benchmark

    rows = asyncio.run(benchmark())["tools"].values()
    return score(sum(row["iterations"] for row in rows), sum(row["successful_calls"] for row in rows),
                 **usage({"model_calls": row["model_calls"], "cost_usd": row["model_api_cost_usd"]} for row in rows),
                 unit="MCP calls", tools=len(rows), network_attempts=sum(row["network_attempts"] for row in rows))


def branch_score():
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise Unavailable("The conditional-edge audit requires CPython 3.12.")
    report = json.loads(run_cli("decision_branch_footprint.py"))
    modules = report["modules"]
    counted = sum(row["counted"] for row in modules)
    observed = sum(row["observed"] for row in modules)
    return score(counted, None, unit="conditional bytecode edges", edges_observed=observed,
                 edge_coverage=observed / counted if counted else None)


def round1_disposition(reports, scratch):
    from eval.round1_failure_disposition import disposition

    replay = scratch / "round1-replay.json"
    replay.write_text(json.dumps(reports["independent-round1"]), encoding="utf-8")
    first = EVAL / "results/blind-independent-round1.json"
    retained = EVAL / "results/blind-independent-round1-contract-regression.json"
    result = disposition(first, retained, replay)
    totals = result["totals"]["replay"]
    return score(totals["items"], totals["items_ok"], unit="labeled checks",
                 same_dataset_digest=result["comparable_same_dataset"],
                 disposition=dict(Counter(row["state"] for row in result["checks"])))


UNAVAILABLE_MODULES = {
    "catalogue_coverage.py": "A separately compiled publisher reference roster and matching catalogue report are required.",
    "decision_calibration.py": "Scoring requires paired probabilities and adjudications. The checkout includes a sample test fixture only.",
    "local_model_benchmark.py": "The comparison needs a local model server or a hosted endpoint; its rules-only mode is a baseline, not a scored evaluation.",
    "mcp_readiness.py": "The HTTP readiness benchmark binds to a network socket.",
    "mcp_workload.py": "The HTTP workload benchmark binds to a network socket.",
    "mutation_smoke.py": "The mutation runner writes disposable source copies and invokes pytest with its own cache settings.",
    "native_live_browser.py": "The browser benchmark needs an authorized body image, browser, and an HTTP listener.",
    "native_speech_comparison.py": "The comparison requires pinned speech binaries, model weights, and FFmpeg.",
    "native_speech_stress.py": "The stress run requires a provisioned speech backend and FFmpeg.",
    "native_vision_batch.py": "The batch run requires pinned vision models and an authorized full-body image.",
    "range_negative/check_v37_live.py": "The live control requires a configured model service.",
}

UTILITIES = {
    "export_recovery_adjudication.py": "Exports cases for adjudication.",
    "holdout_manifest.py": "Creates or verifies a manifest for a caller-supplied corpus.",
    "sealed/independent-round1/_generate.py": "Generates Round 1 inputs and labels.",
    "claude_cli_openai_shim.py": "Evaluation adapter that serves the Claude Code CLI as an OpenAI-compatible endpoint for the hosted benchmark arm.",
    "stress_unseen_v2/run.py": "Replays the frozen unseen stress cases through the HTTP API and writes its own report; run it directly.",
}


def audit_report(reports, action):
    from eval import accuracy_split, audit_blind, issue_taxonomy, tool_coverage

    report = reports["independent-round1"]
    data = json.dumps(report).encode()
    checks = [check for row in report["scenarios"] if row["kind"] == "check_submittal"
              for check in row["checks"].values()]
    if action == "accuracy":
        counts = Counter(accuracy_split.classify(c["expected"], c["got"]) for c in checks)
        return score(len(checks), counts["correct"], unit="labeled submittal checks", outcomes=dict(counts))
    if action == "taxonomy":
        audit = issue_taxonomy.audit(data)
        return score(audit["scenarios"], report["totals"]["scenarios_ok"], unit="scenarios",
                     mismatch_count=len(audit["mismatches"]))
    if action == "coverage":
        inventory = asyncio.run(tool_coverage._live_inventory())
        audit = tool_coverage.summarize(data, inventory)
        return score(len(inventory), None, unit="registered tools", labeled_tools=audit["labeled_tools"],
                     unlabeled_tools=[name for name, tool in audit["by_tool"].items() if not tool["checks"]])
    audit = audit_blind.audit(report)
    return score(sum(audit["totals"].values()), audit["totals"]["correct"],
                 false_approvals=audit["false_compliance"], unit="labeled checks",
                 unexpected_unconditional_date_answers=audit["unexpected_unconditional_date_answer"])


SUBSET_DEPENDENCIES = {
    "blind-outcome-audit": {"independent-round1"},
    "submittal-accuracy-split": {"independent-round1"},
    "issue-taxonomy": {"independent-round1"},
    "tool-coverage": {"independent-round1"},
    "round1-failure-disposition": {"independent-round1"},
    "false-approval-checks": {"citation-audit"},
}

SEALED_SOURCES = {
    "independent-round1": "eval/sealed/independent-round1",
    "_generate": "eval/sealed/independent-round1/_generate.py",
}
SEALED_RUNS = {
    "independent-round1", "independent-round2", "independent-round3", "track03-public-records",
    "citation-audit", "export_recovery_adjudication", "local_model_benchmark", *SUBSET_DEPENDENCIES,
}
FIXTURE_RUNS = {"public-procurement", "schedule-simulation", "range-guard-controls", "mcp-stdio", "vendor-discovery-coverage", "product-discovery-coverage"}


@dataclass(frozen=True)
class PolicyExclusion:
    reason: str


def run_inventory(scratch, forecast_csv, *, sealed_free=False, fixture_only=False):
    sealed_free = sealed_free or fixture_only

    def select(name, runner):
        if sealed_free and (name in SEALED_RUNS or name in SEALED_SOURCES):
            return PolicyExclusion("Requires the sealed tree or a sealed evaluation result.")
        if fixture_only and name not in FIXTURE_RUNS:
            return PolicyExclusion("Outside the fast fixture-only inventory.")
        return runner

    def prepared(name):
        if name == "independent-round2":
            from eval.prepare_round2 import prepare
        else:
            from eval.prepare_track03 import prepare
        return replay_prepared(prepare, name, scratch, reports)

    reports = {}
    for dataset in discover_datasets(EVAL, sealed_free=sealed_free):
        name = dataset.name
        yield name, dataset.relative_to(ROOT).as_posix(), select(
            name, lambda dataset=dataset, name=name: blind_score(dataset, name, reports))
    if sealed_free:
        for name, source in SEALED_SOURCES.items():
            yield name, source, select(name, None)

    audit = {}

    @cache
    def scms_csv():
        return find_scms_csv(forecast_csv, sealed_free=sealed_free)

    def citations():
        audit["report"], telemetry = procurement_audit(EVAL / "sealed/independent-round1")
        return citation_score(audit["report"], telemetry)

    def vendor_coverage_score() -> dict:
        from eval.vendor_discovery_coverage import run_coverage

        t0 = perf_counter()
        report = run_coverage(live=False, out=None)  # the scoreboard never rewrites the tracked result
        elapsed = perf_counter() - t0
        total = int(report["total_leads"])
        real = int(report["total_verified_real"])
        invented = int(report["total_invented"])
        return {
            "cases": total,
            "passed": real,
            "accuracy": (real / total) if total else 0.0,
            "citation_coverage": 1.0 if total == real else 0.0,
            "false_approvals": invented,
            "model_calls": 0,
            "cost_usd": 0.0,
            "runtime_seconds": elapsed,
            "details": {
                "needs": report["needs_count"],
                "mean_recall": report["mean_recall"],
                "median_confidence": report["median_confidence"],
            },
        }

    def product_coverage_score() -> dict:
        from eval.product_discovery_coverage import run_coverage

        t0 = perf_counter()
        report = run_coverage(out=None)  # the scoreboard never rewrites the tracked result
        elapsed = perf_counter() - t0
        expected = int(report["total_expected"])
        found = int(report["total_true_equivalents_found"])
        false_m = int(report["total_false_matches"])
        return {
            "cases": expected,
            "passed": found,
            "accuracy": (found / expected) if expected else 0.0,
            "citation_coverage": 1.0 if false_m == 0 else 0.0,
            "false_approvals": false_m,
            "model_calls": 0,
            "cost_usd": 0.0,
            "runtime_seconds": elapsed,
            "details": {
                "needs": report["needs_count"],
                "total_candidates": report["total_candidates"],
                "mean_recall": report["mean_recall"],
            },
        }

    runners = local_runners() | {
        "prepare_round2.py": ("independent-round2", lambda: prepared("independent-round2")),
        "prepare_track03.py": ("track03-public-records", lambda: prepared("track03-public-records")),
        "audit_procurement.py": ("citation-audit", citations),
        "audit_blind.py": ("blind-outcome-audit", lambda: audit_report(reports, "outcomes")),
        "accuracy_split.py": ("submittal-accuracy-split", lambda: audit_report(reports, "accuracy")),
        "issue_taxonomy.py": ("issue-taxonomy", lambda: audit_report(reports, "taxonomy")),
        "tool_coverage.py": ("tool-coverage", lambda: audit_report(reports, "coverage")),
        "kaya_rc_mcp.py": ("mcp-stdio", run_mcp),
        "benchmark_extended.py": ("extended-benchmark", benchmark_score),
        "tool_latency_benchmark.py": ("tool-latency", tool_latency_score),
        "decision_branch_footprint.py": ("decision-branch-footprint", branch_score),
        "forecast_backtest.py": ("forecast-backtest", lambda: forecast_score(scms_csv())),
        "lead_time_backtest.py": ("lead-time-backtest", lambda: lead_time_score(scms_csv())),
        "scms_walkforward.py": ("scms-walkforward", lambda: scms_score(scms_csv())),
        "public_template_probe.py": ("guide-specification", template_score),
        "vendor_pdf_probe.py": ("publisher-pdfs", vendor_score),
        "run_round3.py": ("independent-round3", round3_score),
        "vendor_discovery_coverage.py": ("vendor-discovery-coverage", vendor_coverage_score),
        "product_discovery_coverage.py": ("product-discovery-coverage", product_coverage_score),
        "round1_failure_disposition.py": ("round1-failure-disposition", lambda: round1_disposition(reports, scratch)),
    }
    modules = sorted(path.relative_to(EVAL).as_posix()
                     for path in evaluation_files(EVAL, "*.py", sealed_free=sealed_free))
    for module in modules:
        source = f"eval/{module}"
        if module in runners:
            name, runner = runners[module]
            yield name, source, select(name, runner)
        elif module in UNAVAILABLE_MODULES or module in UTILITIES:
            reason = (UNAVAILABLE_MODULES | UTILITIES)[module]
            name = Path(module).stem
            yield name, source, select(name, reason)
        else:
            name = Path(module).stem
            yield name, source, select(name, None)
    if "audit_procurement.py" in modules:
        yield "false-approval-checks", "eval/audit_procurement.py", select(
            "false-approval-checks", lambda: approval_score(audit["report"]))


def collect(inventory):
    rows = []
    for name, source, runner in inventory:
        started = perf_counter()
        row = {"name": name, "source": source, **dict.fromkeys(METRICS)}
        if isinstance(runner, PolicyExclusion):
            row.update(status="policy_excluded", reason=runner.reason)
        elif isinstance(runner, str):
            row.update(status="skipped", reason=runner)
        elif runner is None:
            row.update(status="error", reason="A discovered evaluation needs a scoreboard adapter.")
        else:
            try:
                row.update(runner(), status="completed")
            except Unavailable as exc:
                row.update(status="skipped", reason=str(exc))
            except Exception as exc:
                row.update(status="error", reason=f"{type(exc).__name__}: {exc}")
            row["runtime_seconds"] = round(perf_counter() - started, 6)
        rows.append(row)
    return rows


def threshold_failures(rows, thresholds):
    failures = [f"{row['name']}: {row['reason']}" for row in rows if row["status"] == "error"]
    by_name = {row["name"]: row for row in rows}
    if len(by_name) != len(rows):
        failures.append("Evaluation names must be unique.")
    for name, limits in thresholds.items():
        row = by_name.get(name)
        if row is None or row["status"] != "completed":
            failures.append(f"{name}: thresholded evaluation did not complete.")
            continue
        for limit, bound in limits.items():
            direction, _, metric = limit.partition("_")
            if (direction not in {"min", "max"} or metric not in METRICS
                    or type(bound) not in (int, float) or not math.isfinite(bound)):
                raise ValueError(f"Invalid threshold {name}.{limit}.")
            value = row[metric]
            if type(value) not in (int, float) or not math.isfinite(value):
                failures.append(f"{name}.{metric}: measurement unavailable for {limit}={bound}.")
            elif (direction == "min" and value < bound) or (direction == "max" and value > bound):
                failures.append(f"{name}.{metric}: {value} violates {limit}={bound}.")
    return failures


def build_scoreboard(rows, thresholds, *, selection=None):
    excluded = {row["name"] for row in rows if row["status"] == "policy_excluded"}
    inapplicable = {name: limits for name, limits in thresholds.items() if name in excluded}
    thresholds = {name: limits for name, limits in thresholds.items() if name not in excluded}
    failures = threshold_failures(rows, thresholds)
    board = {"schema_version": 1, "ran_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "python_version": platform.python_version(), "mode": "offline deterministic",
             "sets": rows, "thresholds_passed": not failures, "failures": failures}
    if selection is not None:
        board.update(selection=selection, inapplicable_thresholds=inapplicable)
    return board


def markdown(board):
    def display(key, value):
        if value is None:
            return "—"
        if key in {"accuracy", "citation_coverage"}:
            return f"{value:.2%}"
        if key == "cost_usd":
            return f"${value:.4f}"
        if key == "runtime_seconds":
            return f"{value:.3f}"
        return str(value)

    lines = ["# Pharos evaluation scoreboard", "",
             f"Ran at {board['ran_at_utc']} with Python {board['python_version']}.",
             f"Thresholds **{'PASS' if board['thresholds_passed'] else 'FAIL'}**.", "",
             "| Evaluation | Cases | Passed | Accuracy | Citation coverage | False approvals | Model calls | Cost (USD) | Runtime (s) |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    if "selection" in board:
        lines.insert(3, f"Selection: `{board['selection']}`.")
    for row in board["sets"]:
        if row["status"] == "completed":
            cells = [row["name"], *(display(key, row[key]) for key in METRICS)]
            lines.append("| " + " | ".join(cells) + " |")
    lines.extend(["", "Blind-set accuracy uses labeled checks. A scenario passes when every check passes. "
                  "Citation coverage is the verified share of emitted citations in the citation audit. "
                  "The MCP row uses the supported share of audited fixture claims. "
                  "Cost covers model API fees. A dash marks an unavailable or inapplicable measurement.",
                  "The false-approval row shares the citation audit's engine calls and reports its own summary time."])
    for row in board["sets"]:
        slo = row.get("details", {}).get("slo_compliance")
        if slo:
            outcome = "PASS" if slo["compliant"] else "MISS"
            lines.extend(["", f"**{row['name']} latency SLO {outcome}**. Measured p95 {slo['p95_ms']:.3f} ms."])
            lines.extend(f"- {breach}" for breach in slo.get("breaches", []))
    notes = [row for row in board["sets"] if row["status"] != "completed"]
    if notes:
        lines.extend(["", "## Evaluation availability", ""])
        lines.extend(f"- **{row['name']}** ({row['status']}). {row['reason']}" for row in notes)
    if board.get("inapplicable_thresholds"):
        lines.extend(["", "## Inapplicable thresholds", ""])
        lines.extend(f"- **{name}**. " + ", ".join(f"`{limit}={bound}`" for limit, bound in limits.items())
                     for name, limits in board["inapplicable_thresholds"].items())
    if board["failures"]:
        lines.extend(["", "## Failed gates", "", *(f"- {failure}" for failure in board["failures"])])
    return "\n".join(lines) + "\n"


def write_reports(board, destination):
    (destination / "SCOREBOARD.json").write_text(json.dumps(board, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (destination / "SCOREBOARD.md").write_text(markdown(board), encoding="utf-8")


def new_workspace(create):
    """Allocate a private run directory, falling back when system temp is unusable."""
    try:
        directory = Path(gettempdir())
        if directory.resolve() != Path.cwd().resolve():
            return create(dir=directory, prefix="pharos-scoreboard-")
    except OSError:
        pass
    fallback = ROOT / ".pharos-eval-out"
    fallback.mkdir(exist_ok=True)
    return create(dir=fallback, prefix="pharos-scoreboard-")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forecast-csv", type=Path, help="Local pinned USAID SCMS delivery history")
    parser.add_argument("--out-dir", type=Path, help="Write reports to this directory instead of system temp")
    parser.add_argument("--stdout", action="store_true", help="Print the Markdown report; omit default file output")
    parser.add_argument("--write-tracked", action="store_true", help="Refresh the tracked reports in eval/results")
    parser.add_argument("--subset", action="append", metavar="EVALUATION", help="Run only the named evaluation (repeatable)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--sealed-free", action="store_true", help="Prune the sealed tree and exclude dependent evaluations")
    selection.add_argument("--fixture-only", action="store_true", help="Run a fast, sealed-free suite using bundled fixtures")
    args = parser.parse_args(argv)
    mode = "fixture-only" if args.fixture_only else "sealed-free" if args.sealed_free else None
    if (args.subset or mode) and args.write_tracked:
        parser.error("--write-tracked requires the full inventory")
    if (mode and args.forecast_csv is not None
            and args.forecast_csv.resolve().is_relative_to((EVAL / "sealed").resolve())):
        parser.error("A sealed-free selection cannot read a forecast CSV from eval/sealed")

    tracked = EVAL / "results"
    if args.out_dir is not None and not args.write_tracked:
        names = ("SCOREBOARD.json", "SCOREBOARD.md")
        tracked_files = {(tracked / name).resolve() for name in names}
        if any((args.out_dir / name).resolve() in tracked_files for name in names):
            parser.error("Writing to the tracked scoreboard requires --write-tracked")

    destination = args.out_dir
    if destination is None and not (args.stdout or args.write_tracked):
        destination = Path(new_workspace(mkdtemp))
    if destination is not None:
        destination.mkdir(parents=True, exist_ok=True)
        scratch = TemporaryDirectory(dir=destination, prefix=".scratch-")
    else:
        scratch = new_workspace(TemporaryDirectory)

    sys.dont_write_bytecode = True
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    env = {"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
           "PYTEST_ADDOPTS": "-p no:cacheprovider", "PHAROS_LLM_PROVIDER": "none",
           "PHAROS_LOCAL_PROVIDER": "none", "PHAROS_NATIVE_MEDIA": "disabled", "PHAROS_DB": ":memory:",
           "PHAROS_MCP_EXTENDED": "0"}
    thresholds = read_json(EVAL / "thresholds.json")
    with scratch as tmp, patch.object(tempfile, "tempdir", tmp), patch.dict(
        os.environ, env | {"HYPOTHESIS_STORAGE_DIRECTORY": tmp, "TMP": tmp, "TEMP": tmp, "TMPDIR": tmp}
    ):
        options = {"sealed_free": args.sealed_free, "fixture_only": args.fixture_only} if mode else {}
        inventory = run_inventory(Path(tmp), args.forecast_csv, **options)
        if args.subset:
            selected = set(args.subset)
            needed = selected.union(*(SUBSET_DEPENDENCIES.get(name, set()) for name in selected))
            inventory = [entry for entry in inventory if entry[0] in needed]
            unknown = needed - {name for name, _, _ in inventory}
            if unknown:
                parser.error(f"Unknown evaluations: {', '.join(sorted(unknown))}")
            thresholds = {name: limits for name, limits in thresholds.items() if name in needed}
        rows = collect(inventory)
    board = build_scoreboard(rows, thresholds, selection=mode)
    if args.write_tracked:
        write_reports(board, tracked)
    if destination is not None and (not args.write_tracked or destination.resolve() != tracked.resolve()):
        write_reports(board, destination)
    for directory in dict.fromkeys(path for path in (destination, tracked if args.write_tracked else None) if path):
        print(f"Reports written to {directory}", file=sys.stderr)
    if args.stdout:
        print(markdown(board), end="")
    else:
        counts = Counter(row["status"] for row in rows)
        result = "PASS" if board["thresholds_passed"] else "FAIL"
        exclusions = f", {counts['policy_excluded']} policy excluded" if mode else ""
        print(f"Scoreboard {result}: {counts['completed']} completed, {counts['skipped']} skipped, "
              f"{counts['error']} errors{exclusions}.")
        for failure in board["failures"]:
            print(f"  {failure}")
    return int(not board["thresholds_passed"])


if __name__ == "__main__":
    raise SystemExit(main())
