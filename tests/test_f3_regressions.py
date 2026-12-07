"""Judge-audit regressions: natural-wording prequalification, standards status, confidence cap, derived claims."""
from __future__ import annotations

import copy
from pathlib import Path

from pharos import extended_adapters as ext
from pharos.provenance import run_fabrication_audit
from pharos.vendors import (PrequalificationRequest, VendorDiscoveryRequest, discover_vendors,
                            prequalify_vendor)

NAME = "Harbor Ridge Electrical Contractors LLC"
DOCS = ["Secretary of State registration", "Electrical license", "Insurance certificate GL",
        "Audited statements FY2025", "Safety summary", "Disclosure letter", "ISO certificate"]


def natural_request() -> dict:
    def doc(i, page=1):
        return {"document": DOCS[i], "page": page}

    return {
        "packet": {
            "legal_name": NAME, "packet_source": "vendor onboarding pack", "as_of": "2026-12-01",
            "documents": DOCS,
            "legal": {"legal_name": NAME, "registration_id": "OH-5530921", "jurisdiction": "Ohio", "status": "active",
                      "evidence": {**doc(0), "quote": f"{NAME} · Status: Active · Ohio · Registration OH-5530921"}},
            "licenses": [{"number": "OH-EC-90417", "jurisdiction": "Ohio", "expires_on": "2027-08-31", "holder": NAME,
                          "evidence": {**doc(1), "quote": "Ohio electrical contractor license OH-EC-90417, valid through 2027-08-31"}}],
            "insurance": [{"coverage": "general_liability", "carrier": "Lakeshore Mutual", "limit": 3_000_000,
                           "currency": "USD", "expires_on": "2027-05-31", "holder": NAME,
                           "evidence": {**doc(2), "quote": "Commercial general liability: USD 3 million per occurrence; policy expires 2027-05-31"}}],
            "safety": {"emr": 0.9, "trir": 1.1,
                       "evidence": {**doc(4), "quote": "EMR 0.90 · TRIR 1.1"}},
            "financial": {"annual_revenue": 48_000_000, "bonding_capacity": 15_000_000, "currency": "USD", "fiscal_year": 2025,
                          "evidence": {**doc(3), "quote": "FY2025 audited revenue USD 48,000,000 · Surety bonding capacity USD 15 million"}},
            "litigation": {"disclosures": [],
                           "evidence": {**doc(5), "quote": "There is no pending litigation or disclosure matters."}},
            "certifications": [{"name": "ISO 9001", "expires_on": "2027-09-30", "holder": NAME, "certificate_id": "Q-77120",
                                "evidence": {**doc(6), "quote": "Certified to ISO 9001:2015 · Certificate Q-77120 · Expires 2027-09-30"}}],
        },
        "requirements": {
            "license_jurisdictions": ["Ohio"],
            "insurance": [{"coverage": "general_liability", "minimum_limit": 2_000_000, "currency": "USD"}],
            "max_emr": 1.0, "max_trir": 2.0, "min_annual_revenue": 25_000_000, "min_bonding_capacity": 10_000_000,
            "currency": "USD", "required_certifications": ["ISO 9001"],
        },
    }


def run(payload):
    out = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    return out, {c.key: c.status for c in out.criteria}


def test_natural_complete_packet_reaches_pass():
    out, statuses = run(natural_request())
    assert statuses["financial:revenue"] == "pass", statuses
    assert statuses["financial:bonding"] == "pass", statuses
    assert statuses["insurance:general_liability"] == "pass", statuses
    assert statuses["license:Ohio"] == "pass", statuses
    assert out.status == "pass", statuses
    assert out.needs_human and out.confidence < 1.0 and "Capped at" in out.confidence_basis


def test_low_revenue_with_number_in_quote_fails_not_needs_data():
    payload = natural_request()
    fin = payload["packet"]["financial"]
    fin["annual_revenue"] = 12_000_000
    fin["evidence"]["quote"] = "FY2025 audited revenue USD 12 million · Surety bonding capacity USD 15 million"
    out, statuses = run(payload)
    assert statuses["financial:revenue"] == "fail"
    assert out.status == "fail"


def test_revenue_number_not_in_quote_is_needs_data():
    payload = natural_request()
    payload["packet"]["financial"]["evidence"]["quote"] = "FY2025 audited revenue USD 61,000,000 · Surety bonding capacity USD 15 million"
    _, statuses = run(payload)
    assert statuses["financial:revenue"] == "needs_data"


def test_revenue_in_other_currency_is_not_accepted():
    payload = natural_request()
    payload["packet"]["financial"]["evidence"]["quote"] = "FY2025 audited revenue EUR 48,000,000 · Surety bonding capacity USD 15 million"
    _, statuses = run(payload)
    assert statuses["financial:revenue"] == "needs_data"


def test_low_insurance_with_number_in_quote_fails():
    payload = natural_request()
    rec = payload["packet"]["insurance"][0]
    rec["limit"] = 1_000_000
    rec["evidence"]["quote"] = "Commercial general liability: USD 1 million per occurrence; policy expires 2027-05-31"
    out, statuses = run(payload)
    assert statuses["insurance:general_liability"] == "fail"
    assert out.status == "fail"


