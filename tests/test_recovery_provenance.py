import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from pharos.provenance import recovery_lineage
from pharos.schemas import DecisionResult, Evidence, RequirementCheck


@pytest.fixture(scope="module")
def decision():
    # The MCP server is real; its store is temporary and all inputs are bundled.
    repo = Path.cwd()
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "pharos.server"],
        cwd=str(repo), env={**os.environ, "PHAROS_DB": ":memory:", "PHAROS_LLM": "off"},
    )

    async def run():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                reply = await session.call_tool("recovery_brief", {
                    "package_dir": "samples/buyer/target-tradeoff", "recovery_target_weeks": 2,
                })
                assert not reply.isError, reply.content
                return DecisionResult.model_validate_json(reply.content[0].text)

    return asyncio.run(run())


def test_real_recovery_graph_cli_matches_declared_sources_and_option_refs(tmp_path, decision):
    saved = tmp_path / "recovery.json"
    saved.write_text(decision.model_dump_json(), encoding="utf-8")
    output = subprocess.run([sys.executable, "-m", "pharos.provenance", str(saved)],
                            capture_output=True, text=True, check=True)
    graph = json.loads(output.stdout)
    nodes = {node["id"]: node for node in graph["nodes"]}
    assert len(nodes) == len(graph["nodes"])
    assert all(edge["from"] in nodes and edge["to"] in nodes for edge in graph["edges"])
    assert nodes[""]["inputs_hash"] == decision.inputs_hash
    assert nodes["/buyer_plan_id"]["status"] == "matched_option"
    assert nodes["/recommended_option_id"]["status"] == "not_reported"
    assert any(e["from"] == "/buyer_plan_id" and e["to"] == "/options/0" for e in graph["edges"])
    typed = nodes["/requirement_checks/0/requirement_evidence/0"]
    original = decision.requirement_checks[0].requirement_evidence[0]
    assert typed["status"] == "document_ref_matched"
    assert (typed["document"], typed["page"], typed["quote"], typed["sha256"]) == (
        original.document, original.page, original.quote, original.sha256,
    )
    assert any(e["from"] == typed["id"] and e["relation"] == "matches_document_reference" for e in graph["edges"])
    assert any(n["kind"] == "quote_reference" and n["status"] == "matched_option" for n in nodes.values())
    assert nodes["/options/0/handoff_week_best"]["citation_status"] == "no_typed_document_citation"
    assert "not proof of semantic support" in graph["limitations"][0]


def test_null_conflict_and_caller_input_are_never_marked_document_verified(decision):
    result = decision.model_copy(deep=True)
    source = result.requirement_checks[0].requirement_evidence[0]
    matches = source.model_dump()
    lookup = [
        Evidence.model_validate({**matches, "page": 999}),
        Evidence.model_validate({**matches, "document": "unrelated.pdf"}),
        Evidence.model_validate({**matches, "sha256": "0" * 64}),
        Evidence.model_validate({**matches, "role": "facts", "verified": True}),
        Evidence.model_validate({**matches, "verified": False}),
        Evidence.model_validate({**matches, "quote": " "}),
    ]
    result.requirement_checks = [RequirementCheck(
        field="fixture", label="Test case", requirement=7, basis="unknown", verdict="missing",
        requirement_evidence=lookup,
    )]
    result.options[0]["quote_intake_evidence"] = {"forged_pointer": matches}
    nodes_and_edges = recovery_lineage(result)
    nodes = {n["id"]: n for n in nodes_and_edges["nodes"]}
    assert nodes["/requirement_checks/0/submittal_value"]["status"] == "missing_value"
    assert nodes["/requirement_checks/0/submittal_value"]["citation_status"] == "uncited"
    supplied = [n for n in nodes.values() if n["id"].startswith("/requirement_checks/0/requirement_evidence/")]
    assert [n["status"] for n in supplied] == [
        "page_out_of_bounds", "document_metadata_mismatch", "document_not_listed",
        "caller_assertion", "unverified_document_quote", "invalid_locator",
    ]
    assert supplied[3]["reported_local_verification"] is False
    assert not any(e["from"] == supplied[3]["id"] for e in nodes_and_edges["edges"])
    assert nodes["/options/0/quote_intake_evidence"]["status"] == "unverified_payload_not_traversed"
    assert "forged_pointer" not in json.dumps(nodes_and_edges)


def test_duplicate_option_id_and_unreadable_document_are_not_assumed(decision):
    result = decision.model_copy(deep=True)
    primary = result.options[0]
    result.options += [dict(primary)]
    evidence = result.requirement_checks[0].requirement_evidence[0]
    doc = next(doc for doc in result.documents if doc.sha256 == evidence.sha256)
    doc.unreadable_pages.append(evidence.page)
    graph = recovery_lineage(result)
    statuses = {node["id"]: node.get("status") for node in graph["nodes"]}
    assert statuses["/buyer_plan_id"] == "ambiguous_option"
    assert not any(edge["from"] == "/buyer_plan_id" for edge in graph["edges"])
    assert statuses["/requirement_checks/0/requirement_evidence/0"] == "unreadable_page"


def test_invalid_cli_input_fails_closed_without_echoing_bid_content(tmp_path):
    saved = tmp_path / "invalid.json"
    saved.write_text('{"inputs_hash":{"confidential_note":"do-not-reprint"}}', encoding="utf-8")
    output = subprocess.run([sys.executable, "-m", "pharos.provenance", str(saved)],
                            capture_output=True, text=True, check=False)
    assert output.returncode == 2 and not output.stdout
    assert "not a valid Pharos recovery result" in output.stderr
    assert "do-not-reprint" not in output.stderr
