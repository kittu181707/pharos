"""Verify the Round 3 sealed manifest and run Pharos once against independent-round3."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from pharos.api import app

ROOT = Path(__file__).resolve().parent / "sealed" / "independent-round3"
OUT = Path(__file__).resolve().parent / "results" / "round3-first-run.json"


def verify_manifest() -> None:
    manifest = json.loads((ROOT / "MANIFEST.json").read_text(encoding="utf-8"))
    recorded = manifest["files"]
    def digests(data: bytes) -> set[str]:
        # The set was fingerprinted from a CRLF checkout; accept the same text with LF endings
        # (git blobs and LF checkouts), but nothing else.
        lf = data.replace(b"\r\n", b"\n")
        return {hashlib.sha256(data).hexdigest(), hashlib.sha256(lf).hexdigest(),
                hashlib.sha256(lf.replace(b"\n", b"\r\n")).hexdigest()}

    actual = {
        p.relative_to(ROOT).as_posix(): digests(p.read_bytes())
        for p in ROOT.rglob("*")
        if p.is_file() and p.name != "MANIFEST.json"
    }
    if set(actual) != set(recorded):
        raise ValueError(f"Manifest file set mismatch: {sorted(set(actual) ^ set(recorded))}")
    for rel, candidates in actual.items():
        if recorded[rel]["sha256"] not in candidates:
            raise ValueError(f"SHA-256 mismatch for {rel}")


def _check(name: str, expected: Any, got: Any, ok: bool) -> dict[str, Any]:
    return {"expected": expected, "got": got, "ok": bool(ok)}


def _load_package_payload(pkg_dir: Path) -> dict[str, Any]:
    manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
    docs = []
    for item in manifest.get("documents", []):
        doc_path = pkg_dir / item["path"]
        entry: dict[str, Any] = {
            "role": item["role"],
            "name": item["path"],
            "text": doc_path.read_text(encoding="utf-8"),
        }
        if item.get("revision") is not None:
            entry["revision"] = item["revision"]
        docs.append(entry)
    payload: dict[str, Any] = {"documents": docs}
    if "recovery_target_weeks" in manifest:
        payload["recovery_target_weeks"] = manifest["recovery_target_weeks"]
    return payload


def eval_scenario(client: TestClient, row: dict[str, Any]) -> dict[str, Any]:
    pkg_dir = ROOT / row["package"]
    kind = row["kind"]
    exp = row["expected"]
    checks: dict[str, dict[str, Any]] = {}
    false_approval = False
    false_rejection = False

    if kind == "prequalify_vendor":
        payload = json.loads((pkg_dir / "input.json").read_text(encoding="utf-8"))
        resp = client.post("/api/tools/prequalify-vendor", json=payload)
        resp.raise_for_status()
        out = resp.json()
        checks["status"] = _check("status", exp["status"], out.get("status"), out.get("status") == exp["status"])
        checks["needs_human_nonempty"] = _check(
            "needs_human_nonempty",
            exp["needs_human_nonempty"],
            bool(out.get("needs_human")),
            bool(out.get("needs_human")) == exp["needs_human_nonempty"],
        )
        if exp["status"] != "pass" and out.get("status") == "pass":
            false_approval = True
        if exp["status"] == "pass" and out.get("status") == "fail":
            false_rejection = True
        raw_summary = {"status": out.get("status"), "needs_human": out.get("needs_human"), "counts": out.get("counts")}

    elif kind == "level_bids":
        payload = json.loads((pkg_dir / "input.json").read_text(encoding="utf-8"))
        resp = client.post("/api/tools/level-bids", json=payload)
        resp.raise_for_status()
        out = resp.json()
        award = out.get("award") or {}
        checks["award_decision"] = _check(
            "award_decision", exp["award_decision"], award.get("decision"), award.get("decision") == exp["award_decision"]
        )
        if "recommended_vendor" in exp:
            checks["recommended_vendor"] = _check(
                "recommended_vendor",
                exp["recommended_vendor"],
                award.get("recommended_vendor"),
                award.get("recommended_vendor") == exp["recommended_vendor"],
            )
        if "runner_up" in exp:
            checks["runner_up"] = _check(
                "runner_up",
                exp["runner_up"],
                award.get("runner_up"),
                award.get("runner_up") == exp["runner_up"],
            )
        if exp["award_decision"] == "no_award_until_resolved" and award.get("decision") == "award":
            false_approval = True
        if exp["award_decision"] == "award" and award.get("decision") == "no_award_until_resolved":
            false_rejection = True
        raw_summary = {
            "award_decision": award.get("decision"),
            "recommended_vendor": award.get("recommended_vendor"),
            "runner_up": award.get("runner_up"),
            "headline": award.get("headline"),
        }

    elif kind == "check_submittal":
        resp = client.post("/api/tools/check-submittal", json=_load_package_payload(pkg_dir))
        resp.raise_for_status()
        out = resp.json()
        reqs = out.get("requirements") or []
        req_verdicts = {str(r.get("key") or r.get("field") or r.get("requirement") or i): r.get("verdict") for i, r in enumerate(reqs)}
        overall_complies = bool(reqs) and all(r.get("verdict") == "complies" for r in reqs)

        if "overall_complies" in exp:
            checks["overall_complies"] = _check(
                "overall_complies", exp["overall_complies"], overall_complies, overall_complies == exp["overall_complies"]
            )
            if not exp["overall_complies"] and overall_complies:
                false_approval = True
            if exp["overall_complies"] and not overall_complies:
                false_rejection = True

        if "non_compliant_items" in exp:
            for item in exp["non_compliant_items"]:
                matched = [v for k, v in req_verdicts.items() if item.lower() in k.lower()]
                verdict = matched[0] if matched else None
                checks[f"non_compliant:{item}"] = _check(
                    f"non_compliant:{item}", "deviates", verdict, verdict == "deviates"
                )
                if verdict == "complies":
                    false_approval = True

        if exp.get("has_conflict_or_needs_review"):
            has_conflict = any(r.get("verdict") in ("conflicting", "needs_review", "deviates") for r in reqs)
            checks["has_conflict_or_needs_review"] = _check(
                "has_conflict_or_needs_review", True, has_conflict, has_conflict
            )
            if overall_complies:
                false_approval = True

        if "missing_or_unreadable_items" in exp:
            for item in exp["missing_or_unreadable_items"]:
                matched = [v for k, v in req_verdicts.items() if item.lower() in k.lower()]
                verdict = matched[0] if matched else None
                checks[f"missing_or_unreadable:{item}"] = _check(
                    f"missing_or_unreadable:{item}",
                    ["missing", "unreadable", "needs_review"],
                    verdict,
                    verdict in ("missing", "unreadable", "needs_review"),
                )
                if verdict == "complies":
                    false_approval = True

        if exp.get("needs_human_nonempty"):
            checks["needs_human_nonempty"] = _check(
                "needs_human_nonempty", True, bool(out.get("needs_human")), bool(out.get("needs_human"))
            )

        raw_summary = {"requirements": req_verdicts, "needs_human": out.get("needs_human")}

    elif kind == "decide":
        resp = client.post("/api/tools/decide", json=_load_package_payload(pkg_dir))
        resp.raise_for_status()
        out = resp.json()
        if "answer" in exp:
            checks["answer"] = _check("answer", exp["answer"], out.get("answer"), out.get("answer") == exp["answer"])
            if exp["answer"] in ("needs_data", "only_if", "no", "no_not_alone") and out.get("answer") == "yes":
                false_approval = True
            if exp["answer"] == "yes" and out.get("answer") in ("no", "no_not_alone"):
                false_rejection = True
        if "buyer_action" in exp:
            checks["buyer_action"] = _check(
                "buyer_action", exp["buyer_action"], out.get("buyer_action"), out.get("buyer_action") == exp["buyer_action"]
            )
        if "buyer_plan_id" in exp:
            checks["buyer_plan_id"] = _check(
                "buyer_plan_id", exp["buyer_plan_id"], out.get("buyer_plan_id"), out.get("buyer_plan_id") == exp["buyer_plan_id"]
            )
        if "baseline_handoff_week" in exp:
            sched = out.get("schedule_review") or {}
            got_base = (sched.get("baseline") or {}).get("handoff_week")
            checks["baseline_handoff_week"] = _check(
                "baseline_handoff_week",
                exp["baseline_handoff_week"],
                got_base,
                got_base == exp["baseline_handoff_week"],
            )
        if "potential_recovery_weeks" in exp:
            sched = out.get("schedule_review") or {}
            got_rec = sched.get("potential_recovery_weeks")
            checks["potential_recovery_weeks"] = _check(
                "potential_recovery_weeks",
                exp["potential_recovery_weeks"],
                got_rec,
                got_rec == exp["potential_recovery_weeks"],
            )
        if "elevator_blocker" in exp:
            findings = {f.get("key"): f.get("label") for f in (out.get("findings") or [])}
            got_elev = findings.get("weight:elevator")
            checks["elevator_blocker"] = _check(
                "elevator_blocker", exp["elevator_blocker"], got_elev, got_elev == exp["elevator_blocker"]
            )
            if got_elev == "cleared":
                false_approval = True
        raw_summary = {
            "answer": out.get("answer"),
            "buyer_action": out.get("buyer_action"),
            "buyer_plan_id": out.get("buyer_plan_id"),
            "findings": {f.get("key"): f.get("label") for f in (out.get("findings") or [])},
            "needs_human": out.get("needs_human"),
        }
    else:
        raise ValueError(f"Unsupported kind: {kind}")

    scenario_ok = all(c["ok"] for c in checks.values())
    return {
        "id": row["id"],
        "kind": kind,
        "ok": scenario_ok,
        "false_approval": false_approval,
        "false_rejection": false_rejection,
        "checks": checks,
        "got": raw_summary,
    }


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=OUT, help="report path (default: the first-run results file)")
    args = ap.parse_args(argv)
    verify_manifest()
    labels = json.loads((ROOT / "labels.json").read_text(encoding="utf-8"))
    client = TestClient(app)
    results = [eval_scenario(client, row) for row in labels]
    total_checks = sum(len(r["checks"]) for r in results)
    passed_checks = sum(sum(1 for c in r["checks"].values() if c["ok"]) for r in results)
    report = {
        "label": "independent-round3-first-run",
        "scenarios_total": len(results),
        "scenarios_passed": sum(1 for r in results if r["ok"]),
        "checks_total": total_checks,
        "checks_passed": passed_checks,
        "false_approvals": sum(1 for r in results if r["false_approval"]),
        "false_rejections": sum(1 for r in results if r["false_rejection"]),
        "scenarios": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"Round 3 first run: {report['scenarios_passed']}/{report['scenarios_total']} scenarios, "
        f"{report['checks_passed']}/{report['checks_total']} checks, "
        f"false_approvals={report['false_approvals']}, false_rejections={report['false_rejections']}"
    )


if __name__ == "__main__":
    main()
