"""Replay every exported tool using the public MCP client and bundled inputs."""
import argparse
import asyncio
import base64
from datetime import date, timedelta
import hashlib
import json
import os
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pharos.eval_suite import _tool_samples
from pharos.mcp_source_claim_audit import audit_source_claims

ROOT = Path.cwd()


def sample(path):
    return json.loads((ROOT / "samples" / path).read_text(encoding="utf-8"))


def has_source_reference(value):
    if isinstance(value, dict):
        source_fields = {"source", "sources", "source_url", "evidence", "documents", "citations"}
        return any(
            (key in source_fields or key.endswith(("_source", "_sources", "_evidence"))) and item
            or has_source_reference(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(has_source_reference(item) for item in value)
    return False


def extended_cases():
    samples = _tool_samples()
    name = "evaluate_bid_tco_npv"
    tco = samples[name]
    tco["payload"].update({
        "annual_wacc": 0.08, "cashflow_bids": [{
            "vendor": "Sample supplier", "total_price": "900000", "currency": "USD",
            "milestones": [{"label": "Delivery", "percentage": 100, "month_offset": 12}],
        }],
    })
    name = "check_standards_and_multilingual"
    standards = samples[name]
    standards["payload"]["documents"].append({
        "role": "submittal", "name": "submittal.txt", "text": "Offered unit complies with IEEE C57.12.00-2015.",
    })
    name = "trace_decision_provenance"
    trace = samples[name]
    statement = "Switch to Sample supplier in week 12 at USD 900,000"
    trace["payload"]["decision"].update({
        "recommendation": statement,
        "evidence": [{"document": "buyer-decision.txt", "page": 1, "quote": statement}],
    })
    trace["payload"]["source_texts"] = {"buyer-decision.txt": statement}
    trace["sources"] = [{"document": "buyer-decision.txt", "page": 1, "quote": statement}]
    name = "create_adjudication_packet"
    adjudication = samples[name]
    adjudication["payload"]["decision_payload"]["needs_human"] = ["Confirm delivery date"]
    return {
        "evaluate_bid_tco_npv": tco,
        "check_standards_and_multilingual": standards,
        "trace_decision_provenance": trace,
        "create_adjudication_packet": adjudication,
    }


def extended_business_outcome(name, body):
    data = body["data"]
    if name == "evaluate_bid_tco_npv":
        tco, = data["tco"]["results"]
        npv, = data["cashflow_npv"]["results"]
        assert body["status"] == "needs_human" and body["needs_human"]
        assert data["calculation_basis"] == "indicative" and float(tco["total_tco"]) == 900000
        assert abs(float(npv["npv_total"]) - 900000 / 1.08) < 0.02
        return {"vendor": tco["vendor"], "tco_usd": tco["total_tco"], "npv_usd": npv["npv_total"]}
    assert body["status"] == "ok" and body["sources"], (name, body)
    if name == "check_standards_and_multilingual":
        assert not data["findings"] and not body["needs_human"]
        supplier, = data["documents"][1]["standards"]
        assert supplier["year"] == "2015" and supplier["statement"] == "affirmative"
        return {"matched_standard": supplier["raw"]}
    if name == "trace_decision_provenance":
        audit = data["fabrication_audit"]
        assert data["acyclic"] and audit["passed"] and not body["needs_human"]
        assert audit["checked_claims"] == 4 and all(row["supported"] for row in audit["claim_results"])
        return {"supported_claims": audit["checked_claims"]}
    packet = data["packet"]
    assert packet["status"] == "pending" and packet["target_role"] == "planner"
    assert data["auto_approval_blocked"] and body["needs_human"] and packet["items"]
    return {"packet_status": packet["status"], "reviewer": packet["target_role"],
            "open_items": len(packet["items"]), "auto_approval_blocked": data["auto_approval_blocked"]}


async def verify(report_path: Path | None = None):
    case = {"package_dir": "samples/buyer/target-tradeoff", "recovery_target_weeks": 2}
    day = {"value": 2, "source": "Project schedule, row 1"}
    bids = sample("buyer/commercial-bids.json")
    fixtures = {
        "compare_substitution": case,
        "screen_consequences": case,
        "check_submittal": case,
        "recovery_brief": case,
        "find_alternatives": {**case, "documents": [
            {"role": "spec", "text": "Transformer rating: 1500 kVA"},
            {"role": "library", "text": "Model: New-1500\nTransformer rating: 1500 kVA"},
        ]},
        "check_elevator_load": {
            "section_kg": {"value": 400, "source": "Vendor shipping sheet, p1"},
            "limit_kg": {"value": 500, "source": "Elevator certificate, p1"},
            "additional_load_kg": {"value": 50, "source": "Lift plan, p2"},
        },
        "estimate_arrival": {
            "quoted_production_weeks": {"minimum": 10, "maximum": 12, "source": "Quote, p1"},
            "transit_weeks": day, "approval_week": day,
        },
        "assess_delivery_risk": {
            "po_lines": [{"line_id": "XFMR", "baseline": {"week": 14, "source": "Order, p1"}}],
            "post_handoff_weeks": day,
        },
        "assess_stage_path": {"stages": [{"id": "Commissioning", "duration": day}]},
        "level_recovery_quote": {
            "requirements": [{"id": "freight", "item": "Freight", "source": "RFQ, p3"}],
            "offers": [{"id": "freight", "status": "included", "source": "Quote, p2"}],
        },
        "level_bids": {"request": bids},
        "preview_expedite": {"request": {"source": "Supplier email", "line_id": "SWG", "text":
            "On-site readiness: project week 6\nExpedite premium: USD 5000\nValid through: 2026-12-31\nConditions: none"}},
        "discover_vendors": sample("vendor/discovery-request.json"),
        "prequalify_vendor": sample("vendor/prequalification-request.json"),
    }
    # Fixtures generated from known dates and a small schedule whose outcome is
    # independently computable; they are not construction outcomes or holdout labels.
    first = date(2025, 1, 1)
    history = [{
        "id": f"test-order-{i}", "family": "UPS", "region": "south", "supplier": "demo",
        "ordered": str(first + timedelta(days=30 * i)),
        "delivered": str(first + timedelta(days=30 * i + 18)),
        "observed_at": str(first + timedelta(days=30 * i + 19)), "source": f"synthetic orders row {i + 1}",
    } for i in range(18)]
    xml = ("<Project xmlns='http://schemas.microsoft.com/project'><MinutesPerDay>480</MinutesPerDay>"
           "<StartDate>2026-12-07T08:00:00</StartDate><Tasks><Task><UID>1</UID>"
           "<Duration>PT16H</Duration></Task></Tasks></Project>")
    fixtures.update({
        "forecast_lead_time": {"request": {
            "family": "UPS", "region": "south", "supplier": "demo", "as_of": "2026-10-01",
            "history": history,
        }},
        "import_project_schedule": {"request": {
            "filename": "pilot.xml", "content_base64": base64.b64encode(xml.encode()).decode(),
            "reviewed_calendar": {"weekdays": [0, 1, 2, 3, 4]},
            "calendar_source": "pilot shift policy p1",
        }},
        "simulate_schedule_risk": {"request": {
            "tasks": [{"task_id": "ship", "duration_weeks": 3, "source": "PO 97 row 2"},
                      {"task_id": "finish", "is_milestone": True, "predecessors": ["ship"], "source": "schedule row 8"}],
            "n_simulations": 8, "deadline_week": 2, "deadline_source": "buyer milestone row 1",
        }},
        "link_procurement_records": {"request": {"scope": "demo building", "records": [
            {"record_id": "9", "system": "ERP", "source": "PO 97 row 2", "equipment_tag": "UPC-24"},
            {"record_id": "1", "system": "P6", "source": "schedule row 8", "equipment_tag": "UPC-24"},
        ]}},
    })
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("PHAROS_LLM_", "PHAROS_MODEL_", "PHAROS_NATIVE_MEDIA"))}
    server = StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"],
                                   cwd=str(ROOT), env={**env, "PHAROS_DB": ":memory:", "PHAROS_MCP_EXTENDED": "1"})
    additional = {
        "discover_public_vendors": {"request": {"category": "transformer", "offline": True}},
        "track_site_video": {"path": "../outside.mp4"},
        "ingest_site_media": {"request": {"transcripts": [
            {"file": "site.txt", "text": "The doorway is 900 mm wide."},
        ]}},
    }
    audit_rows = []
    source_rows = {}
    extended_rows = {}
    business_cases = extended_cases()
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            registry = {tool.name: tool for tool in (await client.list_tools()).tools}
            extended = business_cases.keys()
            assert set(registry) - extended == fixtures.keys() | additional.keys(), set(registry)
            assert extended <= set(registry), extended - set(registry)
            print("Extended Track 03 tools listed:", ", ".join(sorted(extended)))
            schemas = {name: spec.outputSchema for name, spec in registry.items()}
            for name in sorted(extended):
                for scenario, args in (("business", business_cases[name]), ("empty_payload", {"payload": {}})):
                    response = await client.call_tool(name, args)
                    assert not response.isError, (name, response.content)
                    body = response.structuredContent
                    Draft202012Validator(schemas[name]).validate(body)
                    assert body["telemetry"]["model_calls"] == 0, name
                    if scenario == "business":
                        outcome = extended_business_outcome(name, body)
                    else:
                        assert body["status"] == "error" and body["needs_human"], (name, body)
                        outcome = {"error": body["data"]["error"]}
                    extended_rows.setdefault(name, {})[scenario] = {
                        "status": body["status"], "needs_human": body["needs_human"], **outcome,
                    }
                print(f"{name}: {json.dumps(extended_rows[name])}")
            for name, args in fixtures.items():
                response = await client.call_tool(name, args)
                assert not response.isError, (name, response.content)
                assert schemas[name] and schemas[name].get("properties"), (name, "No typed output fields")
                output = response.structuredContent
                assert isinstance(output, dict), (name, "No native structured result")
                Draft202012Validator(schemas[name]).validate(output)
                if "result" in output and "meta" not in output:
                    output = output["result"]
                assert has_source_reference(output), (name, "No evidence reference in the sample response")
                assert 0 <= output["confidence"] <= 1 and output["confidence_basis"], name
                assert output["confidence_semantics"] == "evidence_heuristic" and output["decision_confidence"] is None, name
                if name == "level_recovery_quote":
                    assert isinstance(output["needs_human"], bool), name
                    assert not output["needs_human"] or output["issues"], name
                else:
                    assert isinstance(output["needs_human"], list), name
                assert output["limitations"], name
                meta = output["meta"]
                assert meta["model_calls"] == 0 and meta["cost_usd"] == 0 and not meta["models_used"], (name, meta)
                assert meta["latency_ms"] >= 0, (name, meta)
                source_rows[name] = audit_source_claims(name, args, output, ROOT)
                if name == "forecast_lead_time":
                    assert output["estimate_days"] == 18 and output["interval_days"] == [18, 18]
                    assert len(output["source_records"]) == len(history)
                elif name == "import_project_schedule":
                    assert output["status"] == "imported_for_review"
                    assert output["source"]["sha256"] == hashlib.sha256(xml.encode()).hexdigest()
                    assert output["network"]["activities"][0]["duration"] == 2
                elif name == "simulate_schedule_risk":
                    assert output["completion"]["p50"] == 3 and output["prob_on_time"] == 0
                    assert output["task_sources"] == {"ship": "PO 97 row 2", "finish": "schedule row 8"}
                elif name == "link_procurement_records":
                    group, = output["groups"]
                    assert group["status"] == "review_link" and group["evidence"][0]["value"] == "UPC-24"
                audit_rows.append({
                    "tool": name, "passed": True, "nonempty_evidence_reference": True,
                    "published_output_fields": len(schemas[name]["properties"]),
                    "native_structured_output_validated": True,
                    "confidence": output["confidence"], "has_confidence_basis": bool(output["confidence_basis"]),
                    "has_limitations": bool(output["limitations"]),
                    "latency_ms": meta["latency_ms"], "model_calls": meta["model_calls"], "model_api_cost_usd": meta["cost_usd"],
                })
                print(f"{name}: {meta['latency_ms']} ms, {meta['model_calls']} model calls, USD {meta['cost_usd']}")
            for name, args in additional.items():
                response = await client.call_tool(name, args)
                if name == "track_site_video":
                    assert response.isError and "PERMISSION_DENIED" in response.content[0].text
                    continue
                assert not response.isError, (name, response.content)
                output = response.structuredContent
                Draft202012Validator(schemas[name]).validate(output)
                assert output["meta"]["model_calls"] == 0
                if name == "discover_public_vendors":
                    assert output["status"] == "unavailable_offline" and not output["candidates"]
                else:
                    assert any(fact["value"] == 900 and fact["file"] == "site.txt" and fact["needs_human"]
                               for fact in output["facts"])
            lift = fixtures["check_elevator_load"]
            response = await client.call_tool("check_elevator_load", lift | {"additional_load_kg": None})
            assert not response.isError, response.content
            hold = response.structuredContent or json.loads(response.content[0].text)
            assert hold["status"] == "needs_data" and hold["gross_kg"] is None and hold["needs_human"], hold
            response = await client.call_tool("check_elevator_load", lift | {"limit_kg": {}})
            assert response.isError, "The service accepted an unsourced weight limit."
    print(f"{len(fixtures)}/{len(fixtures)} MCP tool contracts passed.")
    all_claims = [claim for row in source_rows.values() for claim in row["claims"]]
    source_summary = {
        "tools_with_mapped_claims": sum(bool(row["claims"]) for row in source_rows.values()),
        "tools_unavailable": sum(row["status"] == "unavailable" for row in source_rows.values()),
        "claims_supported": sum(claim["status"] == "supported" for claim in all_claims),
        "claims_supported_by_bundled_buyer_excerpts": sum(
            claim["status"] == "supported" and claim["source"].get("support_kind") == "bundled_buyer_excerpt"
            for claim in all_claims
        ),
        "claims_mismatched": sum(claim["status"] == "mismatch" for claim in all_claims),
    }
    print("Selected source-claim audit:", json.dumps(source_summary))
    if report_path is not None:
        fixture_inputs = fixtures | business_cases
        fixture_hash = hashlib.sha256(json.dumps(fixture_inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        report = {
            "evaluation": "bundled MCP contract regression",
            "fixture_arguments_sha256": fixture_hash,
            "tools_checked": len(audit_rows),
            "tools": audit_rows,
            "extended_business_outcomes": extended_rows,
            "source_claim_audit": source_rows,
            "source_claim_summary": source_summary,
            "extra_checks": [
                "elevator abstains on missing gross load", "unsourced elevator limit rejected",
                "public vendor discovery abstains offline", "video path traversal is rejected",
                "site transcript measurement retains a source and requires review",
            ],
            "limitations": [
                "One success sample per registered tool; not an independent accuracy benchmark.",
                "A nonempty evidence reference does not establish semantic support or source authenticity.",
                "Source-claim audit checks only named fixture claims against specific bundled source lines or JSON excerpts.",
                "A bundled buyer excerpt is not the original supplier document; its hash covers the fixture JSON only.",
                "Unavailable tools lack reviewed mappings or original source documents; they do not count as supported.",
                "Timing is descriptive for this runner only.",
            ],
        }
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    mismatches = {tool: row for tool, row in source_rows.items() if row["status"] in {"mismatch", "fixture_invalid"}}
    if mismatches:
        raise AssertionError(f"Fixture source claims mismatched: {json.dumps(mismatches)}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--json-report", type=Path, help="Write an auditable per-tool contract report.")
    asyncio.run(verify(cli.parse_args().json_report))
