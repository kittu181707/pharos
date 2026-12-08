"""Judge findings G2: natural-wording prequalification evidence, projected figures, cancelled policies,
standards denials and source_texts-only provenance."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from pharos.extended_adapters import trace_decision_provenance
from pharos.ingest import parse_bytes
from pharos.standards import compare_standards, extract_standards
from pharos.vendors import PrequalificationRequest, prequalify_vendor

ROOT = Path(__file__).resolve().parents[1]
BASE = json.loads((ROOT / "samples" / "vendor" / "prequalification-request.json").read_text(encoding="utf-8"))
HOLDER = "Holder: Northline Power Systems LLC"


def run(mutate, requirements):
    body = copy.deepcopy(BASE)
    mutate(body["packet"])
    body["requirements"] = {"currency": "USD", "require_litigation_disclosure": False, **requirements}
    result = prequalify_vendor(PrequalificationRequest.model_validate(body))
    return {c.key: c for c in result.criteria}


def license_status(quote, expires="2027-06-30"):
    def mutate(packet):
        packet["licenses"][0]["evidence"]["quote"] = quote
        packet["licenses"][0]["expires_on"] = expires
    return run(mutate, {"license_jurisdictions": ["Texas"]})["license:Texas"].status


def revenue(quote, value=30000000, fiscal_year=2025, requirement=25000000):
    def mutate(packet):
        packet["financial"].update(annual_revenue=value, bonding_capacity=None, fiscal_year=fiscal_year)
        packet["financial"]["evidence"]["quote"] = quote
    return run(mutate, {"min_annual_revenue": requirement})["financial:revenue"]


def insurance(quote, expires="2027-03-01", limit=5000000, minimum=2000000):
    def mutate(packet):
        packet["insurance"][0].update(limit=limit, expires_on=expires)
        packet["insurance"][0]["evidence"]["quote"] = quote
    return run(mutate, {"insurance": [{"coverage": "general_liability", "minimum_limit": minimum, "currency": "USD"}]})[
        "insurance:general_liability"]


def safety(quote, **values):
    def mutate(packet):
        packet["safety"].update({"emr": None, "trir": None, **values})
        packet["safety"]["evidence"]["quote"] = quote
    key = "emr" if "emr" in values else "trir"
    return run(mutate, {f"max_{key}": 1.0 if key == "emr" else 2.0})[f"safety:{key}"].status


# ----------------------------------------------------------------------------- dates

@pytest.mark.parametrize("phrase", [
    "Valid until 30 June 2027", "valid through June 30, 2027", "Expiration date: 06/30/2027",
    "Expires 30 June 2027", "Expires on Jun 30, 2027", "Expiry: 30-Jun-2027", "valid until 2027-06-30",
    "Expires 30th June 2027", "Expiration Date: 2027-06-30",
])
def test_license_expiry_grammar_passes(phrase):
    assert license_status(f"License TX-EL-771204 · Texas · {phrase} · {HOLDER}") == "pass"


@pytest.mark.parametrize("phrase", ["Valid until 30 June 2027", "Expires June 30, 2027", "Expiration date: 06/30/2027"])
def test_expiry_grammar_does_not_hide_a_mismatching_or_past_date(phrase):
    quote = f"License TX-EL-771204 · Texas · {phrase} · {HOLDER}"
    assert license_status(quote, expires="2027-07-01") == "needs_data"
    expired = license_status(quote.replace("2027", "2025"), expires="2025-06-30")
    assert expired == "fail"


def test_impossible_date_is_not_accepted():
    assert license_status(f"License TX-EL-771204 · Texas · Expires 31 February 2027 · {HOLDER}", "2027-02-28") != "pass"


# ----------------------------------------------------------------------------- money

@pytest.mark.parametrize("quote", [
    "Annual revenue $30.0M", "Revenue (FY2025, audited): $30,000,000", "Revenue: USD 30 million",
    "Annual revenue 30,000,000 USD", "Revenue US$30M", "Total revenue: US$ 30,000,000",
    "Revenue: 30,000,000", "FY2025 revenue of $30.0 million", "Net sales (audited, FY2025) USD 30M",
])
def test_revenue_grammar_passes(quote):
    assert revenue(quote).status == "pass"


@pytest.mark.parametrize("quote", [
    "Annual revenue $30.0M", "Revenue (FY2025, audited): $30,000,000", "Revenue: 30,000,000",
])
def test_revenue_below_minimum_still_fails_and_wrong_amount_is_not_a_pass(quote):
    assert revenue(quote, requirement=40000000).status == "fail"
    assert revenue(quote, value=45000000).status == "needs_data"


def test_revenue_in_another_currency_never_matches_a_bare_figure():
    assert revenue("Revenue EUR 30,000,000 (FY2025)").status == "needs_data"


@pytest.mark.parametrize("quote", [
    "FY2025 projected revenue USD 30,000,000 (unaudited forecast)",
    "FY2025 revenue USD 30,000,000 (estimated)",
    "FY2025 pro forma revenue USD 30,000,000",
    "FY2025 budgeted revenue: $30.0M",
    "Revenue (FY2025, unaudited): $30,000,000",
    "FY2025 revenue forecast USD 30,000,000",
])
def test_projected_or_unaudited_revenue_never_passes(quote):
    result = revenue(quote)
    assert result.status == "needs_data"
    assert quote in result.finding


@pytest.mark.parametrize("quote", [
    "General liability · $5M per occurrence · Expires 1 March 2027 · " + HOLDER,
    "General liability · Each occurrence US$5,000,000 · Valid until March 1, 2027 · " + HOLDER,
    "General liability · USD 5 million per occurrence · Expiration date: 03/01/2027 · " + HOLDER,
])
def test_insurance_natural_wording_passes(quote):
    assert insurance(quote).status == "pass"


def test_insurance_below_minimum_and_expired_still_fail():
    quote = "General liability · $5M per occurrence · Expires 1 March 2027 · " + HOLDER
    assert insurance(quote, minimum=6000000).status == "fail"
    expired = "General liability · $5M per occurrence · Expires 1 March 2025 · " + HOLDER
    assert insurance(expired, expires="2025-03-01").status == "fail"


# ----------------------------------------------------------------------------- cancelled policies

@pytest.mark.parametrize("suffix", [
    "Notice of cancellation issued", "Policy cancelled effective 2026-11-01", "Policy lapsed",
    "Coverage suspended", "Policy terminated for non-payment",
])
def test_cancelled_or_lapsed_policy_fails_with_the_quote(suffix):
    quote = f"General liability · Each occurrence USD 5,000,000 · Expires 03/01/2027 · {HOLDER} · {suffix}"
    result = insurance(quote)
    assert result.status == "fail"
    assert suffix in result.finding and result.evidence[0].quote == quote


@pytest.mark.parametrize("suffix", ["Non-renewal notice received", "Pending cancellation", "Insurer will not renew"])
def test_non_renewal_or_pending_cancellation_is_held_for_a_human(suffix):
    quote = f"General liability · Each occurrence USD 5,000,000 · Expires 03/01/2027 · {HOLDER} · {suffix}"
    result = insurance(quote)
    assert result.status == "needs_data" and suffix in result.finding


def test_standard_certificate_wording_is_not_mistaken_for_a_cancellation():
    quote = ("General liability · Each occurrence USD 5,000,000 · Expires 03/01/2027 · " + HOLDER
             + " · 30 days notice of cancellation to certificate holder")
    assert insurance(quote).status == "pass"


# ----------------------------------------------------------------------------- safety metrics

@pytest.mark.parametrize("quote", [
    "EMR 0.85", "EMR: 0.85", "EMR=0.85", "Experience modification rate 0.85", "Experience Modification Factor: 0.85",
    "Experience modification rate (EMR) 0.85", "Experience Mod Rate of 0.85", "E.M.R. 0.85",
])
def test_emr_synonyms_pass(quote):
    assert safety(quote, emr=0.85) == "pass"


@pytest.mark.parametrize("quote", [
    "TRIR 1.2", "TRIR: 1.2", "Total recordable incident rate 1.2", "Total Recordable Incident Rate (TRIR): 1.2",
    "TRIR 1.2 · DART 0.5",
])
def test_trir_synonyms_pass_and_dart_is_not_conflated(quote):
    assert safety(quote, trir=1.2) == "pass"


def test_safety_metrics_still_fail_over_limit_and_do_not_borrow_other_numbers():
    assert safety("Experience modification rate 1.35", emr=1.35) == "fail"
    assert safety("EMR 0.85", emr=0.7) == "needs_data"
    assert safety("DART 1.2", trir=1.2) == "needs_data"
    assert safety("Total recordable incident rate 2.4", trir=2.4) == "fail"


# ----------------------------------------------------------------------------- standards denials

def doc(name, text):
    return parse_bytes(name, text.encode("utf-8"), "spec" if name.startswith("spec") else "submittal")


SUBMITTAL_PREFIX = "Supplier submittal for the offered cable assembly, rev A.\n"
SPEC = "The unit shall comply with UL 83 and IEEE C57.12.00.\n"


@pytest.mark.parametrize("sentence", [
    "UL 83 is not applicable.", "UL 83: N/A", "Supplier is exempt from UL 83.", "UL 83 does not apply to this product.",
    "UL 83 not required for this model.", "Compliance with UL 83 is waived.", "UL 83 - not applicable to the offered cable.",
    "N/A for UL 83",
])
def test_supplier_denial_of_required_standard_is_a_deviation(sentence):
    findings = compare_standards(extract_standards(doc("spec.txt", SPEC)),
                                 extract_standards(doc("sub.txt", SUBMITTAL_PREFIX + sentence + "\n")))
    deviations = [f for f in findings if f.kind == "deviation" and f.canonical_id == "UL 83"]
    assert deviations and deviations[0].severity == "conflict"
    assert sentence.strip(".") in deviations[0].message or sentence in deviations[0].message


def test_denial_reaches_the_tool_as_needs_human_with_the_quote():
    from pharos.extended_adapters import check_standards_and_multilingual

    res = check_standards_and_multilingual({"documents": [
        {"name": "spec.txt", "role": "spec", "text": SPEC},
        {"name": "sub.txt", "role": "submittal", "text": "UL 83 is not applicable to this product.\n"}]})
    assert res["status"] == "needs_human" and res["needs_human"] is True
    assert "UL 83 is not applicable" in res["human_handoff_reason"]


def test_affirmative_supplier_statement_is_not_a_deviation():
    findings = compare_standards(extract_standards(doc("spec.txt", "The unit shall comply with UL 83.\n")),
                                 extract_standards(doc("sub.txt", "Offered cable complies with UL 83.\n")))
    assert findings == []


# ----------------------------------------------------------------------------- provenance source_texts only

TEXTS = {"alpha_quote.txt": "Alpha Power quotation. Lead time 12 weeks. Unit price USD 15,000.",
         "approval.txt": "Award to Alpha Power"}


def trace(decision, texts=TEXTS, sources=None):
    return trace_decision_provenance({"decision": decision, "source_texts": texts}, sources)


@pytest.mark.parametrize("decision", [
    {"case_id": "c1", "recommendation": "Award to Alpha Power", "vendor": "Alpha Power"},
    {"case_id": "c2", "recommendation": "Award to Alpha Power"},
])
def test_grounded_decision_verifies_from_source_texts_alone(decision):
    res = trace(decision)
    assert res["status"] == "ok" and res["needs_human"] is False
    assert res["data"]["fabrication_audit"]["passed"] is True
    assert {s["document"] for s in res["sources"]} >= {"approval.txt"}


@pytest.mark.parametrize("decision", [
    {"case_id": "c1", "recommendation": "Award to Beta Electric", "vendor": "Beta Electric"},
    {"case_id": "c2", "recommendation": "Award to Alpha Power in week 40 at USD 99,000"},
])
def test_ungrounded_decision_is_not_verified_by_unrelated_source_texts(decision):
    res = trace(decision)
    assert res["status"] == "needs_human" and res["data"]["fabrication_audit"]["passed"] is False


def test_fabricated_and_unrelated_citations_still_flag():
    decision = {"case_id": "c", "recommendation": "Award to Alpha Power"}
    fabricated = {"document": "approval.txt", "page": 1, "quote": "Award to Alpha Power and Beta Electric jointly"}
    assert trace(decision, sources=[fabricated])["status"] == "needs_human"
    unrelated = {"document": "alpha_quote.txt", "page": 1, "quote": "Lead time 12 weeks."}
    assert trace(decision, sources=[unrelated])["status"] == "needs_human"
