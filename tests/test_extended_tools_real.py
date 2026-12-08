"""The four formerly-stubbed extended tools run real implementations through the registered MCP path."""
from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import pytest
from mcp.server.fastmcp import FastMCP

from pharos.specialists_extended import ContractViolationError, register_extended_mcp_tools, verify_track03_contracts


def call(tool: str, payload: dict, sources: list | None = None) -> dict:
    mcp = FastMCP("RealExtendedTest")
    register_extended_mcp_tools(mcp)
    args: dict = {"payload": payload}
    if sources is not None:
        args["sources"] = sources
    _, structured = asyncio.run(mcp.call_tool(tool, args))
    verify_track03_contracts(structured)
    json.dumps(structured, allow_nan=False)
    assert structured["status"] != "unavailable"
    return structured


def ms(*rows):
    return [{"label": l, "percentage": p, "month_offset": m} for l, p, m in rows]


def test_npv_and_tco_rank_vendors_with_numbers():
    res = call("evaluate_bid_tco_npv", {
        "annual_wacc": 0.10,
        "cashflow_bids": [
            {"vendor": "Alpha", "total_price": "1000000.00", "currency": "USD",
             "milestones": ms(("PO", 30, 0), ("Delivery", 60, 12), ("Final", 10, 18))},
            {"vendor": "Beta", "total_price": "1000000.00", "currency": "USD",
             "milestones": ms(("PO", 100, 0))},
        ],
        "tco_bids": [
            {"vendor": "Alpha", "capex_price": "900000", "currency": "USD", "no_load_loss_kw": 2.0,
             "load_loss_kw": 10.0, "annual_maintenance_cost": "5000"},
            {"vendor": "Beta", "capex_price": "850000", "currency": "USD", "no_load_loss_kw": 4.0,
             "load_loss_kw": 14.0, "annual_maintenance_cost": "9000"},
        ],
        "tco_parameters": {"evaluation_years": 10, "annual_wacc": 0.0,
                           "no_load_loss_capitalization_per_kw": 5000, "load_loss_capitalization_per_kw": 1000},
    })
    assert res["status"] == "needs_human" and res["needs_human"] and res["confidence"] < 0.7
    assert res["data"]["calculation_basis"] == "indicative"
    npv = res["data"]["cashflow_npv"]
    assert npv["ranked_vendors_by_npv"] == ["Alpha", "Beta"]  # later payments discount to lower PV
    alpha = next(r for r in npv["results"] if r["vendor"] == "Alpha")
    assert float(alpha["npv_total"]) < 1_000_000 and float(alpha["nominal_total"]) == 1_000_000
    assert float(alpha["weighted_avg_payment_month"]) == 9.0
    tco = res["data"]["tco"]
    # Alpha: 900000 + 2*5000 + 10*1000 + 5000*10 = 970000; Beta: 850000 + 20000 + 14000 + 90000 = 974000
    totals = {r["vendor"]: float(r["total_tco"]) for r in tco["results"]}
    assert totals == {"Alpha": 970000.0, "Beta": 974000.0}
    assert tco["lowest_tco_vendor"] == "Alpha"
    assert res["sources"] == []
    assert res["data"]["input_provenance"]["/annual_wacc"] == {
        "value": 0.10, "status": "caller_stated", "source_index": None,
    }


def test_tco_keeps_caller_sources():
    src = [{"document": "bid_alpha.pdf", "page": 2, "quote": "Total 900,000 USD"}]
    res = call("evaluate_bid_tco_npv", {
        "tco_bids": [{"vendor": "Alpha", "capex_price": "900000", "currency": "USD"}]}, src)
    assert res["sources"] == src
    assert res["data"]["input_provenance"]["/tco_bids/0/capex_price"]["status"] == "caller_stated"
    assert res["data"]["input_provenance"]["/tco_bids/0/no_load_loss_kw"]["status"] == "model_default"


