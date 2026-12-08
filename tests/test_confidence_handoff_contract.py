"""Every specialist answer carries a confidence score and hands the decision to a person when unsure.

Tools are enumerated from the live server for every exported profile (nothing is a hard-coded tool list), each
is called with a valid fixture and with a thin or ambiguous input, and the shared envelope is checked:

* ``confidence`` is a number in [0, 1], or null with a non-empty ``confidence_basis``;
* ``review`` is present with ``required`` (bool), ``reason`` and ``owner``;
* ``review.required`` is true for the thin call and for every error;
* a score of 0.9 or more never appears together with a hold, abstention, missing, unreadable, conflicting
  or unsourced-input outcome, including nested award and requirement rows.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import importlib.util
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from pharos import server as S
from pharos.eval_suite import _tool_samples
from pharos.review import HARD_TRIGGERS, HIGH_CONFIDENCE, REVIEW_CONFIDENCE_THRESHOLD
from pharos.store import Store

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("export_tool_registry", ROOT / "scripts" / "export_tool_registry.py")
_registry = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_registry)
PROFILES: dict[str, tuple[dict, str, str]] = _registry.PROFILES

SPEC = {"role": "spec", "name": "spec.txt", "text": "Rated capacity: 2,500 kVA\nPrimary voltage: 13.8 kV\n"}
VAGUE = {"role": "alternate", "name": "alt.txt", "text": "Please see attached brochure for details."}
HOLD_OUTCOMES = {
    "status": {"needs_data", "needs_human", "needs_review", "needs_dates", "needs_approval_date", "needs_order_date",
               "unavailable", "unavailable_offline", "error", "none_found", "no_award_until_resolved",
               "insufficient_comparable_history", "unsupported_or_invalid"},
    "verdict": {"missing", "unreadable", "conflicting", "needs_review"},
    "decision": {"no_award_until_resolved"},
}


def _fixtures() -> dict[str, tuple[dict, dict]]:
    """(valid, thin) arguments by tool name."""
    valid = copy.deepcopy(_tool_samples())
    bids = valid["level_bids"]["request"]
    png = base64.b64encode(b"not a real photograph, only bytes to exercise the path").decode()
    media = {"media": {"kind": "photo", "filename": "plate.png", "content_base64": png}}
    thin = {
        "compare_substitution": {"documents": [SPEC, VAGUE]},
        "screen_consequences": {"documents": [SPEC, VAGUE]},
        "check_submittal": {"documents": [SPEC, VAGUE]},
        "recovery_brief": {"documents": [SPEC, VAGUE], "recovery_target_weeks": 2},
        "find_alternatives": {"documents": [SPEC, {"role": "library", "name": "l.csv",
                                                    "text": "manufacturer,model,rated_kva\nAlpha,A1,500\n"}]},
        "check_elevator_load": {**valid["check_elevator_load"], "additional_load_kg": None},
        "estimate_arrival": {"quoted_production_weeks": {"minimum": 6, "maximum": 8, "source": "quote"},
                             "transit_weeks": {"value": 2, "source": "freight"}},
        "assess_delivery_risk": {"po_lines": [{"line_id": "X", "baseline": {"week": 14, "source": "order"}}],
                                 "post_handoff_weeks": 2},
        "assess_stage_path": {"stages": [{"id": "a", "duration": {"value": 2, "source": "plan"}, "depends_on": ["zzz"]}]},
        "level_recovery_quote": {"requirements": [{"id": "r", "item": "Rigging", "source": "spec"}], "offers": []},
        "level_bids": {"request": {**bids, "bids": bids["bids"][:1]}},
        "preview_expedite": {"request": {"text": "We can expedite for a premium.", "source": "email", "line_id": "X"}},
        "discover_vendors": {"category": "transformer"},
        "prequalify_vendor": {"packet": {"legal_name": "Acme"}, "requirements": {}},
        "forecast_lead_time": {"request": {"family": "UPS", "region": "south", "supplier": "demo",
                                           "as_of": "2026-10-01", "history": []}},
        "import_project_schedule": {"request": {"filename": "x.xml", "content_base64": "bm90IGEgc2NoZWR1bGU=",
                                                "reviewed_calendar": {"weekdays": [0, 1, 2, 3, 4]},
                                                "calendar_source": "policy"}},
        "simulate_schedule_risk": {"request": {"tasks": [{"task_id": "a", "duration_weeks": 3, "source": "row"}],
                                               "n_simulations": 8}},
        "link_procurement_records": {"request": {"scope": "x", "records": [
            {"record_id": "1", "system": "ERP", "source": "row", "equipment_tag": "A"}]}},
        "discover_public_vendors": {"request": {"category": "transformer", "offline": True}},
        "ingest_site_media": {"request": {"transcripts": [{"file": "s.txt", "text": "We looked around the room."}]}},
        "ingest_jobsite_media": media,
        "track_site_video": {"path": "../outside.mp4"},
        "evaluate_bid_tco_npv": {"payload": {"tco_bids": [{"vendor": "A", "capex_price": "1", "currency": "USD"}]}},
        "check_standards_and_multilingual": {"payload": {"documents": [
            {"role": "spec", "name": "s.txt", "text": "Provide a transformer."}]}},
        "trace_decision_provenance": {"payload": {"decision": {"case_id": "d", "recommendation": "switch"}}},
        "create_adjudication_packet": {"payload": {"case_id": "d", "target_role": "planner", "decision_payload": {}}},
    }
    valid["ingest_jobsite_media"] = media
    valid["track_site_video"] = {"path": "clip.mp4"}
    return {name: (valid[name], thin[name]) for name in sorted(set(valid) | set(thin))}


FIXTURES = _fixtures()


async def _call(server, name: str, args: dict) -> tuple[str, dict]:
    """Return ("result", structured output) or ("error", the error's review payload)."""
    try:
        outcome = await server.call_tool(name, args)
    except ToolError as exc:
        text = str(exc)
        start = text.find('{"error"')
        assert start >= 0, f"{name}: error without a structured payload: {text[:200]}"
        return "error", json.loads(text[start:])["error"]
    if getattr(outcome, "isError", False):
        meta = (getattr(outcome, "meta", None) or getattr(outcome, "_meta", None) or {})
        return "error", {**meta["pharos/error"], "review": meta["pharos/review"]}
    return "result", (outcome[1] if isinstance(outcome, tuple) else outcome)


def _walk(value: Any, path: str = "$"):
    if isinstance(value, dict):
        yield path, value
        for key, item in value.items():
            yield from _walk(item, f"{path}.{key}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from _walk(item, f"{path}[{i}]")


def check_envelope(name: str, out: dict, *, where: str) -> None:
    assert "confidence" in out, f"{where} {name}: no top-level confidence"
    confidence = out["confidence"]
    if confidence is None:
        assert out.get("confidence_basis"), f"{where} {name}: null confidence needs a confidence_basis"
    else:
        assert isinstance(confidence, (int, float)) and not isinstance(confidence, bool), (where, name, confidence)
        assert 0 <= confidence <= 1, f"{where} {name}: confidence {confidence} outside [0, 1]"
    review = out.get("review")
    assert isinstance(review, dict), f"{where} {name}: no review block"
    assert isinstance(review["required"], bool) and review["reason"] and review["owner"], (where, name, review)
    needs = out.get("needs_human")
    if needs is True or (isinstance(needs, list) and needs):
        assert review["required"], f"{where} {name}: needs_human is set but review.required is false"
    if confidence is not None and confidence < REVIEW_CONFIDENCE_THRESHOLD:
        assert review["required"], f"{where} {name}: confidence {confidence} below threshold but no review"
    if review["required"]:
        assert review["triggers"], f"{where} {name}: review.required without a trigger"
    # high confidence never sits next to a hold, abstention, missing or unsourced outcome
    if isinstance(confidence, (int, float)) and confidence >= HIGH_CONFIDENCE:
        assert not HARD_TRIGGERS.intersection(review["triggers"]), (
            f"{where} {name}: confidence {confidence} with {review['triggers']}")
    for place, node in _walk({k: v for k, v in out.items() if k != "review"}):
        score = node.get("confidence")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or score < HIGH_CONFIDENCE:
            continue
        for field, bad in HOLD_OUTCOMES.items():
            assert node.get(field) not in bad, f"{where} {name} {place}: confidence {score} with {field}={node.get(field)}"
        assert node.get("none_supported") is not True, f"{where} {name} {place}: confidence {score} with none_supported"


def _enumerate(profile: str) -> tuple[dict, dict[str, str]]:
    settings, media, extended = PROFILES[profile]
    return settings, {"PHAROS_NATIVE_MEDIA": media, "PHAROS_MCP_EXTENDED": extended}


def _live_tools(profile: str) -> list[str]:
    settings, env = _enumerate(profile)
    with patch.dict(os.environ, env):
        return sorted(t.name for t in asyncio.run(S._make_mcp(**settings).list_tools()))


def test_profiles_are_enumerated_from_the_live_server():
    assert len(PROFILES) >= 9
    seen = {name for profile in PROFILES for name in _live_tools(profile)}
    assert len(seen) >= 26
    missing = seen - FIXTURES.keys()
    assert not missing, f"Add valid and thin fixtures for new tools: {sorted(missing)}"


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_every_tool_declares_the_envelope_in_its_output_schema(profile):
    settings, env = _enumerate(profile)
    with patch.dict(os.environ, env):
        tools = asyncio.run(S._make_mcp(**settings).list_tools())
    assert tools
    for tool in tools:
        props = (tool.outputSchema or {}).get("properties", {})
        assert "confidence" in props and "review" in props, f"{profile}/{tool.name}: envelope missing from outputSchema"
        assert "review" in tool.outputSchema.get("required", []), f"{profile}/{tool.name}: review not required"


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_valid_and_thin_calls_carry_confidence_and_a_handoff(profile, tmp_path):
    settings, env = _enumerate(profile)
    (tmp_path / "clip.mp4").write_bytes(b"not a video")
    env = {**env, "PHAROS_MEDIA_ROOT": str(tmp_path)}

    async def run():
        server = S._make_mcp(**settings)
        token = S._principal_store.set(Store(":memory:")) if settings.get("protected") else None
        try:
            names = sorted(t.name for t in await server.list_tools())
            assert names
            for name in names:
                valid, thin = FIXTURES[name]
                kind, out = await _call(server, name, valid)
                if kind == "result":
                    check_envelope(name, out, where=f"{profile}/valid")
                else:
                    assert out["review"]["required"] is True, (profile, name, out)
                kind, out = await _call(server, name, thin)
                if kind == "result":
                    check_envelope(name, out, where=f"{profile}/thin")
                    assert out["review"]["required"], f"{profile}/{name}: thin input returned review.required=false"
                else:
                    assert out["review"]["required"] is True and out["review"]["reason"], (profile, name, out)
                kind, out = await _call(server, name, {"unexpected_argument": 1})  # nothing usable supplied
                if kind == "result":
                    check_envelope(name, out, where=f"{profile}/empty")
                assert out["review"]["required"] is True, (profile, name, kind, out)
            return names
        finally:
            if token is not None:
                S._principal_store.reset(token)

    with patch.dict(os.environ, env):
        assert asyncio.run(run()) == _live_tools(profile)


def test_award_never_reads_high_confidence_while_held():
    """The audit found a 0.95 award that should have been held: sign-off items cap the score below 0.9."""
    from tests.test_bid_award_estimator import package, run

    award = run(package())
    assert award.decision == "award" and (not award.needs_human or award.confidence < HIGH_CONFIDENCE)
    raw = package()
    raw["bids"] = [b for b in raw["bids"] if b["vendor"] in {"Apex", "Brix"}]
    held = run(raw)
    if held.needs_human or held.decision != "award":
        assert held.confidence < HIGH_CONFIDENCE


def test_api_tool_routes_carry_the_same_envelope():
    from fastapi.testclient import TestClient

    from pharos.api import app

    routes = sorted({r.path for r in app.routes if getattr(r, "methods", None) and "POST" in r.methods
                     and r.path.startswith("/api/tools/") and not r.path.endswith("-recorded")})
    assert len(routes) >= 20
    alias = {"compare": "compare_substitution", "screen": "screen_consequences", "decide": "recovery_brief"}
    wrapped = {"request", "payload"}

    def body(tool: str, args: dict):
        if tool == "assess_stage_path":
            return args["stages"]
        if tool == "ingest_jobsite_media":
            return args
        if set(args) <= {"request"} and args:
            return args["request"]
        return args

    client = TestClient(app, raise_server_exceptions=False)
    checked = 0
    for path in routes:
        slug = path.rsplit("/", 1)[1]
        tool = alias.get(slug, slug.replace("-", "_"))
        if tool not in FIXTURES or tool == "ingest_jobsite_media":
            continue
        for label, args in zip(("valid", "thin"), FIXTURES[tool]):
            if tool in {"track_site_video", "discover_public_vendors"} and label == "valid":
                continue
            payload = args if (set(args) & wrapped and tool in {
                "evaluate_bid_tco_npv", "check_standards_and_multilingual", "trace_decision_provenance",
                "create_adjudication_packet"}) else body(tool, args)
            response = client.post(path, json=payload)
            data = response.json()
            if response.status_code >= 400:
                assert data.get("review", {}).get("required") is True, (path, label, response.status_code, data)
                continue
            check_envelope(tool, data, where=f"api{path}/{label}")
            if label == "thin":
                assert data["review"]["required"], f"{path}: thin input returned review.required=false"
            checked += 1
    assert checked >= 20
