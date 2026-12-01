"""Source-backed vendor discovery and document pre-qualification.

Discovery reads a registry the buyer supplies. It never searches the open market
and never generates a company. Pre-qualification scores a supplied evidence
packet against buyer criteria; missing evidence becomes a question, not a pass.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .scope import Currency, Text
from .telemetry import ReviewedOutput, measured

Url = Annotated[str, Field(pattern=r"^https?://[^\s]+$", max_length=500)]
VendorStatus = Literal["pass", "flag", "fail", "needs_data"]


def _tokens(value: str) -> set[str]:
    words = set()
    for token in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", value.replace(",", "").casefold()):
        if token.replace(".", "", 1).isdigit():
            words.add(token.rstrip("0").rstrip(".") if "." in token else token)
        elif len(token) > 1:
            words.add(token[:-1] if len(token) > 3 and token.endswith("s") and not token.endswith("ss") else token)
    return words


def _matches(required: str, offered: str) -> bool:
    required_tokens = _tokens(required)
    return bool(required_tokens) and required_tokens <= _tokens(offered)


def _quote_supports(required: str, quote: str) -> bool:
    """True only when the quoted sentence itself names the required terms."""
    return _matches(required, quote)


def _find_claim(required: str, claims: list[VendorClaim]) -> tuple[VendorClaim | None, str]:
    """Return (claim, status), where status is supported, unsupported or missing."""
    matching = [claim for claim in claims if _matches(required, claim.value)]
    if not matching:
        return None, "missing"
    for claim in matching:
        if _quote_supports(required, claim.quote):
            return claim, "supported"
    return None, "unsupported"


class VendorClaim(BaseModel, extra="forbid"):
    """One capability or certification assertion with its own citation."""

    value: Text
    quote: Text
    source_url: Url | None = None
    retrieved_at: date | None = None


class VendorRegistryEntry(BaseModel, extra="forbid"):
    legal_name: Text
    website: Url | None = None
    location: Text
    categories: list[Text] = Field(default_factory=list)
    capabilities: list[VendorClaim] = Field(default_factory=list)
    certifications: list[VendorClaim] = Field(default_factory=list)
    source_url: Url | None = None
    retrieved_at: date | None = None


class VendorDiscoveryRequest(BaseModel, extra="forbid"):
    category: Text
    capabilities: list[Text] = Field(default_factory=list)
    certifications: list[Text] = Field(default_factory=list)
    location: Text | None = None
    max_candidates: Annotated[int, Field(ge=1, le=50)] = 10
    registry: list[VendorRegistryEntry] = Field(default_factory=list)


class MatchedClaim(BaseModel):
    value: str
    quote: str
    source_url: str | None = None
    retrieved_at: date | None = None


class VendorCandidate(BaseModel):
    legal_name: str
    website: str | None = None
    location: str
    source_url: str | None = None
    retrieved_at: date | None = None
    matched_capabilities: list[MatchedClaim]
    missing_capabilities: list[str]
    matched_certifications: list[MatchedClaim]
    missing_certifications: list[str]
    location_match: bool
    score: float = Field(ge=0, le=1)
    confidence: float = Field(ge=0, le=1)
    confidence_basis: str
    needs_human: list[str] = Field(default_factory=list)


class ExcludedVendor(BaseModel):
    legal_name: str | None = None
    source_url: str | None = None
    reason: str


class VendorDiscoveryResult(ReviewedOutput):
    status: Literal["candidates_found", "none_found", "needs_data"]
    request: VendorDiscoveryRequest
    candidates: list[VendorCandidate]
    excluded: list[ExcludedVendor]
    none_found: bool
    summary: str
    notice: str = (
        "A shortlist is not an offer, stock, certification verification or approval. "
        "Every candidate is a registry record to contact and verify."
    )


@measured
def discover_vendors(request: VendorDiscoveryRequest) -> VendorDiscoveryResult:
    """Rank sourced registry entries against a buyer's category, capabilities and certifications."""
    if not request.registry:
        return VendorDiscoveryResult(
            status="needs_data", request=request, candidates=[], excluded=[], none_found=False,
            summary="No vendor registry was supplied. Pharos does not search the open market or invent vendors.",
            confidence=0.0,
            confidence_basis="No registry entries were available to evaluate.",
            needs_human=["Supply a vendor registry with a source URL and retrieval date for every entry."],
            limitations=[
                "Discovery is limited to the buyer-supplied registry; no open-market search is performed.",
                "A registry match does not confirm availability, capacity, price, lead time or certification status.",
            ],
        )

    candidates: list[VendorCandidate] = []
    excluded: list[ExcludedVendor] = []
    for entry in request.registry:
        if not entry.source_url or not entry.retrieved_at:
            excluded.append(ExcludedVendor(
                legal_name=entry.legal_name, source_url=entry.source_url,
                reason="No source URL and retrieval date on the registry row; the entry cannot be cited.",
            ))
            continue
        if not any(_matches(request.category, category) for category in entry.categories):
            excluded.append(ExcludedVendor(
                legal_name=entry.legal_name, source_url=entry.source_url,
                reason=f"Registry categories do not cover {request.category!r}.",
            ))
            continue

        matched_capabilities, missing_capabilities, unsupported_capabilities = [], [], []
        for required in request.capabilities:
            claim, claim_status = _find_claim(required, entry.capabilities)
            if claim is None:
                if claim_status == "unsupported":
                    unsupported_capabilities.append(required)
                else:
                    missing_capabilities.append(required)
            else:
                matched_capabilities.append(MatchedClaim(
                    value=claim.value, quote=claim.quote,
                    source_url=claim.source_url or entry.source_url,
                    retrieved_at=claim.retrieved_at or entry.retrieved_at,
                ))
        matched_certifications, missing_certifications, unsupported_certifications = [], [], []
        for required in request.certifications:
            claim, claim_status = _find_claim(required, entry.certifications)
            if claim is None:
                if claim_status == "unsupported":
                    unsupported_certifications.append(required)
                else:
                    missing_certifications.append(required)
            else:
                matched_certifications.append(MatchedClaim(
                    value=claim.value, quote=claim.quote,
                    source_url=claim.source_url or entry.source_url,
                    retrieved_at=claim.retrieved_at or entry.retrieved_at,
                ))

        location_match = request.location is None or _matches(request.location, entry.location)
        reasons = []
        if missing_capabilities:
            reasons.append("No cited claim for: " + "; ".join(missing_capabilities) + ".")
        if unsupported_capabilities:
            reasons.append("The quoted capability text does not evidence: " + "; ".join(unsupported_capabilities) + ".")
        if missing_certifications:
            reasons.append("No cited certification for: " + "; ".join(missing_certifications) + ".")
        if unsupported_certifications:
            reasons.append("The quoted certification text does not evidence: " + "; ".join(unsupported_certifications) + ".")
        if not location_match:
            reasons.append(f"Location {entry.location!r} does not match the required {request.location!r}.")
        if reasons:
            excluded.append(ExcludedVendor(
                legal_name=entry.legal_name, source_url=entry.source_url,
                reason=" ".join(reasons),
            ))
            continue

        capability_score = 0.65
        certification_score = 0.25 if request.certifications else 0.0
        location_score = 0.10 if request.location else 0.0
        score = capability_score + certification_score + location_score
        confidence = 0.6 + 0.3 * (1 if request.certifications else 0) + 0.1 * (1 if request.location else 0)
        needs_human = [
            f"Contact {entry.legal_name} to confirm current availability, capacity, price and lead time.",
            "Re-check the cited registry page before relying on it; registry records can change.",
        ]
        candidates.append(VendorCandidate(
            legal_name=entry.legal_name, website=entry.website, location=entry.location,
            source_url=entry.source_url, retrieved_at=entry.retrieved_at,
            matched_capabilities=matched_capabilities, missing_capabilities=[],
            matched_certifications=matched_certifications, missing_certifications=[],
            location_match=location_match,
            score=round(min(score, 1.0), 3), confidence=round(min(confidence, 1.0), 3),
            confidence_basis=(
                "Every required capability and certification is matched to a quoted registry claim with a source URL "
                "and retrieval date; the registry itself is buyer-supplied."
            ),
            needs_human=needs_human,
        ))

    candidates.sort(key=lambda c: (-(c.retrieved_at.toordinal() if c.retrieved_at else 0), c.legal_name.casefold()))
    total_matches = len(candidates)
    candidates = candidates[: request.max_candidates]
    omitted = total_matches - len(candidates)
    if not candidates:
        return VendorDiscoveryResult(
            status="none_found", request=request, candidates=[], excluded=excluded, none_found=True,
            summary=(
                f"No supplied registry entry matched every required criterion for {request.category!r}. "
                "Pharos did not search the open market or generate a vendor."
            ),
            confidence=0.0,
            confidence_basis="No registry entry matched all required criteria with cited evidence.",
            needs_human=["Supply additional sourced vendors, or confirm which requirement can be relaxed."],
            limitations=[
                "Discovery is limited to the buyer-supplied registry; no open-market search is performed.",
                "No vendor is proposed when the registry cannot evidence every requirement.",
            ],
        )
    limitations = [
        "Discovery is limited to the buyer-supplied registry; no open-market search is performed.",
        "A registry match does not confirm availability, capacity, price, lead time or certification status.",
        "Vendor financial, safety and legal standing are not assessed here; run vendor pre-qualification next.",
    ]
    needs_human = sorted({item for candidate in candidates for item in candidate.needs_human})
    if omitted:
        limitations.insert(0, f"{omitted} additional matching entr{'y was' if omitted == 1 else 'ies were'} omitted by "
                               f"max_candidates={request.max_candidates}; no judgement was made that they rank lower.")
        needs_human.append(f"Review the {omitted} omitted match{'es' if omitted != 1 else ''} by raising max_candidates.")
    summary = (
        f"{len(candidates)} of {total_matches} matching supplied registry entr"
        f"{'y is' if total_matches == 1 else 'ies are'} shown for {request.category!r}."
        if omitted else
        f"{len(candidates)} supplied registry entr{'y' if len(candidates) == 1 else 'ies'} matched every required "
        f"criterion for {request.category!r}."
    )
    return VendorDiscoveryResult(
        status="candidates_found", request=request, candidates=candidates, excluded=excluded, none_found=False,
        summary=summary,
        confidence=round(sum(c.confidence for c in candidates) / len(candidates), 3),
        confidence_basis=(
            f"{len(candidates)} of {len(request.registry)} registry entries matched all required criteria with cited claims; "
            "the registry is buyer-supplied and not independently verified."
        ),
        needs_human=needs_human,
        limitations=limitations,
    )


