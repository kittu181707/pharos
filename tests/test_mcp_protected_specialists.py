import hashlib
import json
import socket
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from starlette.testclient import TestClient

from examples.mcp_verify import extended_business_outcome, extended_cases
from pharos import llm_extract
from pharos.eval_suite import _tool_samples
from pharos.server import authenticated_http_app


def test_authenticated_specialist_contracts_and_permissions_without_egress(tmp_path, monkeypatch):
    def unexpected_network(*args, **kwargs):
        pytest.fail("The protected specialist profile attempted to use the network or a model.")

    monkeypatch.setattr(socket, "create_connection", unexpected_network)
    monkeypatch.setattr(socket, "getaddrinfo", unexpected_network)
    monkeypatch.setattr(llm_extract, "client_from_env", unexpected_network)
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "disabled")
    monkeypatch.delenv("PHAROS_OFFLINE", raising=False)
    key_a, key_b = "a" * 43, "b" * 43
    business_cases = extended_cases()
    extra = {"discover_public_vendors", "discover_vendors", "prequalify_vendor", "ingest_site_media", "check_submittal"}
    buyer_grant = set(business_cases) | extra
    app = authenticated_http_app(
        {"buyer": key_a, "reader": key_b}, tmp_path / "state", specialist_profile=True,
        tool_permissions={"buyer": sorted(buyer_grant), "reader": ["ingest_site_media"]},
    )
    samples = _tool_samples()
    with TestClient(app, base_url="http://127.0.0.1:8808") as client:
        def rpc(method, params=None, key=key_a):
            response = client.post("/mcp", headers={
                "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {key}",
            }, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
            assert response.status_code == 200, response.text
            return response.json()["result"]

        def invoke(name, arguments, key=key_a):
            return rpc("tools/call", {"name": name, "arguments": arguments}, key)

        buyer_tools = {tool["name"]: tool for tool in rpc("tools/list")["tools"]}
        assert buyer_tools.keys() == buyer_grant
        assert {tool["name"] for tool in rpc("tools/list", key=key_b)["tools"]} == {"ingest_site_media"}
        for name, arguments in business_cases.items():
            definition = buyer_tools[name]
            assert definition["_meta"]["pharos/permission"] == name
            assert definition["_meta"]["pharos/network"] == "offline"
            assert definition["inputSchema"]["properties"]["payload"]["$ref"]
            reply = invoke(name, arguments)
            assert not reply["isError"], reply
            result = reply["structuredContent"]
            Draft202012Validator(definition["outputSchema"]).validate(result)
            extended_business_outcome(name, result)

        assert invoke("evaluate_bid_tco_npv", {"payload": {"tco_bids": "bad"}})["_meta"]["pharos/error"]["code"] == "INVALID_ARGUMENTS"
        name = "evaluate_bid_tco_npv"
        assert invoke(name, business_cases[name], key_b)["_meta"]["pharos/error"]["code"] == "TOOL_NOT_PERMITTED"
        assert invoke("track_site_video", {"path": "clip.mp4"})["_meta"]["pharos/error"]["code"] == "UNKNOWN_TOOL"
        assert invoke("ingest_jobsite_media", {})["_meta"]["pharos/error"]["code"] == "UNKNOWN_TOOL"
        result = invoke("ingest_site_media", samples["ingest_site_media"], key_b)["structuredContent"]
        assert result["facts"] or result["blockers"]

        name = "discover_public_vendors"
        offline = invoke(name, {"request": {"category": "transformer"}})["structuredContent"]
        assert offline["status"] == "unavailable_offline" and not offline["candidates"]
        assert invoke(name, {"request": {"category": "transformer", "snapshot_path": "recording.json"}})[
            "_meta"]["pharos/error"]["code"] == "INVALID_ARGUMENTS"
        fixture = Path(__file__).parent / "fixtures/public_vendor/wikidata_transformer.json"
        snapshot = json.loads(fixture.read_text(encoding="utf-8"))
        body = json.dumps(snapshot["response"], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        snapshot["sha256"] = hashlib.sha256(body).hexdigest()
        recorded = invoke(name, {"request": {"category": "transformer", "snapshot": snapshot}})["structuredContent"]
        assert recorded["status"] == "candidates_found" and recorded["candidates"][0]["sources"]

        name = "discover_vendors"
        registry = samples[name]
        assert invoke(name, registry)["structuredContent"]["candidates"]
        awards = {"from_date": "2025-01-01", "to_date": "2025-01-15"}
        assert invoke(name, {**registry, "public_uk_awards": awards})["_meta"]["pharos/error"]["code"] == "UNAVAILABLE_OFFLINE"
        name = "prequalify_vendor"
        packet = {**samples[name], "check_uk_sanctions": False}
        assert invoke(name, packet)["structuredContent"]["criteria"]
        assert invoke(name, {**packet, "check_uk_sanctions": True})["_meta"]["pharos/error"]["code"] == "UNAVAILABLE_OFFLINE"
        docs = [{"role": "spec", "name": "spec.txt", "text": "Transformer rated power: 1000 kVA."},
                {"role": "alternate", "name": "offer.txt", "text": "Transformer rated power: 1000 kVA."}]
        assert invoke("check_submittal", {"documents": docs})["structuredContent"]["requirements"]


def test_native_profile_registration_requires_opt_in_and_known_permission(tmp_path, monkeypatch):
    tokens = {"buyer": "a" * 43}
    grants = {"buyer": ["ingest_jobsite_media"]}
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "disabled")
    with pytest.raises(ValueError, match="available on the selected profile"):
        authenticated_http_app(tokens, tmp_path / "state", specialist_profile=True, tool_permissions=grants)
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "private")
    app = authenticated_http_app(tokens, tmp_path / "state", specialist_profile=True, tool_permissions=grants)
    with TestClient(app, base_url="http://127.0.0.1:8808") as client:
        headers = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer " + tokens["buyer"]}
        reply = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tool, = reply.json()["result"]["tools"]
        assert tool["name"] == "ingest_jobsite_media" and tool["outputSchema"]
