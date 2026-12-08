"""Exercise the exact typed release call surface, including a protected HTTP round trip."""
import asyncio

import httpx

from pharos.mcp_startup import REQUEST_TIMEOUT
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from eval.kaya_rc_mcp import BASELINE_TOOLS, ROOT, SessionReport, extensions, run_suite
from test_mcp_authenticated_http import KEY_A, _headers, protected_endpoint  # noqa: F401


NEW_TOOLS = {"forecast_lead_time", "import_project_schedule", "simulate_schedule_risk", "link_procurement_records"}
LOCAL_TOOLS = {"discover_public_vendors", "track_site_video", "ingest_site_media", "ingest_jobsite_media"}


def test_actual_stdio_release_surface_and_source_handoffs():
    report = asyncio.run(run_suite(ROOT, strict_registry=True, local_media=True,
                                   require_tools=NEW_TOOLS | LOCAL_TOOLS))
    assert report["passed"], report
    assert set(report["tools_listed"]) == BASELINE_TOOLS | NEW_TOOLS | LOCAL_TOOLS
    assert report["summary"]["fixture_claims_checked"] >= 17
    assert report["summary"]["fixture_claims_supported"] == report["summary"]["fixture_claims_checked"]
    assert report["summary"]["model_api_usd_on_reported_calls"] == 0
    assert any(r["case"] == "novel.stage_to_delivery_risk" and r["passed"] for r in report["calls"])
    assert any(r["case"] == "novel.conflicting_quote_abstains" and r["passed"] for r in report["calls"])


def test_actual_authenticated_release_extensions(protected_endpoint):  # noqa: F811
    async def verify():
        async with httpx.AsyncClient(headers=_headers(KEY_A), timeout=REQUEST_TIMEOUT, trust_env=False) as http:
            async with streamable_http_client(protected_endpoint, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as client:
                    assert (await client.initialize()).serverInfo.name == "Pharos"
                    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                    assert NEW_TOOLS <= tools.keys()
                    suite = SessionReport(client, tools, [])
                    await extensions(suite, ROOT, False)
                    assert suite.rows and all(row["passed"] for row in suite.rows), suite.rows
                    assert set(row["tool"] for row in suite.rows) >= NEW_TOOLS
                    roles = [{"role": "alternate", "text": "Transformer\nRated capacity: 1720 kVA"},
                             {"role": "alternate", "text": "Transformer\nRated capacity: 1940 kVA"}]
                    for order in (roles, list(reversed(roles))):
                        rejected = await client.call_tool("check_submittal", {
                            "case_id": "synthetic-conflicting-current-submittal", "documents": [
                                {"role": "spec", "text": "Transformer\nRated power (ONAN): not less than 1730 kVA"},
                                *order,
                            ],
                        })
                        assert rejected.isError and rejected.structuredContent is None
                        error = rejected.meta["pharos/error"]
                        assert error["code"] == "AMBIGUOUS_DOCUMENT_ROLE"
                        assert error["action"] and not error["safeToRetryWithoutRechecking"]

    asyncio.run(verify())


def test_rest_duplicate_role_abstains_without_overwriting_current_case():
    from fastapi.testclient import TestClient
    from pharos.api import app

    docs = [
        {"role": "spec", "name": "riverway-spec.txt", "text": "Transformer\nRated power (ONAN): not less than 1730 kVA\n"},
        {"role": "alternate", "name": "riverway-A.txt", "text": "Transformer\nRated capacity: 1720 kVA\n"},
        {"role": "alternate", "name": "riverway-B.txt", "text": "Transformer\nRated capacity: 1940 kVA\n"},
    ]
    route = "/api/tools/check-submittal"
    case_id = "synthetic-duplicate-role-rest"
    with TestClient(app) as client:
        def call(**kwargs):
            return client.post(route, json={"case_id": case_id, **kwargs})

        def ratings(result):
            assert result.status_code == 200, result.text
            return next(row for row in result.json()["requirements"] if row["field"] == "rated_kva")

        baseline = ratings(call(documents=docs[:2]))
        assert baseline["verdict"] == "deviates"
        for batch_key in ("documents", "revised_documents"):
            for order in (docs[1:], docs[:0:-1]):
                ambiguous = call(**{batch_key: order})
                assert ambiguous.status_code == 400
                assert "singleton roles" in ambiguous.json()["detail"]
                assert ratings(call()) == baseline, "Ambiguous update modified the active source."
        updated = ratings(call(revised_documents=[docs[2]]))
        assert updated["verdict"] == "complies"
        assert updated["submittal_evidence"][0]["document"] == docs[2]["name"]