class PacketEvidence(BaseModel, extra="forbid"):
    document: Text
    page: Annotated[int, Field(ge=1)] | None = None
    quote: Text


class LegalRecord(BaseModel, extra="forbid"):
    legal_name: Text
    registration_id: Text
    jurisdiction: Text
    status: Literal["active", "inactive", "unknown"]
    evidence: PacketEvidence


class LicenseRecord(BaseModel, extra="forbid"):
    number: Text
    jurisdiction: Text
    expires_on: date
    evidence: PacketEvidence


class InsuranceRequirement(BaseModel, extra="forbid"):
    coverage: Literal["general_liability", "products_liability", "workers_compensation", "auto", "umbrella"]
    minimum_limit: Annotated[float, Field(ge=0)]
    currency: Currency


class InsuranceRecord(BaseModel, extra="forbid"):
    coverage: Literal["general_liability", "products_liability", "workers_compensation", "auto", "umbrella"]
    carrier: Text
    limit: Annotated[float, Field(ge=0)]
    currency: Currency
    expires_on: date
    evidence: PacketEvidence


class SafetyRecord(BaseModel, extra="forbid"):
    emr: Annotated[float, Field(ge=0)] | None = None
    trir: Annotated[float, Field(ge=0)] | None = None
    recordable_incidents: Annotated[int, Field(ge=0)] | None = None
    evidence: PacketEvidence


