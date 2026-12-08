"""Independent discovery and legal-registration attribution controls."""
from datetime import date

import pytest

from pharos.vendors import (
    LegalRecord,
    PacketEvidence,
    PrequalificationRequest,
    PrequalificationRequirements,
    VendorClaim,
    VendorDiscoveryRequest,
    VendorPacket,
    VendorRegistryEntry,
    discover_vendors,
    prequalify_vendor,
)

ENTITY = "Copper Mesa Controls LLC"
CAPABILITY = "3000 kVA dry-type transformer"
AS_OF = date(2026, 8, 4)


def _find(quote: str, *, requirement: str = CAPABILITY, subject: str | None = None):
    vendor = VendorRegistryEntry(
        legal_name=ENTITY, location="Tucson, Arizona", categories=["dry-type transformer"],
        capabilities=[VendorClaim(value=requirement, quote=quote, subject=subject)],
        source_url="https://copper-mesa.example/catalogue", retrieved_at=AS_OF,
    )
    return discover_vendors(VendorDiscoveryRequest(
        category="dry-type transformer", as_of=AS_OF, capabilities=[requirement], registry=[vendor],
    ))


@pytest.mark.parametrize("quote", [
    f"Our sister company owns and manufactures a {CAPABILITY}.",
    f"Our subsidiary manufactures a {CAPABILITY}.",
    f"Copper Mesa Fabrication LLC supplies a {CAPABILITY}.",
    f"{CAPABILITY} manufactured by Copper Mesa Fabrication LLC.",
    f"We resell a {CAPABILITY}.",
    f"Our affiliate is an authorized distributor for a {CAPABILITY}.",
    f"Driftwood Transformer Works appoints Copper Mesa Fabrication LLC as authorized dealer for a {CAPABILITY}.",
    f"Our affiliate manufactures a {CAPABILITY}; we are an authorized distributor for 500 kVA transformers.",
    f"We are not an authorized distributor for a {CAPABILITY}.",
    f"We were authorized to sell a {CAPABILITY}.",
    f"We previously manufactured a {CAPABILITY}.",
    f"Driftwood Transformer Works expects to authorize {ENTITY} to resell a {CAPABILITY}.",
])
def test_third_party_claims_cannot_supply_vendor_match(quote):
    result = _find(quote)
    assert not result.candidates
    assert len(result.excluded) == 1


@pytest.mark.parametrize("quote", [
    f"{ENTITY} manufactures a {CAPABILITY}.",
    f"We supply a {CAPABILITY}.",
    f"{CAPABILITY} manufactured by {ENTITY}.",
    f"{CAPABILITY} in standard frame.",
    f"{ENTITY} is an authorized distributor for a {CAPABILITY}.",
    f"Driftwood Transformer Works appoints {ENTITY} as authorized dealer for a {CAPABILITY}.",
    f"Our affiliate manufactures a {CAPABILITY}; we are authorized to distribute a {CAPABILITY}.",
])
def test_owned_capability_or_scoped_resale_authority_is_cited(quote):
    result = _find(quote)
    vendor, = result.candidates
    claim, = vendor.matched_capabilities
    assert vendor.legal_name == ENTITY
    assert str(claim.source_url) == "https://copper-mesa.example/catalogue"
    assert claim.quote == quote
    assert vendor.current_availability == "unknown"


def test_resale_authority_is_not_an_in_house_manufacturing_claim():
    result = _find(f"We are authorized to sell a {CAPABILITY} for manufacturing facilities.",
                   requirement=f"{CAPABILITY} manufacturing")
    assert not result.candidates


def test_conflicting_structured_subject_cannot_override_quote():
    assert not _find(f"{ENTITY} supplies a {CAPABILITY}.", subject="Copper Mesa Fabrication LLC").candidates


def _qualify(status, phrase, *, jurisdiction="Arizona", quote_name=ENTITY, quote_id="QZ-4817"):
    quote = f"{quote_name}; Registration {quote_id}; Jurisdiction: {jurisdiction}; Status: {phrase}"
    request = PrequalificationRequest(
        packet=VendorPacket(
            legal_name=ENTITY, as_of=AS_OF, packet_source="Synthetic buyer packet",
            legal=LegalRecord(
                legal_name=ENTITY, registration_id="QZ-4817", jurisdiction=jurisdiction, status=status,
                evidence=PacketEvidence(document="Registration extract.txt", page=1, quote=quote),
            ),
        ),
        requirements=PrequalificationRequirements(require_litigation_disclosure=False),
    )
    return prequalify_vendor(request), quote


@pytest.mark.parametrize(("status", "phrase", "jurisdiction", "expected"), [
    ("active", "Active and in good standing", "Arizona", "pass"),
    ("active", "ACTIVE & IN GOOD STANDING", "Arizona", "pass"),
    ("active", "Active, in good standing", "Arizona", "pass"),
    ("inactive", "Administratively dissolved", "Arizona", "fail"),
    ("inactive", "Dissolved", "United Kingdom", "fail"),
    ("active", "Not active and in good standing", "Arizona", "needs_data"),
    ("active", "Active but not in good standing", "Arizona", "needs_data"),
    ("active", "Formerly active and in good standing", "Arizona", "needs_data"),
    ("active", "Active and in good standing pending reinstatement", "Arizona", "needs_data"),
    ("active", "Active and in good standing; Status: dissolved", "Arizona", "needs_data"),
    ("active", "Administratively dissolved", "Arizona", "needs_data"),
    ("inactive", "Administratively dissolved", "United Kingdom", "needs_data"),
])
def test_registration_status_is_a_closed_and_jurisdiction_bound_phrase(status, phrase, jurisdiction, expected):
    result, quote = _qualify(status, phrase, jurisdiction=jurisdiction)
    record, = result.criteria
    assert result.status == record.status == expected
    assert record.evidence[0].quote == quote
    assert result.source_verification == "buyer_excerpts_only"


@pytest.mark.parametrize("change", [
    {"quote_name": "Copper Mesa Fabrication LLC"},
    {"quote_id": "QZ-4817-BRANCH"},
])
def test_good_standing_does_not_fill_mismatched_legal_identity(change):
    result, _ = _qualify("active", "Active and in good standing", **change)
    assert result.status == "needs_data"
