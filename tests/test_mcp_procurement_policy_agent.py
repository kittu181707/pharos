"""Procurement agent policy exercises a real isolated MCP child, not an Amber client."""
import asyncio
from dataclasses import replace

from mcp import ClientSession
from mcp.client.stdio import stdio_client
import pytest

from examples.pharos_procurement_policy_agent import (
    SCENARIOS, _reply_body, bundled_scenario, evaluate, local_stdio_params, run_demo,
)


def test_real_mcp_calls_stop_or_advance_by_document_and_availability_evidence():
    cases = {row["scenario"]: row for row in asyncio.run(run_demo(SCENARIOS))}
    assert cases["supported"]["policy_action"] == "review_recovery_options"
    assert cases["supported"]["calls"] == ["find_alternatives", "check_submittal", "recovery_brief"]
    assert cases["supported"]["option_count"] > 0
    assert cases["missing_evidence"]["policy_action"] == "request_missing_evidence"
    assert cases["missing_evidence"]["calls"] == ["find_alternatives"]
    assert cases["deviation"]["policy_action"] == "request_alternative"
    assert cases["deviation"]["calls"] == ["find_alternatives"]
    assert cases["availability_unknown"]["policy_action"] == "request_availability"
    assert cases["availability_declined"]["policy_action"] == "request_alternative"
    for name in ("availability_unknown", "availability_declined"):
        assert cases[name]["calls"] == ["find_alternatives", "check_submittal"]
    for row in cases.values():
        assert row["synthetic"] and row["human_approval_required"] and not row["purchase_made"]


@pytest.mark.parametrize(("corruption", "stage", "trace"), [
    ("discovery_missing_citation", "alternatives", ["find_alternatives"]),
    ("discovery_wrong_document", "alternatives", ["find_alternatives"]),
    ("discovery_wrong_source_hash", "alternatives", ["find_alternatives"]),
    ("submittal_wrong_model", "submittal", ["find_alternatives", "check_submittal"]),
    ("submittal_malformed_fields", "submittal", ["find_alternatives", "check_submittal"]),
    ("recovery_invalid_options", "recovery", ["find_alternatives", "check_submittal", "recovery_brief"]),
])
def test_missing_or_malformed_real_mcp_handoff_never_proceeds_as_success(corruption, stage, trace):
    async def run():
        async with stdio_client(local_stdio_params()) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()

            async def injected_handoff(tool, arguments):
                real = _reply_body(await session.call_tool(tool, arguments))
                if tool == "find_alternatives":
                    if corruption == "discovery_missing_citation":
                        real["candidates"][0]["requirements"][0]["submittal_evidence"] = []
                    elif corruption == "discovery_wrong_document":
                        real["candidates"][0]["library_document"] = "other-offer.txt"
                    elif corruption == "discovery_wrong_source_hash":
                        for citation in real["candidates"][0]["requirements"][0]["submittal_evidence"]:
                            citation["sha256"] = "f" * 64
                if tool == "check_submittal":
                    if corruption == "submittal_wrong_model":
                        real["offered_model"] = "Other-Model"
                    elif corruption == "submittal_malformed_fields":
                        real["requirements"] = {"not": "a requirement list"}
                if tool == "recovery_brief" and corruption == "recovery_invalid_options":
                    real["options"] = "unusable"
                return real

            return await evaluate(bundled_scenario("supported"), injected_handoff)

    result = asyncio.run(run())
    assert result["policy_action"] == "review_tool_handoff"
    assert result["blocked_stage"] == stage and result["calls"] == trace
    assert result["human_approval_required"] and not result["purchase_made"]


def test_availability_for_a_different_model_does_not_unlock_recovery():
    original = bundled_scenario("supported")
    offer, = original.offers
    altered = replace(original, offers=(replace(offer, availability_model="Other-SKU"),))

    async def run():
        async with stdio_client(local_stdio_params()) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()

            async def dispatch(tool, arguments):
                return _reply_body(await session.call_tool(tool, arguments))

            return await evaluate(altered, dispatch)

    result = asyncio.run(run())
    assert result["policy_action"] == "request_availability"
    assert result["calls"] == ["find_alternatives", "check_submittal"]