class FinancialRecord(BaseModel, extra="forbid"):
    annual_revenue: Annotated[float, Field(ge=0)] | None = None
    bonding_capacity: Annotated[float, Field(ge=0)] | None = None
    currency: Currency
    fiscal_year: Annotated[int, Field(ge=1900, le=2200)]
    evidence: PacketEvidence


class LitigationRecord(BaseModel, extra="forbid"):
    disclosures: list[Text] = Field(default_factory=list)
    evidence: PacketEvidence


class CertificationRecord(BaseModel, extra="forbid"):
    name: Text
    expires_on: date | None = None
    evidence: PacketEvidence


class CapacityRecord(BaseModel, extra="forbid"):
    category: Text
    largest_unit: Annotated[float, Field(gt=0)]
    unit: Text
    evidence: PacketEvidence


class VendorPacket(BaseModel, extra="forbid"):
    legal_name: Text
    packet_source: Text
    as_of: date
    legal: LegalRecord
    licenses: list[LicenseRecord] = Field(default_factory=list)
    insurance: list[InsuranceRecord] = Field(default_factory=list)
    safety: SafetyRecord | None = None
    financial: FinancialRecord | None = None
    litigation: LitigationRecord | None = None
    certifications: list[CertificationRecord] = Field(default_factory=list)
    capacity: list[CapacityRecord] = Field(default_factory=list)
    documents: list[Text] = Field(default_factory=list)


