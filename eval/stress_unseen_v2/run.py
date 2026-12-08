"""Replay the frozen cases against the Pharos HTTP API in-process."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import tempfile
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MISSING = object()
DOCUMENT_TOOLS = {
    "check_submittal": "check-submittal", "find_alternatives": "find-alternatives",
    "compare_substitution": "compare", "screen_consequences": "screen",
}
OTHER_TOOLS = {
    "level_bids", "prequalify_vendor", "assess_delivery_risk", "assess_stage_path",
    "estimate_arrival", "forecast_lead_time", "preview_expedite", "check_elevator_load",
}
FIELD_NAMES = {
    "rating": ("kva", "rating", "capacity"),
    "bil": ("bil", "impulse"),
    "impedance": ("impedance", "percent_z"),
    "taps": ("tap",),
    "rise": ("temperature_rise", "temp_rise", "winding_rise"),
    "primary": ("primary_voltage", "primary_kv", "hv_kv"),
}
POSITIVE = {"complies", "award", "pass", "supported", "within_weight_limit", "cleared", "ready_for_review"}
HOLD = {
    "deviates", "missing", "unreadable", "conflicting", "needs_review", "no_award_until_resolved", "fail",
    "pass_with_flags", "needs_data", "needs_dates", "needs_order_date", "needs_approval_date",
    "falls_short", "needs_confirmation", "needs_engineer", "exceeds_limit", "unsourced",
    "possible_duplicate_observations", "insufficient_comparable_history",
}


class Unscorable(Exception):
    """The harness could not replay the case through an applicable API."""


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def verify_manifest():
    path = ROOT / "MANIFEST.json"
    manifest = read_json(path)
    # The set was frozen on Windows with CRLF line endings; .gitattributes checks eval/** out with LF.
    # A file matches if its bytes, or the same text with CRLF line endings, hash to the frozen value.
    def frozen_hash(name, data):
        raw = hashlib.sha256(data).hexdigest()
        crlf = hashlib.sha256(data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")).hexdigest()
        return crlf if manifest["files"].get(name) == crlf else raw
    current = {
        p.relative_to(ROOT).as_posix(): frozen_hash(p.relative_to(ROOT).as_posix(), p.read_bytes())
        for p in (ROOT / "cases").rglob("*") if p.is_file()
    }
    if manifest["algorithm"] != "sha256" or manifest["files"] != current or manifest["file_count"] != len(current):
        raise SystemExit("Frozen case files do not match the manifest.")
    if sum(name.endswith("/expected.json") for name in current) != 40:
        raise SystemExit("Manifest must contain 40 expected.json files.")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def intake(folder):
    text = (folder / "intake.md").read_text(encoding="utf-8")
    return json.loads(text.split("```json\n", 1)[1].split("```", 1)[0])


def encode_document(role, path):
    text = path.read_text(encoding="utf-8").rstrip("\n")
    if "\f" not in text:
        return {"role": role, "name": path.name, "text": text}
    from reportlab.pdfgen.canvas import Canvas

    contents = io.BytesIO()
    pdf = Canvas(contents, invariant=1)
    for page in text.split("\f"):
        body = pdf.beginText(45, 790)
        body.setFont("Helvetica", 10)
        for line in page.splitlines():
            body.textLine(line)
        pdf.drawText(body)
        pdf.showPage()
    pdf.save()
    return {"role": role, "name": path.with_suffix(".pdf").name,
            "content_base64": base64.b64encode(contents.getvalue()).decode("ascii")}


def request_for(tool, folder, inputs):
    if tool in DOCUMENT_TOOLS:
        documents = [encode_document(role, folder / f"{role}.txt")
                     for role in ("spec", "original", "alternate", "library")
                     if (folder / f"{role}.txt").exists()]
        request = {"documents": documents, "equipment_type": "transformer"}
        if tool == "check_submittal" and inputs.get("offered_model"):
            request["offered_model"] = inputs["offered_model"]
        return DOCUMENT_TOOLS[tool], request
    if tool not in OTHER_TOOLS:
        raise Unscorable(f"No route for {tool}")

    if tool == "prequalify_vendor":
        request = inputs["request"]
    elif tool == "assess_stage_path":
        request = inputs["stages"]
    elif tool == "assess_delivery_risk":
        request = {
            **{key: val for key, val in inputs.items() if key != "lines"},
            "po_lines": [{"line_id": row["id"], "baseline": row["baseline"], "proposed": row["proposed"]}
                         for row in inputs["lines"] if row["required"]],
        }
    elif tool == "estimate_arrival":
        lower, upper = inputs["production_min"], inputs["production_max"]
        if lower["source"] != upper["source"]:
            raise Unscorable("Production range API has one source field.")
        request = {
            **{key: val for key, val in inputs.items() if key not in {"production_min", "production_max"}},
            "quoted_production_weeks": {"minimum": lower["value"], "maximum": upper["value"], "source": lower["source"]},
        }
    elif tool == "preview_expedite":
        name = inputs["text_document"]
        request = {"text": (folder / name).read_text(encoding="utf-8"), "source": name, "line_id": inputs["line"]}
    elif tool == "check_elevator_load":
        request = {("limit_kg" if key == "elevator_limit_kg" else key): val for key, val in inputs.items()}
    else:
        request = inputs
    return tool.replace("_", "-"), request


def lookup(root, path):
    for part in re.split(r"\.(?![^\[]*\])", path):
        selector = re.fullmatch(r"([^\[]+)\[id=([^\]]+)\]", part)
        if selector:
            rows = root.get(selector[1], []) if isinstance(root, dict) else []
            root = next((row for row in rows if row.get("id", row.get("line_id")) == selector[2]), MISSING)
        elif isinstance(root, dict):
            root = root.get(part, MISSING)
        elif isinstance(root, list) and part.isdecimal() and int(part) < len(root):
            root = root[int(part)]
        else:
            return MISSING
    return root


def normalized(text):
    return " ".join(str(text).casefold().split())


def match_field(rows, field, key="field"):
    aliases = FIELD_NAMES.get(field, (field,))
    for row in rows:
        labels = [normalized(row.get(k, "")).replace(" ", "_") for k in (key, "label", "title")]
        if any(a in labels for a in aliases):
            return row
    matches = [row for row in rows if any(
        re.search(rf"(?:^|[_:]){re.escape(a)}(?:[_:]|$)", normalized(row.get(key, "")).replace(" ", "_"))
        for a in aliases
    )]
    return matches[0] if len(matches) == 1 else {}


def result_view(tool, result, inputs):
    review = bool(result.get("needs_human"))
    view = dict(result)
    status = result.get("status")
    if tool == "check_submittal":
        row = match_field(result["requirements"], inputs["field"])
        view["@check"] = row
        status = row.get("verdict", "requirement_not_evaluated")
    elif tool == "find_alternatives":
        model = normalized(inputs["offered_model"])
        row = next((r for r in result["candidates"] if normalized(r.get("model")) == model), {})
        view["@check"] = match_field(row.get("requirements", []), inputs["field"])
        status = row.get("verdict", "candidate_not_returned")
    elif tool == "compare_substitution":
        view["@field"] = match_field(result["fields"], inputs["field"])
        diff = match_field(
            [row for row in result["differences"] if row["kind"] == "changed_vs_original"], inputs["field"]
        )
        status = "difference_documented" if diff else "difference_not_reported"
    elif tool == "screen_consequences":
        row = match_field(result["findings"], inputs["field"], "key")
        view["@finding"] = row
        status = row.get("label", "finding_not_reported")
    elif tool == "level_bids":
        award = result.get("award") or {}
        status = award.get("decision", "award_decision_not_returned")
        review = bool(award.get("needs_human"))
    elif tool == "prequalify_vendor":
        field = inputs["selector"]["criterion"]
        view["@criterion"] = match_field(result["criteria"], field, "key")
    elif tool == "assess_delivery_risk":
        if result["proposed"] is None and all(row["proposed"] is None for row in inputs["lines"]):
            # Without a proposed change the API reports only the one applicable scenario.
            view["proposed"] = result["baseline"]
        status = (view["proposed"] or {}).get("status", "scenario_not_returned")
    elif tool == "assess_stage_path":
        status = "calculated" if result.get("weeks_after_handoff") is not None else "needs_data"
    elif tool == "forecast_lead_time" and inputs.get("mode") == "market":
        transit = (result.get("market_prediction") or {}).get("schedule_handoff", {}).get("transit", {})
        status = transit.get("status", status)
    elif tool == "preview_expedite" and "option" in result and result["option"] is None:
        # No preview option can supply a promised readiness week.
        view["option"] = {"new_week": None}
    return view, status, review


def equal_value(actual, expected, tolerance):
    if actual is MISSING:
        return False
    if isinstance(expected, bool):
        return type(actual) is bool and actual == expected
    if isinstance(expected, (int, float)) and not isinstance(actual, bool):
        try:
            return abs(Decimal(str(actual)) - Decimal(str(expected))) <= Decimal(str(tolerance))
        except InvalidOperation:
            return False
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            equal_value(a, e, tolerance) for a, e in zip(actual, expected)
        )
    return actual == expected


def citation_matches(node, requirement, folder):
    name = requirement["document"]
    aliases = {name}
    if "\f" in (folder / name).read_text(encoding="utf-8"):
        aliases.add(str(Path(name).with_suffix(".pdf")))
    return any(citation_at_node(node, requirement, alias) for alias in aliases)


def citation_at_node(node, requirement, name):
    page, excerpt = requirement["page"], requirement["excerpt"]
    if isinstance(node, dict):
        actual_page = node.get("page")
        if actual_page is None and "line" in node and Path(name).suffix == ".txt":
            # The raw one-page expedite paste reports locators by line rather than page.
            actual_page = 1
        if node.get("document") == name and actual_page == page:
            if not excerpt or normalized(excerpt) in normalized(node.get("quote", "")):
                return True
        return any(citation_at_node(child, requirement, name) for child in node.values())
    if isinstance(node, list):
        return any(citation_at_node(child, requirement, name) for child in node)
    if isinstance(node, str) and not excerpt:
        return node == f"{name}, p. {page}"
    return False


def score(expected, result, inputs, folder):
    tool = expected["tool"]
    view, status, review = result_view(tool, result, inputs)
    value_misses = []
    for check in expected["key_values"]:
        actual = lookup(view, check["path"])
        actual_unit = lookup(view, check["path"].rsplit(".", 1)[0] + ".unit") if check["path"].startswith("@check.") else MISSING
        if actual_unit == "V" and check["unit"] == "kV line-to-line" and isinstance(actual, (int, float)):
            # Scale the API's stated volts to kV. Preserve its treatment of the voltage basis.
            actual /= 1000
            actual_unit = "kV"
        unit_matches = actual_unit is MISSING or actual is None or actual_unit in {
            check["unit"], {"%Z": "%", "°C rise": "°C", "kV line-to-line": "kV"}.get(check["unit"], check["unit"])
        }
        if not unit_matches or not equal_value(actual, check["expected"], check["tolerance"]):
            value_misses.append(dict(check, actual="<absent>" if actual is MISSING else actual,
                                     actual_unit=None if actual_unit is MISSING else actual_unit))
    citation_misses = [
        item for item in expected["required_citations"]
        if not citation_matches(lookup(view, item["path"]), item, folder)
    ]
    exact = status == expected["decision"]
    review_miss = review != expected["human_review_required"]
    return {
        "expected": expected["decision"], "actual": status, "exact_decision": exact,
        "expected_human_review": expected["human_review_required"], "actual_human_review": review,
        "review_miss": review_miss, "value_misses": value_misses, "citation_misses": citation_misses,
        "false_approval": status in POSITIVE and not expected["approval_or_clearance"] and expected["decision"] != status,
        "false_hold": expected["approval_or_clearance"] and status in HOLD,
        "outcome": "pass" if exact and not (review_miss or value_misses or citation_misses) else "fail",
    }


def run_case(client, folder):
    expected = read_json(folder / "expected.json")
    tool = expected["tool"]
    entry = {"case_id": folder.name, "tool": tool, "expected": expected["decision"],
             "rationale": expected["rationale"]}
    try:
        inputs = intake(folder)
        route, request = request_for(tool, folder, inputs)
        response = client.post(f"/api/tools/{route}", json=request)
        result = response.json()
        entry.update(http_status=response.status_code, result=result)
        if response.status_code != 200:
            raise Unscorable(f"Public API returned HTTP {response.status_code}")
        entry.update(score(expected, result, inputs, folder))
    except (Unscorable, KeyError, ValueError, TypeError, AttributeError) as exc:
        entry.update(actual="unscorable", outcome="unscorable", exact_decision=False, reason=str(exc))
    return entry


def write_report(destination, manifest_sha256, cases):
    counts = Counter(row["outcome"] for row in cases)
    summary = {
        "cases": len(cases), "exact_decisions": sum(r["exact_decision"] for r in cases),
        "passed_all_checks": counts["pass"], "failed": counts["fail"], "unscorable": counts["unscorable"],
        "false_approvals": sum(r.get("false_approval", False) for r in cases),
        "false_holds": sum(r.get("false_hold", False) for r in cases),
        "citation_misses": sum(len(r.get("citation_misses", [])) for r in cases),
        "cases_with_citation_misses": sum(bool(r.get("citation_misses")) for r in cases),
        "value_misses": sum(len(r.get("value_misses", [])) for r in cases),
        "review_misses": sum(r.get("review_miss", False) for r in cases),
    }
    report = {"manifest_sha256": manifest_sha256, "summary": summary, "cases": cases}
    (destination / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    table = ["# Pharos unseen stress results", "",
             f"Exact decisions **{summary['exact_decisions']}/{len(cases)}**. "
             f"False approvals **{summary['false_approvals']}**, false holds **{summary['false_holds']}**, "
             f"citation misses **{summary['citation_misses']}**, unscorable **{summary['unscorable']}**.", "",
             "| Case | Tool | Expected | Actual | Value misses | Citation misses | Review mismatch | Result |",
             "|---|---|---|---|---:|---:|---|---|"]
    for row in cases:
        scorable = row["outcome"] != "unscorable"
        cells = [row["case_id"], row["tool"], row["expected"], row["actual"],
                 len(row["value_misses"]) if scorable else "—", len(row["citation_misses"]) if scorable else "—",
                 ("yes" if row["review_miss"] else "no") if scorable else "—", row["outcome"]]
        table.append("| " + " | ".join(map(str, cells)) + " |")
    (destination / "results.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    print(f"Reports written to {destination}")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, help="Report directory (defaults to a new system temp directory)")
    args = parser.parse_args(argv)
    manifest_sha256 = verify_manifest()
    destination = args.out_dir.resolve() if args.out_dir is not None else Path(tempfile.mkdtemp(prefix="pharos-stress-"))
    if any(destination.is_relative_to(path) for path in (ROOT / "cases", ROOT.parent / "sealed")):
        parser.error("--out-dir must not be inside a frozen case tree")
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pharos-replay-") as scratch:
        runtime = Path(scratch)
        old_cwd = Path.cwd()
        old_tmp = tempfile.tempdir
        env = {"TMP": scratch, "TEMP": scratch, "TMPDIR": scratch, "PHAROS_DB": str(runtime / "pharos.sqlite3")}
        previous = {key: os.environ.get(key) for key in env}
        try:
            os.environ.update(env)
            tempfile.tempdir = scratch
            os.chdir(runtime)
            from fastapi.testclient import TestClient
            from pharos.api import app

            with TestClient(app, raise_server_exceptions=False) as client:
                cases = [run_case(client, answer.parent) for answer in sorted((ROOT / "cases").glob("*/expected.json"))]
        finally:
            os.chdir(old_cwd)
            tempfile.tempdir = old_tmp
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    if verify_manifest() != manifest_sha256:
        raise SystemExit("Manifest changed during replay.")
    summary = write_report(destination, manifest_sha256, cases)
    return int(summary["false_approvals"] != 0 or summary["unscorable"] != 0 or not cases)


if __name__ == "__main__":
    raise SystemExit(main())
