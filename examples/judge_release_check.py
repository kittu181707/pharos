"""Replay the Kaya release evidence locally without contacting any provider."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from judge_commercial_proof import replay as commercial_replay
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from pharos_procurement_policy_agent import local_stdio_params

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples/acceptance/harbor-transformer"


def require(condition: bool, description: str) -> None:
    if not condition:
        raise RuntimeError(f"Harbor fixture: {description}")


def fixture() -> tuple[dict, dict]:
    for line in (SAMPLE / "acceptance.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(hashlib.sha256((SAMPLE / name).read_bytes()).hexdigest() == digest, f"changed file: {name}")
    manifest = json.loads((SAMPLE / "manifest.json").read_text())
    expected = json.loads((SAMPLE / "expectations.json").read_text())
    return manifest, expected


def check_evidence(sources: list[dict]) -> None:
    for source in sources:
        document = Path(source["document"]).name
        require(source["page"] == 1 and source["verified"]
                and source["quote"] in (SAMPLE / document).read_text(), "expected source quote drifted")


def proof(result: dict, revision: str, expected: dict) -> dict:
    findings = {row["key"]: row for row in result["findings"]}
    lift, thermal = (findings[key] for key in ("weight:elevator", "heat:cooling"))
    milestone = result["milestone"]
    before = milestone["baseline_week"] + milestone["install_test_weeks"]
    after = milestone["alternate_week_best"] + milestone["install_test_weeks"]
    require(before == expected["baseline_week"], "baseline energization drifted")
    require(after == expected["conditional_milestone_if_all_holds_resolve"], "conditional energization drifted")
    potential = milestone["max_recoverable_weeks"]
    require(potential == expected["conditional_recovery_if_all_holds_resolve"], "conditional recovery drifted")
    if expected[revision]["elevator"] == "conclusive":
        # A conclusive physical blocker with no cited route: the weeks are potential only, never credited.
        require(result["substitute_recovery_weeks"] == 0 and result["schedule_answer"] == "not_met",
                "blocked recovery was credited")
    else:
        require(result["substitute_recovery_weeks"] == potential, "conditional recovery drifted")
    require(lift["label"] == expected[revision]["elevator"]
            and lift["computed"]["gross_kg"] == expected[revision]["gross_lift_kg"]
            and lift["computed"]["limit_kg"] == expected["elevator_limit_kg"], "lift finding drifted")
    require(thermal["label"] == "not_stated", "missing loss was no longer held")
    sources = lift["supplier_evidence"] + lift["requirement_evidence"] + thermal["requirement_evidence"]
    check_evidence(sources)
    require(bool(thermal["requirement_evidence"]), "missing cooling citation")
    require(result["buyer_action"] == "ask" and result["buyer_plan_id"] is None, "release hold failed")
    require(result["meta"]["model_calls"] == 0 and result["meta"]["cost_usd"] == 0, "unexpected model use")
    if revision == "B":
        require(result["schedule_answer"] == "met" and result["headline"].startswith("Hold substitution release"),
                "revision must communicate schedule fit separately from release hold")
        require("heat:cooling" in result["diff"]["still_open"] and not result["diff"]["milestone_moved"],
                "revision did not preserve the correct open state")
    return {
        "revision": revision, "version": result["version"], "baseline_energization_week": before,
        "conditional_energization_week": after, "schedule_answer": result["schedule_answer"],
        "conditional_recovery_weeks": potential, "credited_recovery_weeks": result["substitute_recovery_weeks"],
        "lift": {"finding": lift["label"], **lift["computed"]}, "thermal_finding": thermal["label"],
        "buyer_action": result["buyer_action"], "buyer_plan_id": result["buyer_plan_id"],
        "source_quotes": [
            {field: source[field] for field in ("document", "page", "revision", "quote")}
            for source in sources
        ],
        "next_call": result["next_call"],
    }


async def harbor_replay() -> dict[str, Any]:
    manifest, expected = fixture()
    case_id = "kaya-harbor-replay"
    trace: list[dict[str, Any]] = []

    def inputs(entries: list[dict]) -> list[dict]:
        return [
            {"role": entry["role"], "name": entry["path"], "revision": entry.get("revision"),
             "text": (SAMPLE / entry["path"]).read_text()}
            for entry in entries
        ]

    async with stdio_client(local_stdio_params()) as (reader, writer), ClientSession(reader, writer) as client:
        info = await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        require({"recovery_brief", "check_submittal", "find_alternatives"} <= names, "required MCP tools missing")

        async def call(name: str, arguments: dict) -> dict:
            response = await client.call_tool(name, arguments)
            require(not response.isError, f"call failed: {name}")
            payload = response.structuredContent
            require(isinstance(payload, dict), f"missing structured output: {name}")
            trace.append({"tool": name, "case_version": payload.get("version"), "outcome": "ok",
                          "confidence": payload["confidence"], "decision_confidence": payload["decision_confidence"]})
            return payload

        initial = inputs(manifest["documents"])
        revised = inputs(manifest["revisions"][0]["documents"])
        first = await call("recovery_brief", {
            "case_id": case_id, "documents": initial, "recovery_target_weeks": manifest["recovery_target_weeks"],
        })
        second = await call("recovery_brief", {
            "case_id": case_id, "revised_documents": revised, "expected_version": first["version"],
        })
        require(second["version"] > first["version"], "revision did not advance")
        summaries = [proof(first, "A", expected), proof(second, "B", expected)]
        spec = next(doc for doc in initial if doc["role"] == "spec")
        alternatives = await call("find_alternatives", {
            "documents": [spec, {**revised[0], "role": "library"}],
        })
        candidates = alternatives["candidates"]
        require(len(candidates) == 1 and candidates[0]["model"] == "QE-1600"
                and candidates[0]["verdict"] == "supported", "exact candidate handoff drifted")
        selected = candidates[0]
        spec_check = await call("check_submittal", {"case_id": case_id, "offered_model": selected["model"]})
        require(spec_check["offered_model"] == selected["model"],
                "the case submittal check did not preserve the discovered model identity")
        require(spec_check["requirements"] == second["requirement_checks"],
                "the case submittal and recovery tools disagree on the saved revision")
    counts = spec_check["counts"]
    require(counts["complies"] == 5 and not any(
        value for verdict, value in counts.items() if verdict != "complies"
    ), "expected five independent, compliant benchmark requirements")
    for requirement in spec_check["requirements"]:
        lhs, rhs = requirement["requirement_evidence"], requirement["submittal_evidence"]
        require(bool(lhs and rhs), "submittal requirement did not cite both documents")
        check_evidence(lhs + rhs)

    return {
        "mcp_protocol": info.protocolVersion,
        "scenario": "synthetic Harbor; one in-memory MCP case and one supplier revision",
        "submittal_counts": counts,
        "tool_trace": trace,
        "alternatives": [{"model": row["model"], "verdict": row["verdict"]} for row in candidates],
        "revisions": summaries,
    }


async def main() -> None:
    harbor = await harbor_replay()
    commercial = await commercial_replay()
    print(json.dumps({"harbor": harbor, "separate_commercial_controls": commercial}, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