class PrequalificationRequirements(BaseModel, extra="forbid"):
    license_jurisdictions: list[Text] = Field(default_factory=list)
    insurance: list[InsuranceRequirement] = Field(default_factory=list)
    max_emr: Annotated[float, Field(gt=0)] | None = None
    max_trir: Annotated[float, Field(ge=0)] | None = None
    min_annual_revenue: Annotated[float, Field(ge=0)] | None = None
    min_bonding_capacity: Annotated[float, Field(ge=0)] | None = None
    currency: Currency = "USD"
    required_certifications: list[Text] = Field(default_factory=list)
    required_category: Text | None = None
    min_largest_unit: Annotated[float, Field(gt=0)] | None = None
    capacity_unit: Text | None = None
    require_litigation_disclosure: bool = True


class PrequalificationRequest(BaseModel, extra="forbid"):
    packet: VendorPacket
    requirements: PrequalificationRequirements


class CriterionResult(BaseModel):
    key: str
    label: str
    status: VendorStatus
    finding: str
    evidence: list[PacketEvidence] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)


class VendorPrequalification(ReviewedOutput):
    vendor: str
    packet_source: str
    packet_sha256: str
    as_of: date
    status: Literal["pass", "pass_with_flags", "fail", "needs_data"]
    criteria: list[CriterionResult]
    counts: dict[str, int]
    summary: str
    notice: str = (
        "Pre-qualification only. Pharos compares supplied packet text with buyer criteria; it does not verify "
        "signatures, issuer databases or insurance binding, and it never awards a contract."
    )


def _criterion(key: str, label: str, status: VendorStatus, finding: str,
               evidence: list[PacketEvidence] | None = None, confidence: float | None = None) -> CriterionResult:
    return CriterionResult(
        key=key, label=label, status=status, finding=finding, evidence=evidence or [],
        confidence=(confidence if confidence is not None else (1.0 if status in {"pass", "flag", "fail"} else 0.0)),
    )


