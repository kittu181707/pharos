"""Run repeatable, source-scoped Pharos release checks through the public MCP SDK.

Example: python -m eval.kaya_rc_mcp --root . --baseline-root ../pharos-before
         --strict-registry --json-report /tmp/pharos-rc-mcp.json
The baseline checkout must contain the 14 original MCP tools. This is an
authored fixture regression and trust audit, not a blind industry benchmark.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import platform
import statistics
import struct
import subprocess
import sys
import time
import zlib
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from pharos.mcp_source_claim_audit import audit_source_claims

ROOT = Path(__file__).resolve().parents[1]
BASELINE_TOOLS = frozenset({
    "compare_substitution", "screen_consequences", "check_submittal", "recovery_brief", "find_alternatives",
    "check_elevator_load", "estimate_arrival", "assess_delivery_risk", "assess_stage_path", "level_recovery_quote",
    "level_bids", "preview_expedite", "discover_vendors", "prequalify_vendor",
})


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(payload: Any) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def baseline_inputs(root: Path) -> dict[str, dict]:
    case = {"package_dir": "samples/buyer/target-tradeoff", "recovery_target_weeks": 2}
    day = {"value": 2, "source": "Project schedule, row 1"}
    return {
        name: case for name in ("compare_substitution", "screen_consequences", "check_submittal", "recovery_brief")
    } | {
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
        "level_bids": {"request": load_json(root / "samples/buyer/commercial-bids.json")},
        "preview_expedite": {"request": {"source": "Supplier email", "line_id": "SWG", "text":
            "On-site readiness: project week 6\nExpedite premium: USD 5000\nValid through: 2026-12-31\nConditions: none"}},
        "discover_vendors": load_json(root / "samples/vendor/discovery-request.json"),
        "prequalify_vendor": load_json(root / "samples/vendor/prequalification-request.json"),
    }


def checked(condition: Any, message: str) -> None:
    if not condition:
        raise AssertionError(message)


@dataclass
class SessionReport:
    client: ClientSession
    tools: dict
    rows: list[dict]
    strict_registry: bool = False

    async def call(self, tool: str, args: dict, label: str, *, expect_error: bool = False) -> dict:
        start = time.perf_counter_ns()
        row = {"case": label, "tool": tool, "inputs_sha256": digest(args), "passed": False}
        self.rows.append(row)
        checked(tool in self.tools, f"{tool} not registered")
        result = await self.client.call_tool(tool, args)
        row["wall_ms"] = round((time.perf_counter_ns() - start) / 1_000_000, 3)
        if expect_error:
            checked(result.isError and result.structuredContent is None, f"{tool} accepted invalid input")
            row["outcome"] = "invalid_input_rejected"
            return {}
        checked(not result.isError, f"{tool} returned a tool error: {str(result.content)[:350]}")
        schema = self.tools[tool].outputSchema
        checked(isinstance(schema, dict) and bool(schema.get("properties")), f"{tool} missing typed output fields")
        checked(isinstance(result.structuredContent, dict), f"{tool} missing native structured response")
        Draft202012Validator(schema).validate(result.structuredContent)
        obj = result.structuredContent
        if set(obj) == {"result"} and isinstance(obj["result"], dict):
            obj = obj["result"]
        if self.strict_registry:
            confidence = obj.get("confidence")
            checked(type(confidence) in {int, float} and 0 <= confidence <= 1, f"{tool} missing bounded confidence")
            checked(isinstance(obj.get("needs_human"), (list, bool)), f"{tool} missing human handoff field")
            if obj.get("status") in {"needs_data", "needs_human", "unavailable", "not_configured", "unavailable_offline", "source_unavailable"}:
                checked(bool(obj["needs_human"]), f"{tool} did not hand off an uncertain result")
        row["outcome"] = obj.get("status")
        row["output_schema_sha256"] = digest(schema)
        meta = obj.get("meta")
        if isinstance(meta, dict):
            row.update({key: meta.get(key) for key in ("model_calls", "models_used", "latency_ms", "cost_usd")})
        return obj

    async def checked_call(self, tool, args, label, verify, *, expect_error=False):
        before = len(self.rows)
        try:
            body = await self.call(tool, args, label, expect_error=expect_error)
            facts = verify(body)
            self.rows[-1]["passed"] = True
            if facts is not None:
                self.rows[-1]["checks"] = facts
            return body
        except Exception as error:
            if len(self.rows) == before:
                self.rows.append({"case": label, "tool": tool, "passed": False})
            self.rows[-1]["failure"] = str(error)[:480]
            return None


def _has_reference(node):
    fields = {"source", "sources", "source_url", "evidence", "documents", "citations"}
    if isinstance(node, dict):
        return any(
            (key in fields or key.endswith(("_source", "_sources", "_evidence"))) and bool(value)
            or _has_reference(value)
            for key, value in node.items()
        )
    if isinstance(node, list):
        return any(map(_has_reference, node))
    return False


def buyer_contract(name, args, root, output):
    checked(_has_reference(output), "Expected retained evidence or an explicitly supplied source reference")
    checked(0 <= output["confidence"] <= 1 and output["confidence_basis"], "Missing bounded confidence/basis")
    checked(output["confidence_semantics"] == "evidence_heuristic" and output["decision_confidence"] is None,
            "Evidence completeness must not be presented as decision probability")
    checked("needs_human" in output and output["limitations"], "Missing handoff or limitations field")
    meta = output["meta"]
    checked(meta["model_calls"] == 0 and meta["cost_usd"] == 0 and not meta["models_used"],
            "Deterministic fixture reported unexpected model usage or API cost")
    source = audit_source_claims(name, args, output, root)
    checked(source["status"] not in {"mismatch", "fixture_invalid"}, f"Retained source claim audit failed: {source}")
    return {"source_audit": source}


def _checks(conditions: dict[str, bool]) -> dict:
    bad = [name for name, passed in conditions.items() if not passed]
    checked(not bad, f"Failed assertions: {', '.join(bad)}")
    return conditions


def _week(n, source):
    return {"value": n, "source": source}


async def authored_workflows(suite: SessionReport):
    # Synthetic buyer-authored cases deliberately chosen outside shipped samples.
    quote_text = (
        "On-site readiness: project weeks 16 to 18\nExpedite premium: USD 12650\n"
        "Valid through: 2026-12-31\nConditions: none"
    )
    source = "Synthetic Riverway supplier quote RX-271, rev C"
    request = {"line_id": "AHU-7", "source": source, "text": quote_text}

    def valid_quote(out):
        option = out["option"]
        assertions = {
            "review_only": out["status"] == "ready_for_review",
            "interval_exact": (option["new_week"], option["new_week_conservative"]) == (16, 18),
            "amount_currency_exact": (option["premium"]["amount"], option["premium"]["currency"]) == (12650, "USD"),
        }
        expected_locators = {"readiness": 1, "premium": 2, "validity": 3, "conditions": 4}
        for field, number in expected_locators.items():
            citation = out["citations"].get(field) or {}
            assertions[f"{field}_exact_document_line_and_sha"] = (
                citation.get("document") == source and citation.get("line") == number
                and citation.get("quote") == quote_text.splitlines()[number - 1]
                and citation.get("sha256") == hashlib.sha256(quote_text.encode()).hexdigest()
            )
        return _checks(assertions)

    quote = await suite.checked_call("preview_expedite", {"request": request}, "novel.quote_exact_sources", valid_quote)
    contradictory = request | {"text": quote_text + "\nExpedite premium: USD 18050"}
    await suite.checked_call("preview_expedite", {"request": contradictory}, "novel.conflicting_quote_abstains", lambda out: _checks({
        "unresolved": out["status"] == "needs_data" and out["option"] is None,
        "premium_conflict_explicit": "premium" in out["issues"] and bool(out["needs_human"]),
    }))
    if quote is not None:
        funds = quote["option"]["premium"]
        requirements = [
            {"id": "freight", "item": "Freight", "source": "Synthetic Riverway RFQ C-4, line 20"},
            {"id": "lift", "item": "Lift", "source": "Synthetic Riverway RFQ C-4, line 26"},
        ]
        line = {"id": "freight", "status": "excluded", "source": "Synthetic RX-271, line 7",
                "add_on": {"ready_by_quoted_date": True,
                           "price": {"amount": 1350, "currency": "USD", "source": "Synthetic truck quote TR-7, row 6"}}}
        await suite.checked_call("level_recovery_quote", {"requirements": requirements,
            "offers": [line, {"id": "lift", "status": "included", "source": "Synthetic RX-271, line 9"}],
            "base_price": funds}, "novel.quote_to_same_scope_cost", lambda out: _checks({
                "cost_exact": out["incremental_cost"] == 14000 and out["currency"] == "USD",
                "quote_source_preserved": funds["source"] in out["price_sources"],
                "matched_scope": {x["status"] for x in out["findings"]} == {"included", "priced_add_on"},
            }))
        await suite.checked_call("level_recovery_quote", {"requirements": requirements, "offers": [line], "base_price": funds},
                                 "novel.omitted_scope_blocks_total", lambda out: _checks({
            "no_total_with_missing_scope": out["incremental_cost"] is None and out["needs_human"] is True,
            "required_line_marked_silent": any(x["requirement"]["id"] == "lift" and x["status"] == "silent"
                                               for x in out["findings"]),
        }))

    basis = "Synthetic Riverway signed installation plan, p3"
    stages = [
        {"id": "offload", "duration": _week(2, basis + " row 4")},
        {"id": "checkout", "duration": _week(4, basis + " row 5"), "depends_on": ["offload"]},
        {"id": "controls", "duration": _week(3, basis + " row 6")},
        {"id": "startup", "duration": _week(1, basis + " row 7"), "depends_on": ["checkout", "controls"]},
    ]
    stage = await suite.checked_call("assess_stage_path", {"stages": stages}, "novel.dag_uses_critical_not_sum", lambda out: _checks({
        "elapsed": out["weeks_after_handoff"] == 7, "exact_critical_branch": set(out["critical_stage_ids"])
        == {"offload", "checkout", "startup"},
    }))
    if stage is not None:
        through = "; ".join(r["source"] for r in stage["stages"] if r["id"] in stage["critical_stage_ids"])
        for week in [19, None]:
            args = {
                "po_lines": [
                    {"line_id": "AHU", "baseline": {"week": 25, "source": "Synthetic Riverway PO 911"},
                     "proposed": {"week": 17, "source": "Synthetic Riverway quote RX-271"}},
                    {"line_id": "VFD", "baseline": {"week": week, "source": "Synthetic Riverway PO 916"}},
                ],
                "post_handoff_weeks": _week(stage["weeks_after_handoff"], through),
            }

            def verify_risk(out, known=week is not None):
                return _checks({
                    "source_handoff": out["post_handoff_weeks"]["source"] == through,
                    "complete_only_if_all_dated": (out["baseline"]["milestone_week"], out["proposed"]["milestone_week"],
                      out["potential_recovery_weeks"]) == ((32, 26, 6) if known else (None, None, None)),
                    "controlling_sibling_or_human": (out["proposed"]["controlling_line_ids"] == ["VFD"] if known
                                                     else any("VFD" in row for row in out["needs_human"])),
                })

            await suite.checked_call("assess_delivery_risk", args,
                                     "novel.stage_to_delivery_risk" if week else "novel.unknown_sibling_blocks_recovery",
                                     verify_risk)

    await suite.checked_call("discover_vendors", {"category": "orthogonal-line 607 static transfer switches"},
                             "novel.no_vendor_registry_abstains", lambda out: _checks({
        "unsupported_leads_absent": out["status"] == "needs_data" and out["candidates"] == [] and bool(out["needs_human"]),
    }))
    invalid_mass = {"section_kg": {"value": 471, "source": "Synthetic carrier sheet, line 3"},
                    "limit_kg": {"value": 500}, "additional_load_kg": {"value": 34, "source": "Synthetic rigging manifest"}}
    await suite.checked_call("check_elevator_load", invalid_mass, "novel.unsourced_payload_limit_invalid",
                             lambda _: {"explicit_tool_error": True}, expect_error=True)


    spec = {"role": "spec", "name": "riverway-spec.txt",
            "text": "Transformer\nRated power (ONAN): not less than 1730 kVA\n"}
    deficient = {"role": "alternate", "name": "riverway-vendor-m.pdf.txt", "revision": "A",
                 "text": "Transformer\nModel: AX-173\nRated capacity: 1720 kVA\n"}
    sufficient = {"role": "alternate", "name": "riverway-vendor-n.pdf.txt", "revision": "B",
                  "text": "Transformer\nModel: AX-173\nRated capacity: 1940 kVA\n"}

    def audit_alternate(out, document, expected_value, expected_verdict):
        row = next(item for item in out["requirements"] if item["field"] == "rated_kva")
        anchors = (("requirement_evidence", spec, "Rated power (ONAN): not less than 1730 kVA"),
                   ("submittal_evidence", document, f"Rated capacity: {expected_value} kVA"))
        return _checks({
            "correct_no_overwrite": row["verdict"] == expected_verdict and row["requirement"] == 1730
                                    and row["submittal_value"] == expected_value,
            "active_spec_and_supplier_fingerprints": all(
                any(e["document"] == doc["name"] and e["sha256"] == hashlib.sha256(doc["text"].encode()).hexdigest()
                    and e["page"] == 1 and e["quote"] == claim for e in row[field])
                    for field, doc, claim in anchors),
        })

    local_case = "novel-riverway-equipment-review"
    await suite.checked_call("check_submittal", {"case_id": local_case, "documents": [spec, deficient]},
                             "novel.single_alt_rating_deviates", lambda out: audit_alternate(out, deficient, 1720, "deviates"))
    for label, order in (("deficit_first", [deficient, sufficient]), ("surplus_first", [sufficient, deficient])):
        await suite.checked_call("check_submittal", {"case_id": local_case, "documents": order},
                                 f"novel.competing_same_role_{label}_must_not_claim_compliance",
                                 lambda _: {"ambiguous_roles_rejected": True}, expect_error=True)
    await suite.checked_call("check_submittal", {"case_id": local_case, "revised_documents": [deficient, sufficient]},
                             "novel.competing_same_role_revisions_rejected",
                             lambda _: {"ambiguous_revisions_rejected": True}, expect_error=True)
    await suite.checked_call("check_submittal", {"case_id": local_case},
                             "novel.rejected_batch_preserves_active_source",
                             lambda out: audit_alternate(out, deficient, 1720, "deviates"))
    await suite.checked_call("check_submittal", {"case_id": local_case, "revised_documents": [sufficient]},
                             "novel.explicit_later_revision_becomes_active",
                             lambda out: audit_alternate(out, sufficient, 1940, "complies"))


def _forecast_history():
    rows = []
    start = date(2024, 1, 5)
    for i in range(27):
        ordered = start + timedelta(days=19 * i)
        delivered = ordered + timedelta(days=32 + i % 5)
        rows.append({"id": f"RWF-{300+i}", "family": "static transfer switch", "region": "midlands",
                     "supplier": "synthetic electrical co", "ordered": ordered.isoformat(),
                     "delivered": delivered.isoformat(), "observed_at": delivered.isoformat(),
                     "source": f"Synthetic outcome ledger 802, row {i+2}", "quoted_days": 22,
                     "quote_observed_at": ordered.isoformat()})
    return rows


def _png():
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(tag, body):
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

    dimension = 24
    return (sig + chunk(b"IHDR", struct.pack(">IIBBBBB", dimension, dimension, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\x00" + b"\xff" * dimension) * dimension)) + chunk(b"IEND", b""))


async def extensions(suite: SessionReport, root: Path, local_media: bool):
    if "forecast_lead_time" in suite.tools:
        history = _forecast_history()
        # Matched same-moment outcomes were not yet available; neither they
        # nor another region can enter fitting/calibration/source records.
        last = history[-1] | {"id": "post-cutoff", "delivered": "2025-08-03", "observed_at": "2025-08-04",
                              "source": "Synthetic unobserved outcome"}
        other = history[-1] | {"id": "other-market", "region": "coast", "source": "Synthetic unrelated outcomes"}
        req = {"family": "static transfer switch", "region": "midlands", "supplier": "synthetic electrical co",
               "as_of": "2025-08-01", "history": [*history, last, other]}
        answer = lambda out: out.get("forecast", out)
        await suite.checked_call("forecast_lead_time", {"request": req}, "rc.forecast_chronological_sources", lambda result:
            _checks({
                "point_is_known_median": answer(result)["estimate_days"] == 34,
                "chronological_interval": answer(result)["interval_days"] == [32, 36],
                "only_known_market_sources": {row["order_id"] for row in answer(result)["source_records"]}
                                             == {row["id"] for row in history},
                "calibration_records_are_traced_and_chronological":
                    len(answer(result)["calibration_source_records"]) == answer(result)["interval_calibration_rows"] == 18
                    and all(row["order_date"] < row["outcome_observed_at"] < req["as_of"]
                            and row["order_id"] in {r["id"] for r in history}
                            for row in answer(result)["calibration_source_records"]),
            }))
        await suite.checked_call("forecast_lead_time", {"request": req | {"supplier": "unsupported", "region": "unknown"}},
                                 "rc.forecast_sparse_abstains", lambda result: _checks({
            "no_estimate_without_comparables": answer(result)["estimate_days"] is None
                                                and answer(result)["interval_days"] is None,
        }))
        alias_id = "duplicate-transport-key"
        repeated = req | {"history": [*req["history"], history[2] | {"id": alias_id}]}
        await suite.checked_call("forecast_lead_time", {"request": repeated}, "rc.forecast_duplicate_outcomes_abstain",
                                 lambda out: _checks({
            "duplicate_is_not_new_independent_support": out["status"] == "possible_duplicate_observations"
                and out["estimate_days"] is None and bool(out["needs_human"])
                and any(set(row["order_ids"]) == {history[2]["id"], alias_id} for row in out["possible_duplicates"]),
        }))

    if "import_project_schedule" in suite.tools:
        filename = "procurement_synthetic_unstarted.xml"
        raw = (root / "tests" / "fixtures" / filename).read_bytes()
        payload = {"filename": filename, "content_base64": base64.b64encode(raw).decode(),
                   "reviewed_calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": []},
                   "calendar_source": "Synthetic scheduling calendar C1, inspected weekdays"}

        def verify_import(result):
            network = result.get("network", result.get("schedule", result))
            rows = network["activities"]
            return _checks({"import_exact_tasks_and_links": [(a["id"], a["duration"], a["predecessors"]) for a in rows]
                           == [("12", 2, []), ("27", 1, ["12"]), ("39", 1, [])],
                           "source_is_input_bytes": all(hashlib.sha256(raw).hexdigest() in row["source"] for row in rows)})

        await suite.checked_call("import_project_schedule", {"request": payload}, "rc.project_xml_exact_import", verify_import)

        await suite.checked_call("import_project_schedule", {"request": payload | {"calendar_source": None}},
                                 "rc.project_xml_missing_calendar_source_abstains", lambda out: _checks({
            "refuses_inferred_calendar": out["status"] == "unsupported_or_invalid" and out["network"] is None
                                         and bool(out["needs_human"]),
        }))
        xer_name = "procurement_synthetic_unstarted.xer"
        xer = (root / "tests" / "fixtures" / xer_name).read_bytes()
        calendar_row = next(line for line in xer.splitlines() if line.startswith(b"%R\t12\tY\tSynthetic 5x8\t"))
        calendar_hash = hashlib.sha256(calendar_row.rsplit(b"\t", 1)[1]).hexdigest()
        xer_review = {
            "calendar_id": "12", "calendar_payload_sha256": calendar_hash, "workday_start_local": "08:00",
            "source": "Synthetic scheduling calendar C1, shutdown reviewed",
            "calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": ["2026-12-09"]},
        }
        xer_args = {"filename": xer_name, "content_base64": base64.b64encode(xer).decode(), "xer_review": xer_review}

        def verify_xer(out):
            rows = out["network"]["activities"]
            return _checks({
                "tasks_not_reconstructed_from_metadata": [(a["id"], a["duration"], a["predecessors"]) for a in rows]
                    == [("101", 2, []), ("102", 1, ["101"]), ("103", 0, ["102"])],
                "original_sha_and_calendar_source": out["source"]["sha256"] == hashlib.sha256(xer).hexdigest()
                     and out["source"]["calendar_source"] == xer_review["source"],
                "caller_calendar_retained": out["network"]["calendar"]["shutdowns"] == ["2026-12-09"],
            })

        await suite.checked_call("import_project_schedule", {"request": xer_args}, "rc.xer_exact_import", verify_xer)

    if "simulate_schedule_risk" in suite.tools:
        tasks = [{"task_id": "ship", "duration_weeks": 3, "source": "Synthetic PO 97 row 2"},
                 {"task_id": "finish", "predecessors": ["ship"], "is_milestone": True, "source": "Synthetic schedule row 8"}]
        payload = {"tasks": tasks, "n_simulations": 8, "deadline_week": 2, "deadline_source": "Synthetic buyer requirement 1"}
        await suite.checked_call("simulate_schedule_risk", {"request": payload}, "rc.schedule_zero_uncertainty_boundary",
                                 lambda out: _checks({
            "exact_deterministic_bound": out["completion"]["p50"] == out["milestones"]["finish"]["p90"] == 3,
            "known_deadline_miss": out["prob_on_time"] == 0,
            "provenance": set(out["task_sources"].values()) == {r["source"] for r in tasks},
            "not_authoritative": out["status"] == "needs_human",
        }))

    if "link_procurement_records" in suite.tools:
        records = [{"record_id": "RK-113", "system": "erp", "equipment_tag": "AHU-X94", "serial_number": "A122840",
                    "source": "Synthetic Riverway ERP, row 113"},
                   {"record_id": "RK-114", "system": "submittal", "equipment_tag": "AHU-X94", "serial_number": "A122840",
                    "source": "Synthetic Riverway submittal p3"},
                   {"record_id": "RK-212", "system": "schedule", "equipment_tag": "AHU-W07", "serial_number": "K223992",
                    "source": "Synthetic Riverway schedule activity W07"}]

        def verify_link(out):
            groups = [({r["record_id"] for r in g["records"]}, g) for g in out["groups"]]
            linked = [group for ids, group in groups if ids == {"RK-113", "RK-114"}]
            return _checks({"correct_linked_pair": len(linked) == 1 and linked[0]["status"] == "review_link",
                            "no_unrelated_join": any(ids == {"RK-212"} and g["status"] == "unlinked" for ids, g in groups),
                            "both_original_locations": len(linked) == 1 and any(
                                {r["left_source"], r["right_source"]} == {records[0]["source"], records[1]["source"]}
                                for r in linked[0]["evidence"]) and bool(out["needs_human"])})

        scope = "Synthetic Riverway Case 901"
        await suite.checked_call("link_procurement_records", {"request": {"scope": scope, "records": records}},
                                 "rc.cross_system_exact_link", verify_link)
        changed = records[1] | {"serial_number": "A122841"}
        await suite.checked_call("link_procurement_records",
                                 {"request": {"scope": scope, "records": [records[0], changed]}},
                                 "rc.conflicting_serials_no_silent_merge", lambda out: _checks({
            "conflict_requires_review": len(out["groups"]) == 1 and out["groups"][0]["status"] == "conflict"
                                        and out["groups"][0]["conflicts"] and bool(out["needs_human"]),
        }))

    if "discover_public_vendors" in suite.tools:
        await suite.checked_call("discover_public_vendors", {"request": {"category": "transformer", "offline": True}},
                                 "rc.public_vendors_offline", lambda out: _checks({
            "offline_without_candidates": out["status"] == "unavailable_offline" and not out["candidates"],
        }))
    if "track_site_video" in suite.tools:
        await suite.checked_call("track_site_video", {"path": "../outside.mp4"},
                                 "rc.site_video_rejects_traversal", lambda _: None, expect_error=True)
    if "ingest_site_media" in suite.tools:
        await suite.checked_call("ingest_site_media", {"request": {"transcripts": [
            {"file": "site.txt", "text": "The doorway is 900 mm wide."},
        ]}}, "rc.site_media_transcript", lambda out: _checks({
            "sourced_measurement_requires_review": any(
                fact["value"] == 900 and fact["unit"] == "mm" and fact["file"] == "site.txt"
                and "900 mm" in fact["quote"] and fact["needs_human"] for fact in out["facts"]
            ),
        }))

    if local_media:
        png = _png()
        args = {"request": {"media": {"kind": "photo", "filename": "blank.png",
                                      "content_base64": base64.b64encode(png).decode(),
                                      "analyze_objects_and_pose": False}}}
        await suite.checked_call("ingest_jobsite_media", args, "rc.media_blank_never_invents_observations", lambda out:
            _checks({"raw_source_digest": out["sources"][0]["sha256"] == hashlib.sha256(png).hexdigest(),
                     "review_only": out["needs_human"] and not out["authoritative_use"],
                     "no_false_transcript": not out["observations"]}))


def revision(root: Path) -> dict:
    def git(*args):
        p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False, timeout=12)
        return p.stdout.strip() if not p.returncode else None

    return {"head_sha": git("rev-parse", "HEAD"), "working_tree_dirty": bool(git("status", "--porcelain"))}


def fixture_hashes(root: Path) -> dict:
    files = [
        root / "samples/buyer/commercial-bids.json", root / "samples/vendor/discovery-request.json",
        root / "samples/vendor/prequalification-request.json",
        *sorted(path for path in (root / "samples/buyer/target-tradeoff").iterdir() if path.is_file()),
    ]
    return {str(file.relative_to(root)): hashlib.sha256(file.read_bytes()).hexdigest() for file in files}


def _summary(rows: list[dict]) -> dict:
    times = sorted(row["wall_ms"] for row in rows if row["passed"] and row.get("wall_ms") is not None)
    cost_rows = [row for row in rows if row["passed"] and row.get("cost_usd") is not None]
    source_audits = [row["checks"]["source_audit"] for row in rows if row.get("checks", {}).get("source_audit")]
    claims = [claim for audit in source_audits for claim in audit["claims"]]
    return {
        "passed_calls": sum(row["passed"] for row in rows), "attempted_calls": len(rows),
        "latency_sample_count": len(times),
        "p50_wall_ms": statistics.median(times) if times else None,
        "p95_wall_ms_nearest_rank": times[(len(times) * 95 + 99) // 100 - 1] if times else None,
        "maximum_wall_ms": times[-1] if times else None,
        "cost_telemetry_available_for_calls": len(cost_rows), "model_api_usd_on_reported_calls": sum(x["cost_usd"] for x in cost_rows),
        "fixture_claims_supported": sum(x["status"] == "supported" for x in claims),
        "fixture_claims_checked": len(claims), "baseline_tools_without_retained_source_claim_mappings":
            sum(r["status"] == "unavailable" for r in source_audits),
    }


async def run_suite(root: Path, *, include_extensions=True, strict_registry=False, local_media=False,
                    python: str | None = None, require_tools: set[str] | None = None) -> dict:
    root = root.resolve()
    env_keys = {"PATH", "HOME", "LANG", "LC_ALL", "TZ", "SYSTEMROOT", "WINDIR", "TMP", "TMPDIR", "TEMP"}
    env = {key: val for key, val in os.environ.items() if key in env_keys}
    env.update({"PHAROS_DB": ":memory:", "PHAROS_LLM_PROVIDER": "none",
                "PHAROS_NATIVE_MEDIA": "local" if local_media else "disabled"})
    server = StdioServerParameters(command=python or sys.executable, args=["-m", "pharos.server"],
                                   cwd=str(root), env=env)
    rows: list[dict] = []
    starting_revision = revision(root)
    async with stdio_client(server) as (read, write), ClientSession(read, write) as client:
        initialized = await client.initialize()
        tools = {}
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor)
            for item in page.tools:
                checked(item.name not in tools, f"Tool listed twice: {item.name}")
                tools[item.name] = item
            if page.nextCursor is None:
                break
            checked(page.nextCursor != cursor, "MCP tool listing cursor repeated")
            cursor = page.nextCursor
        suite = SessionReport(client, tools, rows, strict_registry=strict_registry)
        inputs = baseline_inputs(root)
        checked(set(inputs) == BASELINE_TOOLS, "Missing or surplus frozen baseline fixture")
        for name, args in inputs.items():
            await suite.checked_call(name, args, "frozen." + name,
                                     lambda out, n=name, a=args: buyer_contract(n, a, root, out))
        await authored_workflows(suite)
        if include_extensions:
            await extensions(suite, root, local_media)
        seen = {row["tool"] for row in rows}
        unexercised = sorted(set(tools) - seen)
        required_missing = sorted((require_tools or set()) - set(tools))
        passed = (all(row["passed"] for row in rows) and not required_missing
                  and not (strict_registry and unexercised))
        return {
            "revision": starting_revision, "revision_after_run": revision(root), "transport": "MCP stdio/subprocess (official Python SDK)",
            "protocol": initialized.protocolVersion, "tools_listed": sorted(tools), "listed_unexercised_tools": unexercised,
            "required_tools_missing": required_missing, "passed": passed, "fixture_sha256": fixture_hashes(root),
            "frozen_arguments_sha256": digest(inputs), "summary": _summary(rows), "calls": rows,
        }


def _label_comparison(before, after):
    before_cases = {r["case"]: r for r in before["calls"]}
    after_cases = {r["case"]: r for r in after["calls"]}
    names = sorted(before_cases.keys() & after_cases.keys())
    pairs = [name for name in names if before_cases[name].get("inputs_sha256") == after_cases[name].get("inputs_sha256")]
    return {
        "identical_baseline_fixture_hashes": before["fixture_sha256"] == after["fixture_sha256"],
        "identical_frozen_arguments": before["frozen_arguments_sha256"] == after["frozen_arguments_sha256"],
        "common_input_cases": len(pairs), "common_before_passed": sum(before_cases[n]["passed"] for n in pairs),
        "common_after_passed": sum(after_cases[n]["passed"] for n in pairs),
        "regressions": [n for n in pairs if before_cases[n]["passed"] and not after_cases[n]["passed"]],
        "fixes": [n for n in pairs if after_cases[n]["passed"] and not before_cases[n]["passed"]],
        "new_rc_attempts": sorted(after_cases.keys() - before_cases.keys()),
        "common_case_input_drift": sorted(set(names) - set(pairs)),
    }


def _runtime_host() -> dict:
    cpu_model = platform.processor() or None
    interfaces = None
    try:
        if not cpu_model:
            cpu_model = next(
                (line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                 if line.startswith("model name") and ":" in line), None,
            )
        interfaces = sorted({line.split(":", 1)[0].strip()
                             for line in Path("/proc/net/dev").read_text().splitlines()[2:] if ":" in line})
    except OSError:
        pass
    return {"machine": platform.machine(), "cpu_model": cpu_model, "logical_cpus": os.cpu_count(),
            "system": platform.platform(), "python": platform.python_version(),
            "visible_network_interfaces": interfaces,
            "observed_loopback_only": interfaces == ["lo"] if interfaces is not None else None}


async def _run(args):
    runtime_host = _runtime_host()
    if args.require_loopback_only and runtime_host["observed_loopback_only"] is not True:
        raise RuntimeError("Loopback-only check failed; run in an isolated network namespace to request this evidence.")
    after = await run_suite(args.root, strict_registry=args.strict_registry, local_media=args.local_media,
                            require_tools=set(args.require_tool or []))
    report = {
        "method": "Bundled 14-tool contract and mapped source audit plus novel synthetic integration checks.",
        "hardware": runtime_host,
        "limitations": [
            "Bundled fixtures are known repository samples; novel fixtures are author-generated and not independent labels.",
            "Field types and locator integrity do not establish source authority or real-life prediction validity.",
            "Wall-call latency includes MCP overhead but excludes provisioning and initialization. P95 describes this mixed sample, not throughput.",
            "Zero model API fees only on instrumented deterministic calls. Inference hardware, hosting and setup are not free.",
            "Stdio is not a production hosted deployment or live Amber interoperability.",
        ],
        "candidate": after,
    }
    if args.baseline_root:
        before = await run_suite(args.baseline_root, local_media=args.local_media, python=args.baseline_python)
        report["baseline"] = before
        report["paired"] = _label_comparison(before, after)
    args.json_report.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    print(json.dumps({key: val for key, val in after.items() if key not in {"calls", "fixture_sha256"}}, indent=2))
    return 0 if after["passed"] and not report.get("paired", {}).get("regressions") else 1


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=ROOT)
    cli.add_argument("--baseline-root", type=Path)
    cli.add_argument("--baseline-python")
    cli.add_argument("--require-tool", action="append")
    cli.add_argument("--strict-registry", action="store_true")
    cli.add_argument("--local-media", action="store_true")
    cli.add_argument("--require-loopback-only", action="store_true")
    cli.add_argument("--json-report", type=Path, required=True)
    return asyncio.run(_run(cli.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
