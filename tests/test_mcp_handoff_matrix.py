"""Test linked specialist output against the next tool over authenticated MCP."""
import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from pharos.mcp_startup import REQUEST_TIMEOUT
import pytest
from jsonschema import Draft202012Validator
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from test_mcp_authenticated_http import KEY_A, _headers, protected_endpoint  # noqa: F401 - pytest fixture

ROOT = Path(__file__).resolve().parents[1]


def _sample(relative):
    return json.loads((ROOT / "samples" / relative).read_text(encoding="utf-8"))


@asynccontextmanager
async def _wire(endpoint):
    async with httpx.AsyncClient(headers=_headers(KEY_A), timeout=REQUEST_TIMEOUT, trust_env=False) as http:
        async with streamable_http_client(endpoint, http_client=http) as (read, write, _), ClientSession(
            read, write
        ) as session:
            assert (await session.initialize()).serverInfo.name == "Pharos"
            catalogue = {tool.name: tool for tool in (await session.list_tools()).tools}
            calls = []

            async def call(tool, args, error=None):
                calls.append(tool)
                assert catalogue[tool].meta["pharos/contractVersion"] == "1.0"
                result = await session.call_tool(tool, args)
                if error is not None:
                    assert result.isError and result.structuredContent is None
                    assert result.meta["pharos/error"]["code"] == error
                    assert result.meta["pharos/error"]["safeToRetryWithoutRechecking"] is False
                    assert result.meta["pharos/error"]["action"].strip()
                    return None
                assert not result.isError, result.content
                if schema := catalogue[tool].outputSchema:
                    assert result.structuredContent is not None
                    Draft202012Validator(schema).validate(result.structuredContent)
                payload = result.structuredContent or json.loads(result.content[0].text)
                if set(payload) == {"result"}:
                    payload = payload["result"]
                assert payload["confidence_semantics"] == "evidence_heuristic"
                assert payload["decision_confidence"] is None and payload["limitations"]
                assert payload["meta"]["model_calls"] == 0
                return payload

            yield call, calls


def _week(value, source):
    return {"value": value, "source": source}


@pytest.mark.parametrize("case", ["dated", "no_approval", "undated_sibling", "missing_stage_dependency", "malformed_stage_duration"])
def test_arrival_and_stage_handoff_to_joint_delivery_risk(protected_endpoint, case):  # noqa: F811 - pytest fixture
    async def run():
        async with _wire(protected_endpoint) as (call, calls):
            quoted = {"minimum": 8, "maximum": 10, "source": "Synthetic production quote Q-72, section 2"}
            transit = _week(2, "Synthetic delivery plan D-7, lineup transit")
            approval = _week(4, "Synthetic approved drawing, week 4")
            arrival_args = {"quoted_production_weeks": quoted, "transit_weeks": transit}
            if case != "no_approval":
                arrival_args["approval_week"] = approval
            arrival = await call("estimate_arrival", arrival_args)
            if case == "no_approval":
                assert arrival["status"] == "needs_approval_date"
                assert arrival["weeks_after_start"] == [10, 12] and arrival["onsite_week_range"] is None
                assert "approval" in " ".join(arrival["needs_human"]).lower()
                assert calls == ["estimate_arrival"]
                return
            assert arrival["status"] == "conditional_on_quoted_terms"
            assert arrival["onsite_week_range"] == [14, 16]
            assert arrival["sources"] == {
                "quoted_production_weeks": quoted["source"], "transit_weeks": transit["source"],
                "approval_week": approval["source"],
            }
            stages = [
                {"id": "offload", "duration": _week(1, "Synthetic site sequence, offload")},
                {"id": "test", "duration": _week(3, "Synthetic site sequence, test"),
                 "depends_on": ["offload" if case != "missing_stage_dependency" else "inspection"]},
                {"id": "label", "duration": _week(1, "Synthetic site sequence, label")},
                {"id": "energize", "duration": _week(1, "Synthetic site sequence, energize"),
                 "depends_on": ["test", "label"]},
            ]
            if case == "malformed_stage_duration":
                stages[0]["duration"] = {"value": "tomorrow"}
            expected_error = {"missing_stage_dependency": "INVALID_INPUT",
                              "malformed_stage_duration": "INVALID_ARGUMENTS"}.get(case)
            stage_path = await call("assess_stage_path", {"stages": stages}, error=expected_error)
            if stage_path is None:
                assert calls == ["estimate_arrival", "assess_stage_path"]
                return
            assert stage_path["weeks_after_handoff"] == 5
            assert stage_path["completion_driver_ids"] == ["energize"]
            assert set(stage_path["critical_stage_ids"]) == {"offload", "test", "energize"}
            critical = set(stage_path["critical_stage_ids"])
            duration_source = "; ".join(row["source"] for row in stage_path["stages"] if row["id"] in critical)
            ready_source = "; ".join(arrival["sources"].values())
            initial = 21
            second = 17 if case == "dated" else None
            condition = {"description": "Verify quoted start and shipping week with the supplier", "source": ready_source}
            for bound in arrival["onsite_week_range"]:
                report = await call("assess_delivery_risk", {
                    "po_lines": [
                        {"line_id": "gear", "baseline": {"week": initial, "source": "Synthetic PO-A baseline"},
                         "proposed": {"week": bound, "source": ready_source, "open_conditions": [condition]}},
                        {"line_id": "controls", "baseline": {"week": second, "source": "Synthetic PO-B record"}},
                    ],
                    "post_handoff_weeks": _week(stage_path["weeks_after_handoff"], duration_source),
                    "recovery_target_weeks": _week(4, "Synthetic funding deadline review"),
                })
                assert report["post_handoff_weeks"]["source"] == duration_source
                assert (next(line for line in report["proposed"]["lines_by_urgency"]
                             if line["line_id"] == "gear")["ready"]["open_conditions"]) == [condition]
                if second is None:
                    assert report["baseline"]["milestone_week"] is None
                    assert report["proposed"]["milestone_week"] is None
                    assert report["potential_recovery_weeks"] is None
                    assert report["recovery_target_status"] == "needs_data"
                    assert any("controls" in row for row in report["needs_human"])
                else:
                    assert report["baseline"]["milestone_week"] == 26
                    assert report["proposed"]["milestone_week"] == 22
                    assert report["proposed"]["controlling_line_ids"] == ["controls"]
                    assert report["potential_recovery_weeks"] == 4
                    assert report["recovery_target_status"] == "conditional_on_open_items"
            assert calls == ["estimate_arrival", "assess_stage_path", "assess_delivery_risk", "assess_delivery_risk"]

    asyncio.run(run())


