from __future__ import annotations

import copy
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.vendors import (PrequalificationRequest, VendorDiscoveryRequest, discover_vendors,
                            prequalify_vendor)

ROOT = Path(__file__).resolve().parents[1]
DISCOVERY = ROOT / "samples" / "vendor" / "discovery-request.json"
PREQUAL = ROOT / "samples" / "vendor" / "prequalification-request.json"


def discovery_request() -> VendorDiscoveryRequest:
    return VendorDiscoveryRequest.model_validate_json(DISCOVERY.read_text(encoding="utf-8"))


def prequal_request() -> PrequalificationRequest:
    return PrequalificationRequest.model_validate_json(PREQUAL.read_text(encoding="utf-8"))


def test_discovery_shortlists_only_sourced_registry_entries():
    sample = discovery_request()
    result = discover_vendors(sample)
    assert result.status == "candidates_found" and not result.none_found
    assert [c.legal_name for c in result.candidates] == ["Northline Power Systems"]
    candidate = result.candidates[0]
    assert candidate.source_url and candidate.retrieved_at
    assert {claim.value for claim in candidate.matched_capabilities} == {"5 MVA dry-type transformers", "UL listed"}
    assert all(claim.quote and claim.source_url for claim in candidate.matched_capabilities)
    reasons = {entry.legal_name: entry.reason for entry in result.excluded}
    assert "No source URL" in reasons["Uncited Transformer Trader"]
    assert "UL listed" in reasons["Gulf Coast Switchgear"]
    assert "Location" in reasons["Cascade Equipment Brokers"]
    assert result.confidence > 0 and "buyer-supplied" in result.confidence_basis
    assert result.needs_human and result.limitations


def test_discovery_never_invents_a_vendor_when_nothing_matches():
    sample = discovery_request()
    sample.category = "High-voltage gas-insulated switchgear"
    result = discover_vendors(sample)
    assert result.status == "none_found" and result.none_found
    assert result.candidates == []
    assert "did not search" in result.summary
    assert all(entry.source_url for entry in sample.registry if entry.source_url)
    assert set(c.legal_name for c in result.candidates) <= {e.legal_name for e in sample.registry}


def test_discovery_requires_a_registry_and_says_so():
    result = discover_vendors(VendorDiscoveryRequest.model_validate({"category": "Transformer", "registry": []}))
    assert result.status == "needs_data"
    assert result.confidence == 0.0
    assert any("registry" in item.casefold() for item in result.needs_human)


def test_discovery_rejects_a_claim_whose_quote_does_not_evidence_it():
    sample = discovery_request()
    northline = next(entry for entry in sample.registry if entry.legal_name.startswith("Northline"))
    northline.capabilities[0].quote = "We sell a wide range of industrial products."
    result = discover_vendors(sample)
    assert result.status == "none_found"
    reasons = {entry.legal_name: entry.reason for entry in result.excluded}
    assert "does not evidence" in reasons["Northline Power Systems"]


def test_discovery_normalizes_decimal_units_in_quotes():
    sample = discovery_request()
    northline = next(entry for entry in sample.registry if entry.legal_name.startswith("Northline"))
    northline.capabilities[0].quote = "Dry-type transformer line rated from 500 kVA to 5.0 MVA."
    result = discover_vendors(sample)
    assert [candidate.legal_name for candidate in result.candidates] == ["Northline Power Systems"]


def test_discovery_orders_by_freshness_and_discloses_truncation():
    sample = discovery_request()
    northline = next(entry for entry in sample.registry if entry.legal_name.startswith("Northline"))
    newer = northline.model_copy(deep=True)
    newer.legal_name = "Aardvark Power (synthetic)"
    newer.certifications[0].quote = newer.certifications[0].quote.replace(northline.legal_name, newer.legal_name)
    newer.retrieved_at = date(2027, 1, 1)
    sample.registry.append(newer)
    sample.max_candidates = 1
    result = discover_vendors(sample)
    assert [candidate.legal_name for candidate in result.candidates] == ["Aardvark Power (synthetic)"]
    assert result.summary.startswith("1 of 2")
    assert any("omitted by max_candidates=1" in limitation for limitation in result.limitations)
    assert any("omitted match" in item for item in result.needs_human)


def test_prequalification_scores_each_criterion_with_evidence():
    result = prequalify_vendor(prequal_request())
    assert result.status == "pass_with_flags"
    assert result.counts == {"pass": 10, "flag": 1, "fail": 0, "needs_data": 0}
    # A flagged litigation item still needs a human, so confidence is capped below 1.0 (was 1.0: overconfident).
    assert result.confidence == 0.95 and "Capped at 0.95" in result.confidence_basis
    statuses = {criterion.key: criterion.status for criterion in result.criteria}
    assert statuses["license:Texas"] == "pass"
    assert statuses["insurance:general_liability"] == "pass"
    assert statuses["safety:emr"] == "pass"
    assert statuses["litigation"] == "flag"
    assert all(criterion.evidence for criterion in result.criteria if criterion.status in {"pass", "flag", "fail"})
    assert result.packet_sha256 and result.needs_human