def test_npv_tco_accept_value_bound_source_references_and_reject_incomplete_provenance():
    tco_bid = {"vendor": "Alpha", "currency": "USD", "capex_price": "900000", "no_load_loss_kw": 2,
               "load_loss_kw": 10, "energy_consumption_kw": 0, "annual_maintenance_cost": "5000",
               "spares_package_cost": "0", "installation_and_freight_cost": "0"}
    params = {"evaluation_years": 10, "annual_wacc": 0.1, "no_load_loss_capitalization_per_kw": 5000,
              "load_loss_capitalization_per_kw": 1000, "electricity_rate_per_kwh": 0,
              "annual_operating_hours": 8760, "load_factor": 0.75}
    payload = {"annual_wacc": 0.1, "cashflow_bids": [
        {"vendor": "Alpha", "total_price": "900000", "currency": "USD",
         "milestones": ms(("Delivery", 100, 12))}],
        "tco_bids": [tco_bid], "tco_parameters": params}
    refs = [
        ("/annual_wacc", 0.1, "Approved WACC is 10%."),
        ("/cashflow_bids/0/total_price", "900000", "Price is USD 900,000."),
        ("/cashflow_bids/0/currency", "USD", "Price is USD 900,000."),
        ("/cashflow_bids/0/milestones/0/percentage", 100, "100% due at delivery."),
        ("/cashflow_bids/0/milestones/0/month_offset", 12, "Payment due 12 months after PO."),
        *((f"/tco_bids/0/{key}", value, f"{key}: {value}") for key, value in tco_bid.items() if key != "vendor"),
        *((f"/tco_parameters/{key}", value, f"{key}: {value}") for key, value in params.items()),
    ]
    srcs = [{"input_path": path, "value": value, "document": "bid-and-cost-basis.pdf", "page": 2, "quote": quote}
            for path, value, quote in refs]
    res = call("evaluate_bid_tco_npv", payload, srcs)
    assert res["status"] == "ok" and not res["needs_human"]
    data = res["data"]
    assert data["calculation_basis"] == "source_linked"
    deps = data["derived_dependencies"]
    assert set(deps["/cashflow_npv/results/0/npv_total"]) == {r[0] for r in refs[:5]}
    assert "/tco_bids/0/load_loss_kw" in deps["/tco/results/0/loss_capitalization_cost"]
    assert "/tco_parameters/annual_wacc" in deps["/tco/results/0/pv_maintenance_cost"]

    wrong = [srcs[0] | {"quote": "Approved WACC is 5%."}, *srcs[1:]]
    indicative = call("evaluate_bid_tco_npv", payload, wrong)
    assert indicative["needs_human"] and indicative["data"]["input_provenance"]["/annual_wacc"]["status"] == "caller_stated"
    with pytest.raises(ContractViolationError, match="require indicative review"):
        verify_track03_contracts(indicative | {"status": "ok", "confidence": 0.9, "needs_human": False})

    tampered = deepcopy(res)
    tampered["data"]["input_provenance"]["/annual_wacc"]["source_index"] = 1
    with pytest.raises(ContractViolationError, match="Invalid source"):
        verify_track03_contracts(tampered)
    tampered = deepcopy(res)
    del tampered["data"]["derived_dependencies"]["/cashflow_npv/results/0/npv_total"]
    with pytest.raises(ContractViolationError, match="dependency map"):
        verify_track03_contracts(tampered)


def test_tco_invalid_payloads_return_structured_errors():
    for payload in ({}, {"tco_bids": [{"vendor": "X"}]},
                    {"cashflow_bids": [{"vendor": "A", "total_price": "10", "currency": "USD",
                                        "milestones": ms(("PO", 50, 0))}], "annual_wacc": 0.1},
                    {"tco_bids": [{"vendor": "A", "capex_price": "1", "currency": "USD"},
                                  {"vendor": "B", "capex_price": "1", "currency": "EUR"}]}):
        res = call("evaluate_bid_tco_npv", payload, [{"document": "x.pdf", "quote": "q"}])
        assert res["status"] == "error" and res["needs_human"] is True
        assert res["data"]["error"] == "INVALID_INPUT" and res["data"]["structured_error"]["code"] == "INVALID_INPUT"
        assert res["sources"] == [{"document": "x.pdf", "quote": "q"}]


SPEC = "SECTION 26 12 19\nTransformers shall comply with IEEE C57.12.00-2015 and ANSI C57.12.90-2010.\n"
SUBMITTAL = ("Transformer data sheet\nUnit complies with IEEE C57.12.00-2010.\n"
             "Plazo de entrega: 40 semanas. Frecuencia nominal 60 Hz.\n")


def test_standards_version_mismatch_and_multilingual_review():
    res = call("check_standards_and_multilingual", {"documents": [
        {"name": "spec.txt", "role": "spec", "text": SPEC},
        {"name": "submittal.txt", "role": "submittal", "text": SUBMITTAL},
    ]})
    # A version_mismatch conflict is never reported as "ok" (old expectation contradicted its own finding).
    assert res["status"] == "needs_human" and res["needs_human"] is True and res["human_handoff_reason"]
    spec_doc, sub_doc = res["data"]["documents"]
    assert any("C57.12.00" in cid for cid in spec_doc["canonical_ids"])
    kinds = {f["kind"] for f in res["data"]["findings"]}
    assert "version_mismatch" in kinds
    mismatch = next(f for f in res["data"]["findings"] if f["kind"] == "version_mismatch")
    assert mismatch["spec_standard"]["year"] == "2015" and mismatch["submittal_standard"]["year"] == "2010"
    assert res["data"]["multilingual_review_required"] is True
    assert sub_doc["multilingual_terms"] and "es" in sub_doc["languages"]
    assert any(s.get("document") == "spec.txt" and "2015" in s["quote"] and s["sha256"] for s in res["sources"])


