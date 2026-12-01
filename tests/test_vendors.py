from __future__ import annotations

import copy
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
    assert [c.legal_name for c in result.candidates] == ["Northline Power Systems (synthetic)"]
    candidate = result.candidates[0]
    assert candidate.source_url and candidate.retrieved_at
    assert {claim.value for claim in candidate.matched_capabilities} == {"5 MVA dry-type transformers", "UL listed"}
    assert all(claim.quote and claim.source_url for claim in candidate.matched_capabilities)
    reasons = {entry.legal_name: entry.reason for entry in result.excluded}
    assert "No source URL" in reasons["Uncited Transformer Trader (synthetic)"]
    assert "UL listed" in reasons["Gulf Coast Switchgear (synthetic)"]
    assert "Location" in reasons["Cascade Equipment Brokers (synthetic)"]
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


def test_prequalification_scores_each_criterion_with_evidence():
    result = prequalify_vendor(prequal_request())
    assert result.status == "pass_with_flags"
    assert result.counts == {"pass": 10, "flag": 1, "fail": 0, "needs_data": 0}
    assert result.confidence == 1.0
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
    packet.licenses[0].expires_on = packet.as_of.replace(year=packet.as_of.year - 1)
    packet.insurance = [record for record in packet.insurance if record.coverage != "products_liability"]
    packet.safety.emr = 1.4
    out = prequalify_vendor(PrequalificationRequest(packet=packet, requirements=request.requirements))
    statuses = {criterion.key: criterion.status for criterion in out.criteria}
    assert statuses["license:Texas"] == "fail"
    assert statuses["insurance:products_liability"] == "needs_data"
    assert statuses["safety:emr"] == "fail"
    assert out.status == "fail"
    assert out.counts["fail"] == 2 and out.counts["needs_data"] == 1
    assert any("expired" in item.casefold() for item in out.needs_human)


def test_vendor_tools_are_exposed_over_the_api_with_the_shared_review_block():
    client = TestClient(app)
    discovery = client.post("/api/tools/discover-vendors", json=client.get("/api/samples/vendor-discovery").json())
    assert discovery.status_code == 200, discovery.text
    payload = discovery.json()
    assert payload["candidates"][0]["legal_name"] == "Northline Power Systems (synthetic)"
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