@measured
def prequalify_vendor(request: PrequalificationRequest) -> VendorPrequalification:
    """Score a supplied vendor packet against licensing, insurance, safety, financial, legal and capacity criteria."""
    packet, req = request.packet, request.requirements
    criteria: list[CriterionResult] = []

    legal = packet.legal
    name_match = _matches(legal.legal_name, packet.legal_name) or _matches(packet.legal_name, legal.legal_name)
    if legal.status == "inactive":
        criteria.append(_criterion("legal", "Legal registration", "fail",
                                   f"The registration evidence marks {legal.legal_name} inactive.", [legal.evidence]))
    elif legal.status == "unknown":
        criteria.append(_criterion("legal", "Legal registration", "needs_data",
                                   "The packet does not establish whether the legal registration is active.", [legal.evidence]))
    elif not name_match:
        criteria.append(_criterion("legal", "Legal registration", "flag",
                                   f"The packet names {packet.legal_name}, but the registration names {legal.legal_name}. "
                                   "Confirm the legal entity and any trading name.", [legal.evidence]))
    else:
        criteria.append(_criterion("legal", "Legal registration", "pass",
                                   f"{legal.legal_name} is recorded active in {legal.jurisdiction}.", [legal.evidence]))

    for jurisdiction in req.license_jurisdictions:
        held_records = [license for license in packet.licenses if _matches(jurisdiction, license.jurisdiction)]
        if not held_records:
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "needs_data",
                                       f"No license record for {jurisdiction} was supplied."))
            continue
        valid = [license for license in held_records if license.expires_on >= packet.as_of]
        if valid:
            held = max(valid, key=lambda license: license.expires_on)
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "pass",
                                       f"License {held.number} is valid through {held.expires_on.isoformat()}.", [held.evidence]))
        else:
            held = max(held_records, key=lambda license: license.expires_on)
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "fail",
                                       f"License {held.number} expired on {held.expires_on.isoformat()}.", [held.evidence]))

    for wanted in req.insurance:
        held_records = [record for record in packet.insurance if record.coverage == wanted.coverage]
        label = f"Insurance · {wanted.coverage.replace('_', ' ')}"
        if not held_records:
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "needs_data",
                                       f"No {wanted.coverage.replace('_', ' ')} certificate was supplied."))
            continue
        passing = [
            record for record in held_records
            if record.expires_on >= packet.as_of
            and record.currency == wanted.currency
            and record.limit >= wanted.minimum_limit
        ]
        if passing:
            held = max(passing, key=lambda record: (record.limit, record.expires_on))
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "pass",
                                       f"Limit {held.limit:,.0f} {held.currency} is valid through {held.expires_on.isoformat()}.",
                                       [held.evidence]))
            continue
        unexpired = [record for record in held_records if record.expires_on >= packet.as_of]
        if not unexpired:
            held = max(held_records, key=lambda record: record.expires_on)
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "fail",
                                       f"The certificate expired on {held.expires_on.isoformat()}.", [held.evidence]))
            continue
        same_currency = [record for record in unexpired if record.currency == wanted.currency]
        if same_currency:
            held = max(same_currency, key=lambda record: record.limit)
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "fail",
                                       f"The stated limit {held.limit:,.0f} {held.currency} is below the required "
                                       f"{wanted.minimum_limit:,.0f} {wanted.currency}.", [held.evidence]))
        else:
            held = unexpired[0]
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "needs_data",
                                       f"The certificate is in {held.currency}; the requirement is in {wanted.currency}. "
                                       "Supply a same-currency limit.", [held.evidence]))

    if req.max_emr is not None:
        if packet.safety is None or packet.safety.emr is None:
            criteria.append(_criterion("safety:emr", "Safety · EMR", "needs_data", "No sourced EMR was supplied."))
        elif packet.safety.emr > req.max_emr:
            criteria.append(_criterion("safety:emr", "Safety · EMR", "fail",
                                       f"EMR {packet.safety.emr:.2f} exceeds the maximum {req.max_emr:.2f}.",
                                       [packet.safety.evidence]))
        else:
            criteria.append(_criterion("safety:emr", "Safety · EMR", "pass",
                                       f"EMR {packet.safety.emr:.2f} is at or below {req.max_emr:.2f}.",
                                       [packet.safety.evidence]))
    if req.max_trir is not None:
        if packet.safety is None or packet.safety.trir is None:
            criteria.append(_criterion("safety:trir", "Safety · TRIR", "needs_data", "No sourced TRIR was supplied."))
        elif packet.safety.trir > req.max_trir:
            criteria.append(_criterion("safety:trir", "Safety · TRIR", "fail",
                                       f"TRIR {packet.safety.trir:.2f} exceeds the maximum {req.max_trir:.2f}.",
                                       [packet.safety.evidence]))
        else:
            criteria.append(_criterion("safety:trir", "Safety · TRIR", "pass",
                                       f"TRIR {packet.safety.trir:.2f} is at or below {req.max_trir:.2f}.",
                                       [packet.safety.evidence]))

    financial = packet.financial
    for key, label, required, stated in (
        ("financial:revenue", "Financial · annual revenue", req.min_annual_revenue,
         financial.annual_revenue if financial else None),
        ("financial:bonding", "Financial · bonding capacity", req.min_bonding_capacity,
         financial.bonding_capacity if financial else None),
    ):
        if required is None:
            continue
        if financial is None or stated is None:
            criteria.append(_criterion(key, label, "needs_data", "No sourced financial figure was supplied."))
        elif financial.currency != req.currency:
            criteria.append(_criterion(key, label, "needs_data",
                                       f"The financial evidence is in {financial.currency}; the requirement is in {req.currency}. "
                                       "Supply a comparable basis.", [financial.evidence]))
        elif stated < required:
            criteria.append(_criterion(key, label, "fail",
                                       f"{label.split(' · ')[1].title()} {stated:,.0f} {financial.currency} is below the "
                                       f"required {required:,.0f}.", [financial.evidence]))
        elif financial.fiscal_year < packet.as_of.year - 2:
            criteria.append(_criterion(key, label, "flag",
                                       f"The latest financial evidence is for fiscal year {financial.fiscal_year}; "
                                       "request a current statement.", [financial.evidence]))
        else:
            criteria.append(_criterion(key, label, "pass",
                                       f"{stated:,.0f} {financial.currency} for fiscal year {financial.fiscal_year} meets the requirement.",
                                       [financial.evidence]))

    if req.require_litigation_disclosure:
        if packet.litigation is None:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "needs_data",
                                       "No litigation or disclosure record was supplied."))
        elif packet.litigation.disclosures:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "flag",
                                       "The packet discloses matters that need legal review: "
                                       + "; ".join(packet.litigation.disclosures) + ".", [packet.litigation.evidence]))
        else:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "pass",
                                       "The packet states no litigation or disclosure matters.", [packet.litigation.evidence]))

    for required in req.required_certifications:
        held_records = [record for record in packet.certifications if _matches(required, record.name)]
        if not held_records:
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "needs_data",
                                       f"No {required} certificate was supplied."))
            continue
        valid = [record for record in held_records if record.expires_on is None or record.expires_on >= packet.as_of]
        if valid:
            held = max(valid, key=lambda record: record.expires_on or date.max)
            expires = f" through {held.expires_on.isoformat()}" if held.expires_on else ""
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "pass",
                                       f"Certificate supplied{expires}.", [held.evidence]))
        else:
            held = max(held_records, key=lambda record: record.expires_on or date.min)
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "fail",
                                       f"The certificate expired on {held.expires_on.isoformat()}.", [held.evidence]))

    if req.required_category is not None or req.min_largest_unit is not None:
        held_records = [record for record in packet.capacity
                        if req.required_category is None or _matches(req.required_category, record.category)]
        label = "Capacity · " + (req.required_category or "largest unit")
        if not held_records:
            criteria.append(_criterion("capacity", label, "needs_data",
                                       f"No capacity record for {req.required_category or 'the required category'} was supplied."))
        else:
            compatible = [record for record in held_records
                          if req.capacity_unit is None or _matches(req.capacity_unit, record.unit)]
            if not compatible:
                held = held_records[0]
                criteria.append(_criterion("capacity", label, "needs_data",
                                           f"The capacity record is in {held.unit}; the requirement is in {req.capacity_unit}. "
                                           "Supply a comparable unit.", [held.evidence]))
            else:
                meeting = [record for record in compatible
                           if req.min_largest_unit is None or record.largest_unit >= req.min_largest_unit]
                if meeting:
                    held = max(meeting, key=lambda record: record.largest_unit)
                    criteria.append(_criterion("capacity", label, "pass",
                                               f"Largest documented unit {held.largest_unit:g} {held.unit} meets the requirement.",
                                               [held.evidence]))
                else:
                    held = max(compatible, key=lambda record: record.largest_unit)
                    criteria.append(_criterion("capacity", label, "fail",
                                               f"Largest documented unit {held.largest_unit:g} {held.unit} is below the required "
                                               f"{req.min_largest_unit:g}.", [held.evidence]))

    counts = {status: sum(criterion.status == status for criterion in criteria)
              for status in ("pass", "flag", "fail", "needs_data")}
    if not criteria:
        status: Literal["pass", "pass_with_flags", "fail", "needs_data"] = "needs_data"
        summary = "No pre-qualification criteria were supplied."
    elif counts["fail"]:
        status, summary = "fail", f"{counts['fail']} criterion(s) failed on the supplied evidence."
    elif counts["needs_data"]:
        status, summary = "needs_data", f"{counts['needs_data']} criterion(s) lack the evidence needed to decide."
    elif counts["flag"]:
        status, summary = "pass_with_flags", f"{counts['flag']} criterion(s) need human review before approval."
    else:
        status, summary = "pass", "Every supplied criterion passed on the supplied evidence."

    human = [f"{criterion.label}: {criterion.status} — {criterion.finding}"
             for criterion in criteria if criterion.status in {"flag", "fail", "needs_data"}]
    assessed = sum(criterion.status != "needs_data" for criterion in criteria)
    return VendorPrequalification(
        vendor=packet.legal_name, packet_source=packet.packet_source,
        packet_sha256=hashlib.sha256(json.dumps(packet.model_dump(mode="json"), sort_keys=True).encode()).hexdigest(),
        as_of=packet.as_of, status=status, criteria=criteria, counts=counts, summary=summary,
        confidence=round(assessed / len(criteria), 3) if criteria else 0.0,
        confidence_basis=(
            f"{assessed}/{len(criteria)} criteria have supplied evidence; this is evidence completeness, "
            "not a probability that the vendor performs."
        ),
        needs_human=human or ["A named buyer still approves or rejects the vendor; this scorecard is a pre-screen."],
        limitations=[
            "Packet text is buyer-supplied; signatures, issuer databases and policy binding are not verified.",
            "Insurance limits are compared as stated; aggregate versus per-occurrence basis is not evaluated unless labelled.",
            "Safety, financial and capacity figures are not independently audited.",
            "A pass is not an award, a contract or a guarantee of availability.",
        ],
    )