def test_standards_matching_editions_pass_without_handoff():
    text = "Equipment shall comply with IEEE C57.12.00-2015.\n"
    res = call("check_standards_and_multilingual", {"documents": [
        {"name": "spec.txt", "role": "spec", "text": text},
        {"name": "sub.txt", "role": "submittal", "text": "Offered unit complies with IEEE C57.12.00-2015.\n"}]})
    assert res["status"] == "ok" and res["needs_human"] is False and res["confidence"] >= 0.9
    assert res["data"]["findings"] == []


@pytest.mark.parametrize(("clause", "statement"), [
    ("Offered unit does not comply with IEEE C57.12.00-2015.", "negated"),
    ("Offered unit is not in accordance with IEEE C57.12.00-2015.", "negated"),
    ("Exception taken to IEEE C57.12.00-2015.", "negated"),
    ("Deviation from IEEE C57.12.00-2015 is declared.", "negated"),
    ("Offered unit complies with IEEE C57.12.00-2015, except as noted.", "qualified"),
])
def test_standards_matching_edition_with_supplier_deviation(clause, statement):
    res = call("check_standards_and_multilingual", {"documents": [
        {"name": "spec.txt", "role": "spec", "text": "Equipment shall comply with IEEE C57.12.00-2015."},
        {"name": "sub.txt", "role": "submittal", "text": f"Supplier statement. {clause} See attached schedule."},
    ]})
    assert res["status"] == "needs_human" and res["needs_human"] is True
    finding, = res["data"]["findings"]
    assert finding["kind"] == "deviation"
    assert finding["submittal_standard"]["statement"] == statement
    assert finding["submittal_standard"]["quote"] == clause
    assert any(s["quote"] == clause and s["document"] == "sub.txt" for s in res["sources"])


@pytest.mark.parametrize("supplier_text", [None, "Transformer data sheet. Reference: IEEE C57.12.00-2015."])
def test_standards_missing_supplier_statement_is_held(supplier_text):
    docs = [{"name": "spec.txt", "role": "spec", "text": "Equipment shall comply with IEEE C57.12.00-2015."}]
    if supplier_text is not None:
        docs.append({"name": "sub.txt", "role": "submittal", "text": supplier_text})
    res = call("check_standards_and_multilingual", {"documents": docs})
    assert res["status"] == "needs_data" and res["needs_human"] is True
    assert "no supplier statement" in res["human_handoff_reason"].lower()
    assert res["data"]["findings"]


def test_standards_invalid_input_is_structured():
    for payload, code in (({}, "MISSING_DOCUMENT"),
                          ({"documents": [{"name": "a.txt"}]}, "MISSING_DOCUMENT"),
                          ({"documents": [{"name": "a.pdf", "content_b64": "***"}]}, "UNREADABLE_DOCUMENT"),
                          ({"documents": "nope"}, "INVALID_INPUT")):
        res = call("check_standards_and_multilingual", payload)
        assert res["status"] == "error" and res["data"]["error"] == code


def test_standards_without_references_needs_data():
    res = call("check_standards_and_multilingual",
               {"documents": [{"name": "memo.txt", "text": "Please deliver on Tuesday."}]})
    assert res["status"] == "needs_data" and res["needs_human"] is True


QUOTE = "Transformer 2500 kVA, lead time 40 weeks"
DECISION = {
    "case_id": "CASE-7",
    "recommendation": "Award to Alpha Power",
    "vendor": "Alpha Power",
    "evidence": [{"document": "approval.txt", "page": 1, "quote": "Award to Alpha Power"}],
    "requirement_checks": [{"label": "lead_time", "submittal_evidence": [
        {"document": "alpha_quote.txt", "page": 1, "quote": QUOTE}]}],
}


def test_provenance_graph_and_clean_audit():
    res = call("trace_decision_provenance", {
        "decision": DECISION,
        "source_texts": {"alpha_quote.txt": f"Alpha Power quotation\n{QUOTE}\n",
                         "approval.txt": "Award to Alpha Power"},
    })
    assert res["status"] == "ok" and res["needs_human"] is False
    assert res["data"]["acyclic"] is True and res["data"]["fabrication_audit"]["passed"] is True
    assert any(n["kind"] == "source_document" and n["document"] == "alpha_quote.txt"
               for n in res["data"]["graph"]["nodes"])
    assert any(s.get("quote") == QUOTE for s in res["sources"])


