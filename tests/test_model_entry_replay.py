"""Differential document review safety across local entry points."""
import asyncio
import hashlib
import json
import os
import shutil
from pathlib import Path

from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session
from pharos import api, core, llm_extract, public_catalog, server, store
from pharos.schemas import CaseInput
from pharos.telemetry import record_provider_usage

ROOT = Path(api.__file__).resolve().parent.parent
LEAD = "Standard dispatch interval: 31 weeks."
HEAT = "Total thermal dissipation: 13000 W."
IMPEDANCE = "Combined resistance and reactance: 5 pct."
TEST_CASE = "route-proof"
DOC_TOOLS = {
    "compare_substitution": "compare",
    "screen_consequences": "screen",
    "recovery_brief": "decide",
    "check_submittal": "check-submittal",
    "find_alternatives": "find-alternatives",
}


def _canonical(obj, where=()):
    if isinstance(obj, list):
        return [_canonical(v, (*where, i)) for i, v in enumerate(obj)]
    if not isinstance(obj, dict):
        return obj
    ans = {}
    for key, item in obj.items():
        if key == "meta" and isinstance(item, dict) and "latency_ms" in item and "guardrail_log" in item:
            continue
        if key == "inputs_hash" and "version" in obj and "answer" in obj and ("case_id" in obj or "created" in obj):
            # The decision cache specifically keys on verified review metadata.
            assert isinstance(item, str) and len(item) == 64
            continue
        if key == "review_candidate" and where and where[-1] == "detail":
            assert item["source_type"] == "model" and item["status"] == "needs_review"
            assert item["evidence"]["verified"]
            continue
        if key == "notes" and isinstance(item, list):
            item = [s for s in item if not (isinstance(s, str) and s.startswith("Model review lead, verify the rating"))]
        ans[key] = _canonical(item, (*where, key))
    if "detail" in ans and ans["detail"] == {} and "field" in obj and "status" in obj:
        ans["detail"] = None
    return ans


def _digest(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class Provider:
    selective_review_routing = True

    def __init__(self, mode):
        self.mode, self.calls, self.proposals = mode, 0, 0

    def complete(self, _system, prompt):
        self.calls += 1
        if self.mode == "unavailable":
            raise ConnectionError("Injected local model provider outage")
        proposed = {}
        for field, quote, value, unit in (
            ("lead_time_weeks", LEAD, 31, "weeks"),
            ("heat_loss_kw", HEAT, 13000, "W"),
            ("impedance_pct", IMPEDANCE, 5, "%"),
        ):
            if f"- {field}:" in prompt and quote in prompt:
                if self.mode == "wrong_value":
                    value = 1
                if self.mode == "invented_quote":
                    quote += " This clause was not supplied."
                if self.mode == "wrong_page":
                    proposed[field] = {"value": value, "unit": unit, "page": 999, "quote": quote}
                else:
                    proposed[field] = {"value": value, "unit": unit, "page": 1, "quote": quote}
        self.proposals += len(proposed)
        record_provider_usage("local", "injected-replay", {"total_tokens": 0, "cost_usd": 0.0})
        return json.dumps(proposed)


def _inputs(documents, library, only_library):
    if only_library:
        return [row for row in documents if row["role"] == "spec"] + [library]
    return documents


def _snapshot(sandbox):
    package = sandbox / "buyer" / "target-tradeoff"
    source = ROOT / "samples" / "buyer" / "target-tradeoff"
    shutil.copytree(source, package)
    alternate = package / "alternate.txt"
    text = alternate.read_text(encoding="utf-8").replace("Lead time: 30 weeks ARO", LEAD).replace("Total losses: 12.0 kW", HEAT)
    text = text.replace("Impedance (%Z) at 75 C: 5.00 %", IMPEDANCE)
    alternate.write_text(text, encoding="utf-8", newline=chr(10))
    spec = package / "spec.txt"
    spec.write_text(spec.read_text(encoding="utf-8") + "\n" + HEAT + "\n", encoding="utf-8", newline="\n")
    (package / "revised.txt").write_text(text.replace("Revision: A", "Revision: B"), encoding="utf-8", newline=chr(10))
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    manifest["revisions"] = [{"label": "B", "documents": [{"role": "alternate", "path": "revised.txt", "revision": "B"}]}]
    (package / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8", newline=chr(10))
    documents = [{"role": row["role"], "name": row["path"], "text": (package / row["path"]).read_text(encoding="utf-8")}
                 for row in manifest["documents"]]
    library = {"role": "library", "name": "listing.txt", "text": text}
    complete = [{"role": d["role"], "name": d["name"],
                 "text": d["text"].replace(LEAD, "Lead time: 30 weeks ARO") if d["role"] == "alternate" else d["text"]}
                for d in documents]
    return package, documents, library, complete


def _body(response):
    assert response.status_code == 200, (response.status_code, response.text)
    return response.json()


def _mcp_payload(mcp, tool, args):
    raw = asyncio.run(mcp.call_tool(tool, args))
    if isinstance(raw, tuple):
        return raw[1]
    if isinstance(raw, dict):
        return raw
    return json.loads(raw[0].text)


async def _mcp_wire(tool, args):
    async with create_connected_server_and_client_session(server.mcp) as client:
        await client.initialize()
        raw = await client.call_tool(tool, args)
        assert not raw.isError, raw.content
        return raw.structuredContent or json.loads(raw.content[0].text)


def _protected_tool(http, tool, args, headers):
    response = _body(http.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args},
    }))
    assert "error" not in response, response
    raw = response["result"]
    assert not raw.get("isError"), raw
    return raw.get("structuredContent") or json.loads(raw["content"][0]["text"])