def test_missing_or_expired_evidence_is_never_a_pass():
    request = prequal_request()
    packet = copy.deepcopy(request.packet)
    license = packet.licenses[0]
    license.evidence.quote = license.evidence.quote.replace(license.expires_on.strftime("%m/%d/%Y"), "03/31/2025")
    license.expires_on = date(2025, 3, 31)
    packet.insurance = [record for record in packet.insurance if record.coverage != "products_liability"]
    packet.safety.emr = 1.2
    packet.safety.evidence.quote = packet.safety.evidence.quote.replace("EMR 0.82", "EMR 1.2")
    out = prequalify_vendor(PrequalificationRequest(packet=packet, requirements=request.requirements))
    statuses = {criterion.key: criterion.status for criterion in out.criteria}
    assert statuses["license:Texas"] == "fail"
    assert statuses["insurance:products_liability"] == "needs_data"
    assert statuses["safety:emr"] == "fail"
    assert out.status == "fail"
    assert out.counts["fail"] == 2 and out.counts["needs_data"] == 1
    assert any("expired" in item.casefold() for item in out.needs_human)


def test_prequalification_status_precedence_is_fail_then_needs_data_then_flag():
    request = prequal_request()
    missing = copy.deepcopy(request.packet)
    missing.certifications = []
    out = prequalify_vendor(PrequalificationRequest(packet=missing, requirements=request.requirements))
    assert out.status == "needs_data" and out.counts["needs_data"] == 1 and out.counts["flag"] == 1

    failing = copy.deepcopy(missing)
    failing.safety.emr = 1.2
    failing.safety.evidence.quote = failing.safety.evidence.quote.replace("EMR 0.82", "EMR 1.2")
    out = prequalify_vendor(PrequalificationRequest(packet=failing, requirements=request.requirements))
    assert out.status == "fail" and out.counts["fail"] == 1 and out.counts["needs_data"] == 1

    clean = copy.deepcopy(request.packet)
    clean.litigation.disclosures = []
    clean.litigation.evidence.quote = "No pending litigation."
    out = prequalify_vendor(PrequalificationRequest(packet=clean, requirements=request.requirements))
    assert out.status == "pass"
    assert out.counts == {"pass": 11, "flag": 0, "fail": 0, "needs_data": 0}


def test_a_valid_record_is_found_when_an_expired_duplicate_appears_first():
    request = prequal_request()
    packet = copy.deepcopy(request.packet)
    expired_license = packet.licenses[0].model_copy(deep=True)
    expired_license.number = "TX-EL-000000"
    expired_license.expires_on = packet.as_of.replace(year=packet.as_of.year - 1)
    packet.licenses.insert(0, expired_license)
    expired_insurance = packet.insurance[0].model_copy(deep=True)
    expired_insurance.carrier = "Earlier Carrier (synthetic)"
    expired_insurance.expires_on = packet.as_of.replace(year=packet.as_of.year - 1)
    packet.insurance.insert(0, expired_insurance)
    expired_certificate = packet.certifications[0].model_copy(deep=True)
    expired_certificate.expires_on = packet.as_of.replace(year=packet.as_of.year - 1)
    packet.certifications.insert(0, expired_certificate)
    out = prequalify_vendor(PrequalificationRequest(packet=packet, requirements=request.requirements))
    statuses = {criterion.key: criterion.status for criterion in out.criteria}
    assert statuses["license:Texas"] == "pass"
    assert statuses["insurance:general_liability"] == "pass"
    assert statuses["certification:ISO 9001"] == "pass"
    assert out.counts["fail"] == 0
    assert "TX-EL-771204" in next(c.finding for c in out.criteria if c.key == "license:Texas")


def test_vendor_tools_are_exposed_over_the_api_with_the_shared_review_block():
    client = TestClient(app)
    discovery = client.post("/api/tools/discover-vendors", json=client.get("/api/samples/vendor-discovery").json())
    assert discovery.status_code == 200, discovery.text
    payload = discovery.json()
    assert payload["candidates"][0]["legal_name"] == "Northline Power Systems"
    for key in ("confidence", "confidence_basis", "needs_human", "limitations"):
        assert key in payload

    prequal = client.post("/api/tools/prequalify-vendor", json=client.get("/api/samples/vendor-prequalification").json())
    assert prequal.status_code == 200, prequal.text
    payload = prequal.json()
    assert payload["status"] == "pass_with_flags"
    for key in ("confidence", "confidence_basis", "needs_human", "limitations"):
        assert key in payload
    assert "discover_vendors" in client.get("/api/health").json()["tools"]
    assert "prequalify_vendor" in client.get("/api/health").json()["tools"]