def test_expired_license_fails():
    payload = natural_request()
    lic = payload["packet"]["licenses"][0]
    lic["expires_on"] = "2026-03-31"
    lic["evidence"]["quote"] = "Ohio electrical contractor license OH-EC-90417, valid through 2026-03-31"
    out, statuses = run(payload)
    assert statuses["license:Ohio"] == "fail" and out.status == "fail"


def test_missing_item_is_needs_data():
    payload = natural_request()
    payload["packet"]["insurance"] = []
    out, statuses = run(payload)
    assert statuses["insurance:general_liability"] == "needs_data"
    assert out.status == "needs_data"


def test_holder_relaxation_requires_structured_holder_and_own_document():
    payload = natural_request()
    other = copy.deepcopy(payload)
    other["packet"]["licenses"][0]["holder"] = "Different Builders Inc"
    assert run(other)[1]["license:Ohio"] != "pass"
    foreign = copy.deepcopy(payload)
    foreign["packet"]["licenses"][0]["evidence"]["document"] = "Unlisted scan"
    assert run(foreign)[1]["license:Ohio"] != "pass"
    named_other = copy.deepcopy(payload)
    named_other["packet"]["licenses"][0]["evidence"]["quote"] = (
        "Ohio electrical contractor license OH-EC-90417 issued to Different Builders Inc, valid through 2027-08-31")
    assert run(named_other)[1]["license:Ohio"] != "pass"


def test_confidence_is_capped_when_anything_is_outstanding():
    payload = natural_request()
    payload["packet"]["insurance"] = []
    out, _ = run(payload)
    assert out.confidence < 1.0 and "Capped at" in out.confidence_basis


def test_discovery_confidence_is_capped_below_one_and_basis_documented():
    request = VendorDiscoveryRequest.model_validate_json(
        (Path(__file__).resolve().parents[1] / "samples" / "vendor" / "discovery-request.json").read_text(encoding="utf-8"))
    out = discover_vendors(request)
    assert out.candidates and out.needs_human
    assert out.confidence < 1.0
    assert "Capped at" in out.confidence_basis and "citation coverage" in out.confidence_basis


# ------------------------------------------------------------ standards status

SPEC = "Transformers shall comply with IEEE C57.12.00-2015.\nIEC 60076-1 applies.\n"
ALT_OLD = "Offered units are manufactured to IEEE C57.12.00-2010.\nIEC 60076-1 compliant.\n"


def standards(spec, alt):
    return ext.check_standards_and_multilingual({"documents": [
        {"name": "spec.txt", "role": "spec", "text": spec},
        {"name": "alt.txt", "role": "submittal", "text": alt}]})


def test_version_mismatch_is_never_ok():
    res = standards(SPEC, ALT_OLD)
    kinds = {(f["kind"], f["severity"]) for f in res["data"]["findings"]}
    assert ("version_mismatch", "conflict") in kinds
    assert res["status"] != "ok" and res["needs_human"] is True
    assert "version_mismatch" in res["human_handoff_reason"] and "2010" in res["human_handoff_reason"]


REQ = "Equipment shall comply with IEEE C57.12.00-2015.\n"


def test_matching_editions_with_supplier_statement_is_ok():
    res = standards(REQ, "Offered unit complies with IEEE C57.12.00-2015.\n")
    assert res["data"]["findings"] == []
    assert res["status"] == "ok" and res["needs_human"] is False


def test_status_ok_only_when_no_flagged_findings():
    for spec, alt in ((SPEC, ALT_OLD),
                      (REQ, "Data sheet. Reference: IEEE C57.12.00-2015.\n"),
                      (REQ, "Offered unit complies with IEEE C57.12.00.\n")):
        res = standards(spec, alt)
        assert res["data"]["findings"], (spec, alt)
        assert res["status"] in {"needs_human", "needs_data"} and res["needs_human"] is True


# ------------------------------------------------------------ derived claims in the fabrication audit

def plan(best=82.0, lines=None):
    lines = lines if lines is not None else [
        {"line_id": "T1", "ready_week": 82, "source": "schedule.json, item T1"},
        {"line_id": "SWGR1", "ready_week": 80, "source": "schedule.json, item SWGR1"}]
    return {"option_id": "keep", "handoff_week_best": best, "handoff_week_conservative": best, "line_actions": lines}


def test_computed_handoff_week_is_derived_with_inputs_listed():
    audit = run_fabrication_audit({"case_id": "c", "baseline_plan": plan()}, decision_claims=True,
                                  source_texts={"schedule.json": "T1 week 82; SWGR1 week 80"})
    assert audit.passed
    rows = [r for r in audit.claim_results if r.category == "milestone"]
    assert rows and all(r.derived and r.inputs and r.supported for r in rows)
    assert any("T1.ready_week=82" in i for i in rows[0].inputs)


def test_derived_week_is_flagged_when_inputs_missing_or_wrong():
    assert not run_fabrication_audit({"case_id": "c", "baseline_plan": plan(lines=[])}, decision_claims=True).passed
    wrong = run_fabrication_audit({"case_id": "c", "baseline_plan": plan(best=99.0)}, decision_claims=True)
    assert not wrong.passed and {f.category for f in wrong.flags} == {"milestone"}
    bare = run_fabrication_audit({"case_id": "c", "lead_time_weeks": 52}, decision_claims=True)
    assert not bare.passed