def test_provenance_flags_quote_missing_from_source():
    res = call("trace_decision_provenance", {
        "decision": DECISION,
        "source_texts": {"alpha_quote.txt": "Alpha Power quotation. Lead time 10 weeks.",
                         "approval.txt": "Award to Alpha Power"},
    })
    audit = res["data"]["fabrication_audit"]
    assert audit["passed"] is False and audit["unanchored_count"] >= 1
    assert res["needs_human"] is True and res["confidence"] < 0.7


def test_provenance_invalid_input():
    for payload in ({}, {"decision": "x"}, {"decision": {"a": 1}, "source_texts": {"a": 5}}):
        res = call("trace_decision_provenance", payload)
        assert res["status"] == "error" and res["data"]["error"] == "INVALID_INPUT"


@pytest.mark.parametrize("support", ["unrelated", "wrong_document", "supported"])
def test_provenance_switch_needs_evidence_for_every_claim(support):
    switch = "Switch to Alpha Power in week 12 at USD 15,000"
    lift = "Lift log: elevator inspection completed."
    locator = {"document": "lift-log.txt", "page": 1, "quote": lift}
    texts = {"lift-log.txt": lift, "approval.txt": switch}
    if support == "supported":
        locator = {"document": "approval.txt", "page": 1, "quote": switch}
    elif support == "wrong_document":
        locator["quote"] = switch
    res = call("trace_decision_provenance", {
        "decision": {"case_id": "switch", "recommendation": switch},
        "source_texts": texts,
    }, sources=[locator])
    audit = res["data"]["fabrication_audit"]
    supported = support == "supported"
    assert res["status"] == ("ok" if supported else "needs_human")
    assert res["needs_human"] is not supported
    assert res["confidence"] == (0.9 if supported else 0.3)
    assert audit["passed"] is supported
    assert audit["checked_claims"] == len(audit["claim_results"]) == 4
    assert {row["category"] for row in audit["claim_results"]} == {"action", "vendor", "milestone", "cost"}
    assert all(row["supported"] is supported for row in audit["claim_results"])
    assert all(bool(row["citations"]) is supported for row in audit["claim_results"])


def test_provenance_locator_without_material_claims_is_held():
    locator = {"document": "lift-log.txt", "page": 1, "quote": "Elevator inspection completed."}
    res = call("trace_decision_provenance", {
        "decision": {"case_id": "empty"}, "source_texts": {"lift-log.txt": locator["quote"]},
    }, sources=[locator])
    assert res["status"] != "ok" and res["needs_human"] and res["confidence"] <= 0.3
    assert res["data"]["fabrication_audit"]["checked_claims"] == 0


def test_adjudication_packet_is_bound_to_payload_and_blocks_auto_approval():
    decision = {"case_id": "CASE-7", "status": "needs_engineer",
                "findings": [{"severity": "critical", "label": "needs_engineer",
                              "title": "Seismic rating unverified", "message": "No IBC certificate supplied",
                              "evidence": [{"document": "alpha_quote.txt", "page": 1, "quote": QUOTE}]}]}
    res = call("create_adjudication_packet", {
        "case_id": "CASE-7", "target_role": "engineer_of_record", "decision_payload": decision,
        "evidence_records": [{"evidence_id": "q1", "kind": "quote", "issued_date": "2026-01-01", "vendor": "Alpha Power"}],
        "as_of_date": "2026-12-01",
    })
    assert res["status"] == "ok" and res["needs_human"] is True
    packet = res["data"]["packet"]
    assert packet["status"] == "pending" and packet["auto_approval_blocked"] is True
    assert len(packet["payload_digest"]) == 64
    from pharos.adjudication import compute_payload_digest
    assert packet["payload_digest"] == compute_payload_digest(decision)
    assert res["data"]["evidence_freshness"]["items"][0]["status"] == "expired"
    assert res["data"]["auto_approval_blocked"] is True
    assert any(s.get("sha256") == packet["payload_digest"] for s in res["sources"])


def test_adjudication_invalid_input():
    for payload in ({}, {"case_id": "C", "target_role": "janitor", "decision_payload": {}},
                    {"case_id": "C", "target_role": "planner", "decision_payload": []},
                    {"case_id": "C", "target_role": "planner", "decision_payload": {},
                     "evidence_records": [{"evidence_id": "e", "kind": "quote"}]}):
        res = call("create_adjudication_packet", payload)
        assert res["status"] == "error" and res["data"]["error"] == "INVALID_INPUT" and res["needs_human"] is True
