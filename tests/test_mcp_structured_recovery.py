"""The core recovery workflow must be usable by schema-based MCP clients."""
import asyncio
import json
import os
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from pharos.mcp_startup import REQUEST_TIMEOUT, ready_stdio_session
from test_mcp_disaster_recovery import _server

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_TOOLS = {
    "compare_substitution": "fields",
    "screen_consequences": "findings",
    "find_alternatives": "candidates",
    "check_submittal": "requirements",
    "recovery_brief": "requirement_checks",
}


@asynccontextmanager
async def _stdio(database):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PHAROS_LLM_", "PHAROS_MODEL_"))}
    params = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"],
                                   cwd=ROOT, env={**env, "PHAROS_DB": str(database)})
    async with ready_stdio_session(params) as connection:
        yield connection


@asynccontextmanager
async def _http(state, token):
    with _server(state, token) as (_, operator):
        endpoint = str(operator.base_url.join("/mcp"))
        async with httpx.AsyncClient(headers=operator.headers, trust_env=False, timeout=REQUEST_TIMEOUT) as http:
            async with streamable_http_client(endpoint, http_client=http) as (read, write, _), ClientSession(
                read, write,
            ) as session:
                yield session, await session.initialize()


async def _catalogue(session, initialized):
    assert initialized.serverInfo.name == "Pharos"
    registry = {tool.name: tool for tool in (await session.list_tools()).tools}
    for name, output_field in DOCUMENT_TOOLS.items():
        schema = registry[name].outputSchema
        assert schema is not None, f"{name} does not advertise a structured output schema"
        assert output_field in schema.get("properties", {}), f"{name} does not publish its structured field {output_field}"
    return registry


async def _call(session, registry, name, arguments):
    result = await session.call_tool(name, arguments)
    assert not result.isError, result.content
    assert result.structuredContent is not None
    Draft202012Validator(registry[name].outputSchema).validate(result.structuredContent)
    assert json.loads(result.content[0].text) == result.structuredContent
    return result.structuredContent


@pytest.mark.parametrize("transport", ["stdio", "authenticated_http"])
def test_core_procurement_case_has_typed_outputs_on_both_transports(tmp_path, transport, monkeypatch):
    monkeypatch.delenv("PHAROS_LLM_PROVIDER", raising=False)
    token = secrets.token_urlsafe(36)

    def endpoint():
        if transport == "stdio":
            return _stdio(tmp_path / "stdio.sqlite3")
        return _http(tmp_path / "http-state", token)

    def offer(label, rating):
        return {"role": "alternate", "name": f"offer-{label}.txt", "revision": label,
                "text": f"Model: TX-{label}\nRated capacity: {rating} kVA\n"}

    case = "structured-recovery"
    create = {"case_id": case, "expected_version": 0, "idempotency_key": "create-structured-001",
              "documents": [{"role": "spec", "name": "requirements.txt",
                             "text": "Transformer\nRated power (ONAN): not less than 1,500 kVA\n"},
                            offer("A", 1250)]}
    revise = {"case_id": case, "expected_version": 1, "idempotency_key": "revise-structured-002",
              "revised_documents": [offer("B", 1500)]}

    async def run():
        async with endpoint() as (session, initialized):
            catalogue = await _catalogue(session, initialized)
            first = await _call(session, catalogue, "recovery_brief", create)
            assert first["version"] == 1
            assert first["requirement_checks"][0]["submittal_value"] == 1250
            assert first["requirement_checks"][0]["verdict"] == "deviates"
            result = await _call(session, catalogue, "recovery_brief", revise)
            assert result["version"] == 2 and result["diff"]["from_version"] == 1
            assert result["requirement_checks"][0]["submittal_value"] == 1500
            assert result["requirement_checks"][0]["verdict"] == "complies"
            assert result["requirement_checks"][0]["submittal_evidence"][0]["revision"] == "B"

        async with endpoint() as (session, initialized):
            catalogue = await _catalogue(session, initialized)
            assert await _call(session, catalogue, "recovery_brief", revise) == result
            reloaded = await _call(session, catalogue, "recovery_brief", {"case_id": case})
            assert reloaded["version"] == 2
            assert [row["version"] for row in reloaded["history"]] == [1, 2]
            assert reloaded["requirement_checks"] == result["requirement_checks"]
            submittal = await _call(session, catalogue, "check_submittal", {"case_id": case})
            assert submittal["requirements"] == result["requirement_checks"]
            comparison = await _call(session, catalogue, "compare_substitution", {"case_id": case})
            assert next(field for field in comparison["fields"] if field["field"] == "rated_kva")["alternate"]["value"] == 1500
            await _call(session, catalogue, "screen_consequences", {"case_id": case})
            await _call(session, catalogue, "find_alternatives", {"documents": [
                create["documents"][0], {"role": "library", "name": "catalogue.txt",
                                         "text": "Model: TX-C\nRated capacity: 1500 kVA\n"},
            ]})
            stale = await session.call_tool("recovery_brief", {**revise, "idempotency_key": "stale-structured-003",
                                                               "revised_documents": [offer("C", 1600)]})
            assert stale.isError and stale.structuredContent is None
            if transport == "authenticated_http":
                assert stale.meta["pharos/error"]["code"] == "CASE_VERSION_CONFLICT"
            final = await _call(session, catalogue, "recovery_brief", {"case_id": case})
            assert final["version"] == 2 and final["requirement_checks"] == result["requirement_checks"]

    asyncio.run(run())
