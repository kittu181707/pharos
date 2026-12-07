"""Comprehensive tests for the Track 03 extended specialist contract layer."""
from __future__ import annotations

import asyncio
import math
import sys
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.server.fastmcp import FastMCP

from pharos.specialists_extended import (
    EXTENDED_SPECIALIST_SPECS,
    ContractViolationError,
    SpecialistResponse,
    handoff_payload,
    register_extended_api_routes,
    register_extended_mcp_tools,
    verify_track03_contracts,
)

EXPECTED_TOOL_NAMES = {
    "import_project_schedule",
    "simulate_schedule_risk",
    "forecast_lead_time",
    "ingest_jobsite_media",
    "link_procurement_records",
    "evaluate_bid_tco_npv",
    "check_standards_and_multilingual",
    "trace_decision_provenance",
    "create_adjudication_packet",
}


def _valid_response(**overrides) -> SpecialistResponse:
    base = {
        "specialist": "simulate_schedule_risk",
        "status": "ok",
        "confidence": 0.92,
        "needs_human": False,
        "human_handoff_reason": None,
        "sources": [{"document": "p6_schedule.xer", "page": 1, "quote": "TX-101 duration 14d"}],
        "data": {"p50_weeks": 14.0, "p80_weeks": 16.5, "p95_weeks": 19.0},
        "telemetry": {"latency_ms": 2.4, "model_calls": 0, "cost_usd": 0.0},
    }
    base.update(overrides)
    return SpecialistResponse(**base)


def test_verify_track03_contracts_accepts_valid_response():
    res = _valid_response()
    verified = verify_track03_contracts(res)
    assert verified["specialist"] == "simulate_schedule_risk"
    assert verified["confidence"] == 0.92


def test_verify_track03_contracts_rejects_missing_sources_on_ok():
    res = _valid_response(sources=[])
    with pytest.raises(ContractViolationError, match="explicit sources"):
        verify_track03_contracts(res)


def test_verify_track03_contracts_rejects_unflagged_low_confidence():
    res = _valid_response(confidence=0.45, needs_human=False, human_handoff_reason=None)
    with pytest.raises(ContractViolationError, match="needs_human=True"):
        verify_track03_contracts(res)


def test_verify_track03_contracts_rejects_missing_handoff_reason():
    res = _valid_response(confidence=0.45, needs_human=True, human_handoff_reason="   ")
    with pytest.raises(ContractViolationError, match="human_handoff_reason"):
        verify_track03_contracts(res)


@pytest.mark.parametrize("bad_confidence", [-0.01, 1.01, True, math.nan, math.inf])
def test_verify_track03_contracts_rejects_invalid_confidence(bad_confidence):
    raw = _valid_response().model_dump()
    raw["confidence"] = bad_confidence
    with pytest.raises(ContractViolationError):
        verify_track03_contracts(raw)


def test_verify_track03_contracts_rejects_non_bool_needs_human():
    raw = _valid_response().model_dump()
    raw["needs_human"] = "yes"
    with pytest.raises(ContractViolationError, match="boolean"):
        verify_track03_contracts(raw)


def test_verify_track03_contracts_rejects_fabricated_entities():
    res = _valid_response(data={"vendor": "FABRICATED_ACME_CORP"})
    with pytest.raises(ContractViolationError, match="Fabricated"):
        verify_track03_contracts(res)

    res_flag = _valid_response(data={"vendor": {"name": "Ghost", "is_fabricated": True}})
    with pytest.raises(ContractViolationError, match="fabricated flag"):
        verify_track03_contracts(res_flag)


def test_verify_track03_contracts_rejects_ungrounded_source_entry():
    res = _valid_response(sources=[{"note": "no provenance keys"}])
    with pytest.raises(ContractViolationError, match="provenance keys"):
        verify_track03_contracts(res)


def test_register_extended_mcp_tools_and_invoke():
    mcp = FastMCP("PharosExtendedTest")
    registered = register_extended_mcp_tools(mcp)
    assert set(registered) == EXPECTED_TOOL_NAMES

    async def _run():
        tools = await mcp.list_tools()
        tool_names = {t.name for t in tools}
        assert EXPECTED_TOOL_NAMES.issubset(tool_names)
        for t in tools:
            if t.name in EXPECTED_TOOL_NAMES:
                assert t.outputSchema is not None

        _, structured = await mcp.call_tool(
            "import_project_schedule",
            {
                "payload": {"format": "xer", "project_id": "SUB-01"},
                "sources": [{"document": "master_schedule.xer", "quote": "TX-101"}],
            },
        )
        verify_track03_contracts(structured)
        assert structured["specialist"] == "import_project_schedule"
        assert structured["status"] == "unavailable"
        assert structured["needs_human"] is True

    asyncio.run(_run())