@pytest.mark.parametrize("case", ["full_scope", "silent_offload", "conflicting_quote", "wrong_adder_currency"])
def test_quote_preview_and_scope_handoff_into_recovery(protected_endpoint, case):  # noqa: F811 - pytest fixture
    async def run():
        async with _wire(protected_endpoint) as (call, calls):
            quote_text = ("On-site readiness: project weeks 76 to 78\n"
                          "Expedite premium: USD 8,000.00\n"
                          "Valid through: 2026-12-31\n"
                          "Conditions: none\n")
            if case == "conflicting_quote":
                quote_text += "Expedite premium: USD 10,000.00\n"
            quote = await call("preview_expedite", {"request": {
                "text": quote_text, "source": "Synthetic switchgear quote Q-72", "line_id": "SG",
            }})
            if case == "conflicting_quote":
                assert quote["status"] == "needs_data"
                assert quote["option"] is None and "premium" in quote["issues"]
                assert calls == ["preview_expedite"]
                return
            option = quote["option"]
            assert quote["status"] == "ready_for_review" and option["line"] == "SG"
            assert (option["new_week"], option["new_week_conservative"]) == (76, 78)
            assert option["premium"]["amount"] == 8_000 and option["premium"]["currency"] == "USD"
            assert set(quote["citations"]) == {"readiness", "premium", "validity", "conditions"}
            for citation in quote["citations"].values():
                assert citation["document"] == "Synthetic switchgear quote Q-72"
                assert citation["sha256"] == hashlib.sha256(quote_text.encode()).hexdigest()
                assert quote_text.splitlines()[citation["line"] - 1] == citation["quote"]
            fixture = _sample("buyer/scope-tradeoff/schedule.json")
            scope = [
                {"id": "freight", "status": "excluded", "source": "Synthetic Q-72, line 5: freight excluded",
                 "add_on": {"ready_by_quoted_date": True, "price": {
                     "amount": 2_500, "currency": "EUR" if case == "wrong_adder_currency" else "USD",
                     "source": "Synthetic transport quote FR-1, line 2",
                 }}},
            ]
            if case != "silent_offload":
                scope.append({"id": "offload", "status": "included", "source": "Synthetic Q-72, line 6: offload included"})
            reviewed = await call("level_recovery_quote", {"requirements": fixture["scope_requirements"]["SG"],
                                                           "offers": scope, "base_price": option["premium"]})
            findings = {row["requirement"]["id"]: row["status"] for row in reviewed["findings"]}
            if case == "full_scope":
                assert reviewed["incremental_cost"] == 10_500 and not reviewed["needs_human"]
                assert findings == {"freight": "priced_add_on", "offload": "included"}
                assert option["premium"]["source"] in reviewed["price_sources"]
            else:
                assert reviewed["incremental_cost"] is None and reviewed["needs_human"]
                assert ("offload", "silent") in findings.items() or ("freight", "excluded") in findings.items()
            # Send the traced quote and its scope for conditional modeling, not an
            # import or approval. Recovery must reproduce the independent review.
            fixture["options"] = [{**option, "scope": scope}]
            target_path = ROOT / "samples" / "buyer" / "target-tradeoff"
            docs = [{"role": role, "name": f"{role}.txt",
                     "text": (target_path / f"{role}.txt").read_text(encoding="utf-8")}
                    for role in ("spec", "original", "alternate", "logistics")]
            docs.append({"role": "schedule", "name": "synthetic-schedule.json", "text": json.dumps(fixture)})
            report = await call("recovery_brief", {
                "case_id": f"replay-{case}", "documents": docs, "recovery_target_weeks": 4,
                "project_facts": {"decision_as_of": "2026-12-07"},
            })
            combined = next(row for row in report["options"] if row["id"] == "substitute+expedite")
            assert combined["quote_ids"] == [option["id"]]
            assert (combined["recovery_weeks_best"], combined["recovery_weeks_conservative"]) == (6, 4)
            assert combined["scope_reviews"][0]["incremental_cost"] == reviewed["incremental_cost"]
            assert combined["scope_reviews"][0]["needs_human"] == reviewed["needs_human"]
            option_review = next(row for row in report["options"] if row["id"] == option["id"])
            assert option_review["quote_intake_evidence"][option["id"]] == quote["citations"]
            if case == "full_scope":
                assert combined["incremental_cost"]["amount"] == 25_500
                assert combined["incremental_cost"]["currency"] == "USD"
            else:
                assert combined["incremental_cost"] is None and combined["conditions"]
                assert report["buyer_action"] != "switch"
            assert calls == ["preview_expedite", "level_recovery_quote", "recovery_brief"]

    asyncio.run(run())


