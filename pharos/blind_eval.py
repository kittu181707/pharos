"""Score Pharos on an independently authored blind set (blind/<scenario>/labels.json).

The scenarios were written by a separate author who never saw the code. The first run is written once to
eval/results/blind-first-run.json together with the git commit and a hash of every source file; a later run
refuses to overwrite it, so a re-run after fixes is a separate, labelled file and the first result stays public.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from . import core
from .schemas import CaseInput, DocumentInput
from .checks import WeekFact
from .schedule import PurchaseOrderLine, assess_delivery_risk
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
BLIND = ROOT / "blind"
RESULTS = ROOT / "eval" / "results"
LIB_PREFIXES = ("library", "lib", "datasheet", "catalog")


def source_fingerprint() -> dict[str, Any]:
    files = sorted((ROOT / "pharos").glob("*.py"))
    out: dict[str, Any] = {"files": {f.name: hashlib.sha256(f.read_bytes()).hexdigest()[:16] for f in files}}
    try:
        out["commit"] = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        out["source_clean"] = subprocess.run(["git", "status", "--porcelain", "pharos"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip() == ""
    except Exception:
        out["commit"], out["source_clean"] = None, None
    return out


def _docs(d: Path) -> list[DocumentInput]:
    docs = []
    for f in sorted(d.iterdir()):
        if f.name in {"labels.json", "manifest.json"} or f.suffix.lower() not in {".pdf", ".txt", ".csv"}:
            continue
        stem = f.stem.lower()
        role = "spec" if stem.startswith("spec") else "alternate" if stem.startswith(("alternate", "submittal")) else "original" if stem.startswith("original") else "library" if stem.startswith(LIB_PREFIXES) else None
        if role:
            docs.append(DocumentInput(role=role, path=str(f), name=f.name))
    return docs


DECISION_GROUPS = {
    "schedule": ("answer", "max_recoverable_weeks", "selected_recovery_weeks", "controlling_lines", "schedule_answer",
                 "best_plan_id", "best_plan_recovery_weeks", "substitute_answer", "substitute_recovery_weeks",
                 "baseline_deadline_status", "baseline_target_status", "baseline_slack_weeks"),
    "buying": ("buyer_action", "recommended_option_id", "buyer_plan_id"),
    "next_call": ("next_call_party", "plan_next_call_party", "next_call_contains", "plan_next_call_contains"),
}

RISK_FIELDS = ("potential_recovery_weeks", "handoff_week", "scenario_status", "controlling_lines")
CALL_TEXT_FIELDS = ("next_call_contains", "plan_next_call_contains")


def _decision_group(key: str) -> str:
    if key.startswith(("action:", "proposed_action:", "baseline_action:", "substitute_action:")):
        return "po_actions"
    return next(group for group, fields in DECISION_GROUPS.items() if key in fields)


def _expected_checks(lab: dict) -> dict:
    """Keep every labeled item in the denominator, including when a tool crashes."""
    kind, exp = lab['kind'], lab['expected']
    if kind == 'check_submittal':
        return exp['verdicts']
    if kind == 'find_alternatives':
        return {key: exp.get(key, []) for key in ('supported', 'falls_short', 'needs_confirmation')} | {'none_supported': exp['none_supported']}
    checks = {f'action:{line}': action for line, action in exp.get('line_actions', {}).items()}
    if kind == 'decide':
        checks.update({key: exp[key] for fields in DECISION_GROUPS.values() for key in fields if key in exp})
        for prefix in ("proposed", "baseline", "substitute"):
            checks.update({f"{prefix}_action:{line}": action for line, action in exp.get(f"{prefix}_line_actions", {}).items()})
        for key in CALL_TEXT_FIELDS:
            if key in exp:
                phrases = exp[key]
                if not isinstance(phrases, list) or not phrases or any(not isinstance(p, str) or not p.strip() for p in phrases):
                    raise ValueError(f"{key} must list one or more nonempty phrases.")
    if kind == 'assess_delivery_risk':
        checks.update({key: exp[key] for key in RISK_FIELDS if key in exp})
        checks.update({f"margin:{line}": margin for line, margin in exp.get("line_deadline_margins", {}).items()})
    return checks


def _call_contains(text: str | None, phrases: list[str]) -> bool:
    if not text:
        return False
    words = " ".join(text.casefold().split())
    return all(re.search(rf"(?<!\w){re.escape(' '.join(phrase.casefold().split()))}(?!\w)", words)
               for phrase in phrases)


def run_scenario(d: Path, lab: dict[str, Any]) -> dict[str, Any]:
    kind, exp = lab["kind"], lab["expected"]
    st = Store(":memory:")
    if kind == "check_submittal":
        res = core.check_submittal(CaseInput(documents=_docs(d), offered_model=lab.get("offered_model")), st)
        got = {r.field: r.verdict for r in res.requirements}
        want = exp["verdicts"]
        checks = {f: {"expected": v, "got": got.get(f), "ok": got.get(f) == v} for f, v in want.items()}
        extra = sorted(set(got) - set(want))
        return {"checks": checks, "unlabeled_fields_reported": extra, "meta": res.meta.model_dump()}
    if kind == "decide":
        res = core.decide_and_ask(CaseInput(package_dir=str(d)), st)
        mx = res.milestone.max_recoverable_weeks if res.milestone else None
        want_mx = exp.get("max_recoverable_weeks")
        mx_ok = (mx is None and want_mx is None) or (mx is not None and want_mx is not None and abs(float(mx) - float(want_mx)) < 0.51)
        checks = ({"max_recoverable_weeks": {"expected": want_mx, "got": mx, "ok": mx_ok}}
                  if "max_recoverable_weeks" in exp else {})
        selected = next((o for o in res.options if o["id"] == res.recommended_option_id), {})
        if "answer" in exp:
            checks["answer"] = {"expected": exp["answer"], "got": res.answer, "ok": res.answer == exp["answer"]}
        observed = {"buyer_action": res.buyer_action, "recommended_option_id": res.recommended_option_id,
                    "next_call_party": (res.next_call or {}).get("party"),
                    "selected_recovery_weeks": selected.get("recovery_weeks_conservative"),
                    "controlling_lines": sorted(selected.get("controlling_lines_conservative", []))}
        proposed = res.best_schedule_plan or res.substitute_plan
        base = res.baseline_plan
        observed.update(
            schedule_answer=res.schedule_answer, buyer_plan_id=res.buyer_plan_id,
            best_plan_id=res.best_schedule_plan.option_id if res.best_schedule_plan else None,
            best_plan_recovery_weeks=res.best_schedule_plan.recovery_weeks_conservative if res.best_schedule_plan else None,
            substitute_answer=res.substitute_answer, substitute_recovery_weeks=res.substitute_recovery_weeks,
            baseline_deadline_status=base.hard_deadline_status if base else None,
            baseline_target_status=base.requested_target_status if base else None,
            baseline_slack_weeks=base.hard_deadline_slack_weeks if base else None,
            plan_next_call_party=(proposed.next_call or {}).get("party") if proposed else None,
            next_call_contains=(res.next_call or {}).get("why"),
            plan_next_call_contains=(proposed.next_call or {}).get("why") if proposed else None,
        )
        for prefix, plan in (("proposed", proposed), ("baseline", base), ("substitute", res.substitute_plan)):
            actions = {row.line_id: row.action for row in plan.line_actions} if plan else {}
            for line, want in exp.get(f"{prefix}_line_actions", {}).items():
                checks[f"{prefix}_action:{line}"] = {"expected": want, "got": actions.get(line), "ok": actions.get(line) == want}
        for key, got in observed.items():
            if key in exp:
                want = sorted(exp[key]) if key == "controlling_lines" else exp[key]
                checks[key] = {"expected": want, "got": got,
                               "ok": _call_contains(got, want) if key in CALL_TEXT_FIELDS else got == want}
        actions = {row["line_id"]: row["action"] for row in res.ranking}
        for line, want in exp.get("line_actions", {}).items():
            checks[f"action:{line}"] = {"expected": want, "got": actions.get(line), "ok": actions.get(line) == want}
        return {"checks": checks, "meta": res.meta.model_dump()}
    if kind == "assess_delivery_risk":
        request = json.loads((d / "request.json").read_text(encoding="utf-8"))
        lines = [PurchaseOrderLine.model_validate(line) for line in request.pop("po_lines")]
        result = assess_delivery_risk(lines, **{key: WeekFact.model_validate(value) for key, value in request.items() if value is not None})
        scenario = result.proposed or result.baseline
        observed = {
            "potential_recovery_weeks": result.potential_recovery_weeks,
            "handoff_week": scenario.handoff_week,
            "scenario_status": scenario.status,
            "controlling_lines": scenario.controlling_line_ids,
            **{f"action:{row.line_id}": row.action for row in scenario.lines_by_urgency},
            **{f"margin:{row.line_id}": row.margin_to_deadline_weeks for row in scenario.lines_by_urgency},
        }
        expected = _expected_checks(lab)
        if "controlling_lines" in expected:
            expected["controlling_lines"] = sorted(expected["controlling_lines"])
        return {"meta": result.meta.model_dump(), "checks": {
            key: {"expected": want, "got": observed.get(key), "ok": key in observed and observed[key] == want}
            for key, want in expected.items()
        }}
    if kind == "find_alternatives":
        res = core.find_alternatives(CaseInput(documents=_docs(d)), st)
        by: dict[str, set[str]] = {"supported": set(), "falls_short": set(), "needs_confirmation": set()}
        for c in res.candidates:
            by[c.verdict].add((c.model or "").strip())
        checks = {k: {"expected": sorted(exp.get(k, [])), "got": sorted(by[k]), "ok": set(exp.get(k, [])) == by[k]} for k in by}
        checks["none_supported"] = {"expected": exp.get("none_supported"), "got": res.none_supported, "ok": res.none_supported == exp.get("none_supported")}
        return {"checks": checks, "meta": res.meta.model_dump()}
    raise ValueError(f"unknown kind {kind}")


def _dataset_fingerprint(dataset: Path) -> tuple[list[Path], str]:
    scenarios = sorted(p for p in dataset.iterdir() if (p / "labels.json").is_file())
    if not scenarios:
        raise ValueError("No labeled scenario directories in the evaluation set.")
    digest = hashlib.sha256()
    for scenario in scenarios:
        for file in sorted(p for p in scenario.rglob("*") if p.is_file()):
            digest.update(file.relative_to(dataset).as_posix().encode() + b"\0" + hashlib.sha256(file.read_bytes()).digest())
    return scenarios, digest.hexdigest()


def run(label: str, dataset: Path = BLIND, *, require_clean: bool = False) -> dict[str, Any]:
    start = source_fingerprint()
    if require_clean and start["source_clean"] is not True:
        raise ValueError("The Pharos source must be clean before a sealed evaluation.")
    scen, digest = _dataset_fingerprint(dataset)
    rows, per_kind, per_pkg = [], {}, {}
    for d in scen:
        lab = json.loads((d / "labels.json").read_text(encoding="utf-8"))
        expected = _expected_checks(lab)
        if not expected:
            raise ValueError(f"Missing scorable labels for {d.name}")
        try:
            r = run_scenario(d, lab)
        except Exception as exc:  # a crash is a failure, recorded as such
            r = {"error": f"{type(exc).__name__}: {exc}", "checks": {k: {"expected": v, "got": None, "ok": False} for k, v in expected.items()}}
        ok = bool(r["checks"]) and not r.get("error") and all(c["ok"] for c in r["checks"].values())
        n_ok = sum(c["ok"] for c in r["checks"].values())
        rows.append({"id": lab["id"], "package": lab["package"], "kind": lab["kind"], "scenario_ok": ok, "items_ok": n_ok, "items": len(r["checks"]), **r})
        for key, agg in ((lab["kind"], per_kind), (lab["package"], per_pkg)):
            a = agg.setdefault(key, {"scenarios": 0, "scenarios_ok": 0, "items": 0, "items_ok": 0})
            a["scenarios"] += 1
            a["scenarios_ok"] += ok
            a["items"] += len(r["checks"])
            a["items_ok"] += n_ok
    decision_groups: dict[str, dict[str, int]] = {}
    for row in rows:
        if row["kind"] != "decide":
            continue
        for key, check in row["checks"].items():
            counts = decision_groups.setdefault(_decision_group(key), {"items": 0, "items_ok": 0})
            counts["items"] += 1
            counts["items_ok"] += check["ok"]
    tot = {"scenarios": len(rows), "scenarios_ok": sum(r["scenario_ok"] for r in rows), "items": sum(r["items"] for r in rows), "items_ok": sum(r["items_ok"] for r in rows)}
    end_source = source_fingerprint()
    _, end_digest = _dataset_fingerprint(dataset)
    source_changed = start != end_source
    dataset_changed = digest != end_digest
    if require_clean and (source_changed or dataset_changed):
        raise ValueError("Source or dataset changed during the sealed evaluation. No result was written.")
    return {"label": label, "dataset_sha256": digest, "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "fingerprint": start, "source_changed_during_run": source_changed, "dataset_changed_during_run": dataset_changed,
            "totals": tot, "by_kind": per_kind, "by_package": per_pkg, "decision_groups": decision_groups, "scenarios": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pharos-blind")
    ap.add_argument("--label", default="first-run", help="result file label; 'first-run' can be written once")
    ap.add_argument("--dataset", type=Path, default=BLIND, help="directory containing independently labeled scenario folders")
    ap.add_argument("--require-clean", action="store_true", help="Reject dirty or changing code and changed input files.")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.label) or not args.dataset.is_dir():
        ap.error("supply a dataset directory and a simple alphanumeric, dash or underscore label")
    RESULTS.mkdir(parents=True, exist_ok=True)
    name = "blind-first-run.json" if args.label == "first-run" else f"blind-{args.label}.json"
    out = RESULTS / name
    if out.exists():
        print(f"{out} already exists and is not overwritten; use --label <name> for a re-run", file=sys.stderr)
        return 2
    try:
        res = run(args.label, args.dataset, require_clean=args.require_clean)
    except ValueError as exc:
        ap.error(str(exc))
    with out.open("x", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    t = res["totals"]
    print(f"{t['scenarios_ok']}/{t['scenarios']} scenarios fully correct; {t['items_ok']}/{t['items']} labelled items correct -> {out}")
    for r in res["scenarios"]:
        if not r["scenario_ok"]:
            bad = [f"{k}: expected {c['expected']} got {c['got']}" for k, c in r["checks"].items() if not c["ok"]]
            print(f"  FAIL {r['id']} ({r['kind']}): {r.get('error') or '; '.join(bad)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