def test_register_extended_api_routes_and_post_all():
    app = FastAPI()
    routes = register_extended_api_routes(app)
    assert "/api/tools/extended" in routes
    assert len(routes) == len(EXPECTED_TOOL_NAMES) + 1

    client = TestClient(app)
    listing = client.get("/api/tools/extended")
    assert listing.status_code == 200
    assert listing.json()["count"] == 9

    for spec in EXTENDED_SPECIALIST_SPECS:
        resp = client.post(
            spec.route_path,
            json={
                "payload": {"sample_key": "sample_val"},
                "sources": [{"document": "spec.pdf", "page": 3, "quote": "2500 kVA"}],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        verify_track03_contracts(body)
        assert body["specialist"] == spec.name
        assert body["sources"][0]["document"] == "spec.pdf"


def test_handoff_payload_chaining_between_specialists(monkeypatch):
    fake_mod = types.ModuleType("pharos.schedule_import")

    def fake_import(payload, sources):
        return {
            "specialist": "import_project_schedule",
            "status": "ok",
            "confidence": 0.95,
            "needs_human": False,
            "sources": sources,
            "data": {"tasks": [{"id": "A10", "duration_days": 14}], "format": payload.get("format", "xer")},
        }

    fake_mod.import_project_schedule = fake_import
    monkeypatch.setitem(sys.modules, "pharos.schedule_import", fake_mod)

    from pharos.specialists_extended import (
        create_adjudication_packet,
        import_project_schedule,
        simulate_schedule_risk,
    )

    step1 = import_project_schedule(
        payload={"format": "xer"},
        sources=[{"document": "baseline.xer", "quote": "A10 14d"}],
    )
    verify_track03_contracts(step1)
    assert step1.status == "ok"
    assert step1.telemetry["latency_ms"] >= 0.0

    chain1 = handoff_payload(step1, target_specialist="simulate_schedule_risk", overrides={"iterations": 500})
    assert chain1["handoff_ready"] is True
    assert chain1["upstream_specialist"] == "import_project_schedule"
    assert chain1["payload"]["iterations"] == 500
    assert chain1["payload"]["tasks"] == [{"id": "A10", "duration_days": 14}]
    assert chain1["sources"] == [{"document": "baseline.xer", "quote": "A10 14d"}]

    step2 = simulate_schedule_risk(handoff=chain1)
    verify_track03_contracts(step2)
    assert step2.status == "unavailable"
    assert step2.sources == [{"document": "baseline.xer", "quote": "A10 14d"}]

    chain2 = handoff_payload(step2, target_specialist="create_adjudication_packet")
    assert chain2["handoff_ready"] is False
    assert chain2["needs_human"] is True

    step3 = create_adjudication_packet(handoff=chain2)
    verify_track03_contracts(step3)
    assert step3.specialist == "create_adjudication_packet"
    assert step3.sources == [{"document": "baseline.xer", "quote": "A10 14d"}]


def test_extended_specialists_registered_on_real_server_without_shadowing_release_tools():
    from pharos import server as S

    async def _run():
        tools = {t.name: t for t in await S.mcp.list_tools()}
        assert EXPECTED_TOOL_NAMES - {"ingest_jobsite_media"} <= tools.keys()
        # release implementations of the overlapping names are kept (typed output, release contract meta)
        assert tools["forecast_lead_time"].meta == {"pharos/contractVersion": "1.0"}
        assert "ingest_jobsite_media" not in tools  # still gated by the release media mode
        _, structured = await S.mcp.call_tool("create_adjudication_packet", {"payload": {"case": "x"}})
        verify_track03_contracts(structured)
        assert structured["needs_human"] is True and structured["telemetry"]["model_calls"] == 0

    asyncio.run(_run())


def test_authenticated_server_keeps_vetted_tool_surface():
    from pharos import server as S

    protected = S._make_mcp(protected=True)
    names = {t.name for t in asyncio.run(protected.list_tools())}
    assert len(names) == 18 and "evaluate_bid_tco_npv" not in names


def test_idempotency_header_bridges_into_recovery_brief_key():
    import json
    from pharos.server import _bridge_idempotency

    rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "recovery_brief", "arguments": {"case_id": "c1", "expected_version": 1, "documents": [{"role": "spec", "text": "x"}]}}}
    out = json.loads(_bridge_idempotency(json.dumps(rpc).encode(), "idem-001"))
    key = out["params"]["arguments"]["idempotency_key"]
    assert len(key) == 64
    rpc["params"]["arguments"]["documents"] = [{"role": "spec", "path": "a.txt"}]  # file paths are not replay-safe
    assert "idempotency_key" not in json.loads(_bridge_idempotency(json.dumps(rpc).encode(), "idem-001"))["params"]["arguments"]