@pytest.mark.parametrize("case", ["excerpt_only", "originals_unavailable", "stale_registry", "failed_license"])
def test_discovery_to_source_qualified_packet_review(protected_endpoint, case):  # noqa: F811 - pytest fixture
    async def run():
        async with _wire(protected_endpoint) as (call, calls):
            registry = _sample("vendor/discovery-request.json")
            registry.update(as_of="2026-12-01", max_registry_age_days=1 if case == "stale_registry" else 90)
            discovery = await call("discover_vendors", registry)
            assert discovery["source_verification"] == "buyer_registry_only"
            assert discovery["public_award_search"] is None and discovery["public_us_award_search"] is None
            if case == "stale_registry":
                assert discovery["status"] == "none_found" and not discovery["candidates"]
                assert any("evidence window" in row["reason"].lower() for row in discovery["excluded"])
                assert calls == ["discover_vendors"]
                return
            packet = _sample("vendor/prequalification-request.json")
            candidate, = [row for row in discovery["candidates"] if row["legal_name"] == packet["packet"]["legal_name"]]
            assert candidate["current_availability"] == "unknown"
            assert candidate["supplier_risk"] == "not_assessed" and candidate["needs_human"]
            assert all(row["source_url"] and row["retrieved_at"] and row["quote"]
                       for row in candidate["matched_capabilities"] + candidate["matched_certifications"])
            packet["packet"]["legal_name"] = candidate["legal_name"]
            if case == "originals_unavailable":
                packet["require_original_documents"] = True
            if case == "failed_license":
                license = packet["packet"]["licenses"][0]
                license["expires_on"] = "2026-11-30"
                license["evidence"]["quote"] = license["evidence"]["quote"].replace("03/31/2027", "11/30/2026")
            assessment = await call("prequalify_vendor", packet)
            assert assessment["vendor"] == candidate["legal_name"]
            assert "never awards a contract" in assessment["notice"]
            assert assessment["sanctions_screen"] is None
            if case == "originals_unavailable":
                assert assessment["status"] == "needs_data"
                assert any("original" in row["finding"].lower() and row["status"] == "needs_data"
                           for row in assessment["criteria"])
            elif case == "failed_license":
                assert assessment["status"] == "fail"
                assert any("license" in row["key"] and row["status"] == "fail" for row in assessment["criteria"])
            else:
                assert assessment["source_verification"] == "buyer_excerpts_only"
                assert assessment["status"] in {"pass", "pass_with_flags"}
            assert calls == ["discover_vendors", "prequalify_vendor"]

    asyncio.run(run())
