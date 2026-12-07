"""Authenticated HTTP tests with both a raw JSON-RPC client and the MCP Python client."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest

KEY_A = "a" * 43
KEY_B = "b" * 43
DOCS = [
    {"role": "spec", "name": "spec.txt", "text": "Transformer\nRated capacity: 1500 kVA\n"},
    {"role": "alternate", "name": "alternate.txt", "text": "Transformer\nRated capacity: 1250 kVA\n"},
]


@pytest.fixture
def protected_endpoint(tmp_path):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = {**os.environ, "PHAROS_MCP_STATE_DIR": str(tmp_path / "case-databases"),
           "PHAROS_MCP_BEARER_KEYS": json.dumps({"project-a": KEY_A, "project-b": KEY_B}),
           "PHAROS_MCP_ALLOWED_HOSTS": f"127.0.0.1:{port}"}
    url = f"http://127.0.0.1:{port}/mcp"
    process = subprocess.Popen(
        [sys.executable, "-m", "pharos.server", "--http", "--authenticated", "--port", str(port)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    try:
        for _ in range(100):
            if process.poll() is not None:
                pytest.fail(f"MCP process terminated: {process.stderr.read()}")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.04)
        else:
            pytest.fail("MCP process did not start.")
        yield url
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stderr.close()


def _post(url, **kwargs):
    with httpx.Client(trust_env=False) as client:
        return client.post(url, **kwargs)


def _headers(key):
    return {"Authorization": "Bearer " + key, "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-03-26"}


def _rpc(method, params=None, id=1):
    msg = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        msg["params"] = params
    return msg


def _invoke(url, key, arguments):
    response = _post(url, headers=_headers(key), json=_rpc("tools/call",
                         {"name": "check_submittal", "arguments": arguments}))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["result"]


def test_unauthenticated_and_bad_keys_are_rejected_before_rpc(protected_endpoint):
    bad = [[], [("Authorization", "Bearer invalid")], [
        ("Authorization", "Bearer " + KEY_A), ("Authorization", "Bearer " + KEY_B)
    ]]
    for headers in bad:
        response = _post(protected_endpoint, headers=headers, json=_rpc("tools/list"))
        assert response.status_code == 401
        assert response.headers["www-authenticate"].startswith("Bearer ")
        assert KEY_A not in response.text and KEY_B not in response.text
    response = _post(protected_endpoint, headers={**_headers(KEY_A), "Host": "unexpected.invalid"},
                          json=_rpc("tools/list"))
    assert response.status_code >= 400


def test_distinct_bearer_principals_never_share_a_case_id(protected_endpoint):
    case = {"case_id": "same-case"}
    assert not _invoke(protected_endpoint, KEY_A, {**case, "documents": DOCS}).get("isError")
    assert _invoke(protected_endpoint, KEY_B, case)["isError"]
    assert not _invoke(protected_endpoint, KEY_A, case).get("isError")
    blocked = _invoke(protected_endpoint, KEY_A, {**case, "documents": [
        {"role": "spec", "path": "samples/spec.txt"},
    ]})
    assert blocked["isError"]
    assert "server file paths are disabled" in blocked["content"][0]["text"]


def test_sdk_client_negotiates_and_concurrent_calls_stay_isolated(protected_endpoint):
    async def client_work(key, rating):
        async with httpx.AsyncClient(headers=_headers(key), timeout=10, trust_env=False) as http:
            async with streamable_http_client(protected_endpoint, http_client=http) as (r, w, session_id):
                async with ClientSession(r, w) as session:
                    handshake = await session.initialize()
                    assert handshake.serverInfo.name == "Pharos"
                    assert session_id() is None
                    listed = await session.list_tools()
                    assert len(listed.tools) == 14
                    by_name = {tool.name: tool for tool in listed.tools}
                    assert {t.meta.get("pharos/contractVersion") for t in listed.tools} == {"1.0"}
                    assert {"max_registry_age_days", "public_uk_awards"} <= set(
                        by_name["discover_vendors"].inputSchema["properties"])
                    assert {"require_original_documents", "original_documents", "check_uk_sanctions"} <= set(
                        by_name["prequalify_vendor"].inputSchema["properties"])
                    spec = {"role": "spec", "name": "spec.txt",
                            "text": f"Transformer\nRated capacity: {rating} kVA\n"}
                    save = await session.call_tool("check_submittal", {
                        "case_id": "parallel", "documents": [spec, DOCS[1]],
                    })
                    assert not save.isError
                    get = await session.call_tool("check_submittal", {"case_id": "parallel"})
                    assert not get.isError
                    result = json.loads(get.content[0].text)
                    value = next(item for item in result["requirements"] if item["field"] == "rated_kva")
                    assert float(value["requirement"]) == float(rating)

    async def run():
        await asyncio.gather(client_work(KEY_A, 1500), client_work(KEY_B, 2000))

    asyncio.run(run())


def test_uploaded_recovery_case_hands_off_across_existing_tools(protected_endpoint):
    import base64
    from pathlib import Path

    package = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "scope-tradeoff"
    manifest = json.loads((package / "manifest.json").read_text())
    docs = []
    for entry in manifest["documents"]:
        p = package / entry["path"]
        docs.append({"role": entry["role"], "name": p.name,
                     "content_base64": base64.b64encode(p.read_bytes()).decode("ascii")})

    def call(tool, args):
        response = _post(protected_endpoint, headers=_headers(KEY_A), json=_rpc("tools/call", {
            "name": tool, "arguments": args,
        }))
        assert response.status_code == 200
        reply = response.json()["result"]
        assert not reply.get("isError"), reply
        return json.loads(reply["content"][0]["text"])

    case = {"case_id": "synthetic-handoff"}
    decision = call("recovery_brief", {**case, "documents": docs, "recovery_target_weeks": 4})
    comparison = call("compare_substitution", case)
    consequences = call("screen_consequences", case)
    assert decision["case_id"] == comparison["case_id"] == consequences["case_id"] == case["case_id"]
    assert decision["options"] and comparison["summary"] and consequences["findings"]
    assert _invoke(protected_endpoint, KEY_B, case)["isError"]


def test_admission_timeout_does_not_start_or_repeat_case_work(tmp_path):
    import anyio

    from pharos.server import _principal_store, _require_case_identity
    from pharos.store import Store

    async def run():
        called = []
        slots = anyio.Semaphore(1)
        store = Store(str(tmp_path / "isolated.sqlite3"))
        ctx = _principal_store.set(store)
        try:
            def tool():
                assert _principal_store.get() is store
                called.append(True)
                return 9

            protected = _require_case_identity(tool, slots, admission_seconds=0.01)
            async with slots:
                with pytest.raises(RuntimeError, match="tool did not start"):
                    await protected()
                assert not called
            assert await protected() == 9
            assert called == [True]
        finally:
            _principal_store.reset(ctx)

    asyncio.run(run())