def _record(result, action, name, provider, observed):
    start = (provider.calls if provider else 0, len(observed), provider.proposals if provider else 0)
    output = action()
    result[name] = {"output": output, "calls": (provider.calls if provider else 0) - start[0],
                    "review_leads": observed[start[1]:],
                    "proposals": (provider.proposals if provider else 0) - start[2]}


def _replay(mode, package, documents, library, complete, monkeypatch):
    provider = None if mode == "disabled" else Provider(mode)
    st = store.Store(":memory:")
    monkeypatch.setattr(core, "_DEFAULT_STORE", st)
    monkeypatch.setattr(llm_extract, "client_from_env", lambda: provider)
    real_augment = llm_extract.augment
    observed = []

    def observe(doc, fields, client):
        notes = real_augment(doc, fields, client)
        for f in fields.values():
            if (candidate := (f.detail or {}).get("review_candidate")) is not None:
                assert f.status in {"not_stated", "could_not_read"} and f.value is None
                assert candidate["status"] == "needs_review" and candidate["evidence"]["verified"]
                observed.append((doc.role, f.field, candidate["value"]))
        return notes

    result = {}
    with monkeypatch.context() as scoped:
        scoped.setattr(llm_extract, "augment", observe)
        with TestClient(api.app) as http:
            for slug in DOC_TOOLS.values():
                data = {"case_id": f"post-{slug}", "documents": _inputs(documents, library, slug == "find-alternatives")}
                _record(result, lambda slug=slug, data=data: _body(http.post(f"/api/tools/{slug}", json=data)),
                        f"POST /api/tools/{slug}", provider, observed)
            populated = {"case_id": "populated-schedule", "documents": complete, "recovery_target_weeks": 2}
            _record(result, lambda: _body(http.post("/api/tools/decide", json=populated)),
                    "POST /api/tools/decide documented schedule", provider, observed)
            result_plan = result["POST /api/tools/decide documented schedule"]["output"]
            assert result_plan["baseline_plan"] and result_plan["best_schedule_plan"]
            assert result_plan["best_schedule_plan"]["handoff_week_best"] is not None
            assert result_plan["best_schedule_plan"]["line_actions"]
            assert result_plan["options"] and result_plan["ranking"]
            compare = result["POST /api/tools/compare"]["output"]
            row = next(r["alternate"] for r in compare["fields"] if r["field"] == "heaviest_transport_weight_kg")
            assert row["status"] == "documented" and row["value"] == 3000.0
            lead_row = next(r["alternate"] for r in compare["fields"] if r["field"] == "lead_time_weeks")
            assert lead_row["status"] == "not_stated" and lead_row["value"] is None
            handoff = {"section_kg": {"value": row["value"], "source": row["evidence"][0]["quote"]},
                       "limit_kg": {"value": 6000, "source": "Fixture lift certificates"},
                       "additional_load_kg": {"value": 300, "source": "Fixture rigging log"}}
            _record(result, lambda: _body(http.post("/api/tools/check-elevator-load", json=handoff)),
                    "HTTP compare → calculator lift handoff", provider, observed)
            assert result["HTTP compare → calculator lift handoff"]["output"]["status"] == "within_weight_limit"
            sample = "buyer/target-tradeoff"
            _record(result, lambda: _body(http.post("/api/cases/from-sample", data={"sample_id": sample, "case_id": TEST_CASE})),
                    "POST /api/cases/from-sample", provider, observed)
            _record(result, lambda: _body(http.post(f"/api/cases/{TEST_CASE}/apply-sample-revision",
                                                  data={"sample_id": sample, "label": "B"})),
                    "POST /api/cases/{id}/apply-sample-revision", provider, observed)
            for tail in ("/compare", "/screen", "", "/clarifications", "/versions/2"):
                _record(result, lambda tail=tail: _body(http.get(f"/api/cases/{TEST_CASE}{tail}")),
                        f"GET /api/cases/{{id}}{tail} retained", provider, observed)
            upload_docs = [("files", (d["name"], d["text"])) for d in documents]
            _record(result, lambda: _body(http.post("/api/upload", files=upload_docs,
                                                  data={"case_id": "uploaded", "roles": ",".join(d["role"] for d in documents)})),
                    "POST /api/upload", provider, observed)
            _record(result, lambda: _body(http.post("/api/cases/uploaded/revise", files={"file": ("revised.txt", (package / "revised.txt").read_text(encoding="utf-8"))},
                                                   data={"role": "alternate", "revision": "B"})),
                    "POST /api/cases/{id}/revise", provider, observed)
            with monkeypatch.context() as demo:
                demo.setenv("PHAROS_DEMO_REHYDRATE", "1")
                sha = hashlib.sha256(documents[2]["text"].encode()).hexdigest()
                for i, tail in enumerate(("", "/clarifications", "/versions/1", "/compare", "/screen", f"/page?sha={sha}&page=1")):
                    _record(result, lambda i=i, tail=tail: _body(http.get(f"/api/cases/ui-target-tradeoff-demo{i}{tail}")),
                            "GET demo rehydration " + tail.split("?")[0], provider, observed)
                _record(result, lambda: _body(http.post("/api/cases/ui-target-tradeoff-clarify/clarifications",
                                                      json={"party":"Vendor","question":"Request confirmation","sent":False})),
                        "POST clarification demo rehydration", provider, observed)
        for tool in DOC_TOOLS:
            args = {"case_id": f"mcp-{tool}", "documents": _inputs(documents, library, tool == "find_alternatives")}
            _record(result, lambda tool=tool, args=args: _mcp_payload(server.mcp, tool, args), f"Registered MCP {tool}", provider, observed)
            args["case_id"] = f"wire-{tool}"
            _record(result, lambda tool=tool, args=args: asyncio.run(_mcp_wire(tool, args)), f"MCP in-memory ClientSession {tool}", provider, observed)
        bearer = "a" * 43  # inert fixture only
        headers = {"Authorization": f"Bearer {bearer}", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": "2025-03-26"}
        protected = server.authenticated_http_app({"project-a": bearer}, package.parent.parent / f"protect-{mode}", allowed_hosts=["testserver"])
        with TestClient(protected) as http:
            for tool in DOC_TOOLS:
                args = {"case_id": f"protected-{tool}", "documents": _inputs(documents, library, tool == "find_alternatives")}
                _record(result, lambda tool=tool, args=args: _protected_tool(http, tool, args, headers),
                        f"Protected MCP ASGI HTTP JSON-RPC {tool}", provider, observed)
        for name, fn in (("compare_substitution", core.compare_substitution), ("screen_consequences", core.screen_consequences),
                         ("decide_and_ask", core.decide_and_ask), ("check_submittal", core.check_submittal),
                         ("find_alternatives", core.find_alternatives)):
            inp = CaseInput(case_id=f"core-{name}", documents=_inputs(documents, library, name == "find_alternatives"))
            _record(result, lambda fn=fn, inp=inp: fn(inp, st).model_dump(mode="json"), f"Local core {name}", provider, observed)
        spec = package / "spec.txt"
        sheet = package / "alternate.txt"
        _record(result, lambda: public_catalog.screen_listings({"products": [{"model": "TX-Alternate"}]}, spec, [sheet]),
                "Local catalogue datasheet handoff", provider, observed)
        def cli():
            target = package.parent.parent / f"catalogue-{mode}.json"
            with monkeypatch.context() as local_only:
                local_only.setattr(public_catalog, "discover", lambda *_a, **_kw: {"products": [{"model": "TX-Alternate"}]})
                code = public_catalog.main(["transformer", "--buyer-spec", str(spec), "--datasheet", str(sheet),
                                            "--output", str(target)])
            assert code == 0
            return json.loads(target.read_text())

        _record(result, cli, "Offline catalogue CLI with injected discovery", provider, observed)
    return result


def test_document_review_never_changes_authoritative_entry_results(tmp_path, monkeypatch):
    package, documents, library, complete = _snapshot(tmp_path)
    monkeypatch.setattr(api, "SAMPLES", tmp_path)
    monkeypatch.setattr(store, "_now", lambda: "2030-01-01T00:00:00+00:00")
    monkeypatch.delenv("PHAROS_DEMO_REHYDRATE", raising=False)
    monkeypatch.delenv("PHAROS_API_TOKEN_DIGESTS", raising=False)
    baseline = _replay("disabled", package, documents, library, complete, monkeypatch)
    assert all(not r["calls"] and not r["review_leads"] for r in baseline.values())
    variants = {name: _replay(name, package, documents, library, complete, monkeypatch)
                for name in ("verified", "wrong_value", "wrong_page", "invented_quote", "unavailable")}
    assert any(r["review_leads"] for r in variants["verified"].values())
    assert all(results.keys() == baseline.keys() for results in variants.values())
    digest_rows = {}
    for route, before in baseline.items():
        canon = _canonical(before["output"])
        digest_rows[route] = {"authoritative_sha256": _digest(canon), "scenarios": {}}
        for variant, results in variants.items():
            after = results[route]
            assert _digest(_canonical(after["output"])) == digest_rows[route]["authoritative_sha256"], (route, variant)
            nominal = variants["verified"][route]
            assert after["calls"] == nominal["calls"], (route, variant)
            if variant != "verified":
                assert not after["review_leads"], (route, variant)
            if variant != "unavailable":
                assert after["proposals"] == nominal["proposals"], (route, variant)
            digest_rows[route]["scenarios"][variant] = {
                "provider_calls": after["calls"], "injected_non_null_proposals": after["proposals"],
                "review_leads": after["review_leads"],
            }
    report = {"scope":"Synthetic differential replay; no remote inference or deployment", "routes":digest_rows}
    if target := os.environ.get("PHAROS_MODEL_ENTRY_REPLAY_REPORT"):
        Path(target).write_text(json.dumps(report, indent=2) + "\n")
