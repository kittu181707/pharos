"""Source-backed vendor discovery and document pre-qualification.

Discovery reads a registry the buyer supplies. It never searches the open market
and never generates a company. Pre-qualification scores a supplied evidence
packet against buyer criteria; missing evidence becomes a question, not a pass.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Callable, Literal, Protocol, runtime_checkable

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


_NEGATIVE = re.compile(
    r"\b(?:no|not|never|without|non[- ]certified|uncertified|expired|revoked|suspended|cancel(?:l)?ed|"
    r"pending|awaiting|planned|applied for|subject to|does(?:n.t| not)|excludes?|unlisted)\b", re.I,
)
_DATE = r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"
_EXPIRY = re.compile(rf"\b(?:expir(?:es|y|ation)(?: on| date)?|valid through)\s*[:=]?\s*({_DATE})", re.I)
_HOLDER = re.compile(r"\b(?:certificate holder|credential holder|named insured|licensee|issued to|holder)\s*[:=]\s*([^·;\n]+)", re.I)


_DOTTED_SUFFIX = re.compile(
    r"\b(?:s\.?\s*a\.?\s*r\.?\s*l\.?|s\.?\s*a\.?\s*s\.?|s\.?\s*p\.?\s*a\.?|s\.?\s*r\.?\s*l\.?|"
    r"s\.?\s*a\.?|s\.?\s*l\.?|b\.?\s*v\.?|n\.?\s*v\.?|k\.?\s*k\.?|g\.?\s*k\.?|p\.?\s*t\.?\s*y\.?)\b",
    re.I,
)
_LEGAL_SUFFIXES = {
    "llc", "limited", "ltd", "incorporated", "inc", "corp", "corporation", "pvt", "private",
    "gmbh", "ag", "kg", "ug", "mbh", "ohg", "sa", "sas", "sarl", "sl", "spa", "srl",
    "bv", "nv", "pty", "pte", "sdn", "bhd", "kk", "gk", "plc", "llp", "lp", "co", "company",
}


def _entity(value: str) -> tuple[str, ...]:
    name = re.sub(r"\(synthetic\)", "", value, flags=re.I)
    name = _DOTTED_SUFFIX.sub(lambda m: re.sub(r"[\s.]+", "", m.group(0)), name)
    tokens = re.findall(r"[^\W_]+", name.casefold())
    while tokens and tokens[-1] in _LEGAL_SUFFIXES:
        tokens.pop()
    return tuple(tokens)


def _same_entity(left: str, right: str) -> bool:
    return bool(_entity(left) and _entity(left) == _entity(right))


def _expiry(quote: str) -> set[date]:
    dates: set[date] = set()
    for value in _EXPIRY.findall(quote):
        try:
            dates.add(date.fromisoformat(value) if "-" in value else datetime.strptime(value, "%m/%d/%Y").date())
        except ValueError:
            return set()
    return dates


def _clause_supports(required: str, quote: str) -> bool:
    return any(_matches(required, clause) for clause in re.split(r"(?<!\d)\.(?=\s)|[;\n]", quote))


_CREDENTIAL = re.compile(r"\b(?:ISO\s*\d+|IECQ|AS9100|certifi\w*|UL listed|listing)\b", re.I)
_NON_ASSERTION = re.compile(
    r"\b(?:subcontractor|affiliate|parent company|customers?|clients?|distributors?|withdrawn|"
    r"intend(?:s|ed)? to|plan(?:s|ned)? to|seek(?:s|ing)?|working toward|consult(?:ant|ing)|"
    r"training|support services|require(?:s|ment)?|eligible|previously|historically|formerly)\b", re.I,
)
_CREDENTIAL_PREDICATE = re.compile(
    r"\b(?:certified(?: to| under)?|holds? (?:a |the )?|certificate\s+(?:no[.:]?\s*)?[A-Z]*\d|"
    r"(?:are|is) UL listed|actively listed)\b", re.I,
)


def _credential_assertion(required: str, quote: str, entity: str, *, holder_required: bool) -> bool:
    """Require one positive credential assertion with the same scope as the request."""
    if _NON_ASSERTION.search(quote) or _NEGATIVE.search(quote):
        return False
    holders = _HOLDER.findall(quote)
    if any(not _same_entity(holder, entity) for holder in holders):
        return False
    # A registry assertion about listed equipment is scoped to the product line.
    # An organizational certificate must identify the legal entity in the excerpt.
    if holder_required and not holders:
        return False
    for clause in re.split(r";|[\n·]", quote):
        if not _matches(required, clause):
            continue
        if not _CREDENTIAL_PREDICATE.search(clause) and not (
                holder_required and re.search(r"\bcertificate\s+(?:no[.:]?\s*)?[A-Z]*\d", quote, re.I)):
            continue
            continue
        if required.casefold() == "ul listed" and re.search(r"\b(?:may|can|optional|upon request|as specified)\b", clause, re.I):
            continue
        return True
    return False


def _find_claim(required: str, claims: list[VendorClaim], entry: VendorRegistryEntry, as_of: date | None, *, certification: bool = False) -> tuple[VendorClaim | None, str]:
    """Require an affirmative cited clause, and hold conflicting assertions."""
    matching = [claim for claim in claims if _matches(required, claim.value) or _matches(required, claim.quote)]
    if not matching:
        return None, "missing"
    candidates = []
    for claim in matching:
        quote = claim.quote
        if (_NEGATIVE.search(quote) or (claim.subject and not _same_entity(claim.subject, entry.legal_name))
                or any(not _same_entity(holder, entry.legal_name) for holder in _HOLDER.findall(quote))):
            return None, "unsupported"
        quoted_dates = _expiry(quote)
        recorded = {claim.expires_on} if claim.expires_on is not None else quoted_dates
        cutoff = as_of or claim.retrieved_at or entry.retrieved_at
        if (_EXPIRY.search(quote) and not quoted_dates) or recorded != quoted_dates or len(recorded) > 1:
            return None, "unsupported"
        if cutoff and (any(expiry < cutoff for expiry in recorded) or (as_of and (claim.retrieved_at or entry.retrieved_at) > as_of)):
            return None, "unsupported"
        if certification or _CREDENTIAL.search(required):
            if not _credential_assertion(required, quote, entry.legal_name, holder_required=certification or required.casefold() != "ul listed"):
                return None, "unsupported"
        if _matches(required, claim.value) and _clause_supports(required, quote):
            candidates.append(claim)
    return (candidates[0], "supported") if candidates else (None, "unsupported")


class VendorClaim(BaseModel, extra="forbid"):
    """One capability or certification assertion with its own citation."""

    value: Text
    quote: Text
    source_url: Url | None = None
    retrieved_at: date | None = None
    subject: Text | None = None
    expires_on: date | None = None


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
    as_of: date | None = None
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
    evidence_coverage: float = Field(default=0.0, ge=0, le=1)
    decision_confidence: None = None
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
    source_verification: Literal["buyer_registry_only"] = "buyer_registry_only"
    decision_confidence: None = None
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
        if request.as_of and entry.retrieved_at > request.as_of:
            excluded.append(ExcludedVendor(legal_name=entry.legal_name, source_url=entry.source_url,
                                          reason="The registry row was retrieved after the requested as-of date."))
            continue
        if not any(_matches(request.category, category) for category in entry.categories):
            excluded.append(ExcludedVendor(
                legal_name=entry.legal_name, source_url=entry.source_url,
                reason=f"Registry categories do not cover {request.category!r}.",
            ))
            continue

        matched_capabilities, missing_capabilities, unsupported_capabilities = [], [], []
        for required in request.capabilities:
            claim, claim_status = _find_claim(required, entry.capabilities, entry, request.as_of)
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
            claim, claim_status = _find_claim(required, entry.certifications, entry, request.as_of, certification=True)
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

        # Only matched candidates reach this point. The score measures requested-criteria coverage.
        coverage = 1.0
        needs_human = [
            f"Contact {entry.legal_name} to confirm current availability, capacity, price and lead time.",
            "Re-check the cited registry page and credential owner before relying on the packet.",
        ]
        candidates.append(VendorCandidate(
            legal_name=entry.legal_name, website=entry.website, location=entry.location,
            source_url=entry.source_url, retrieved_at=entry.retrieved_at,
            matched_capabilities=matched_capabilities, missing_capabilities=[],
            matched_certifications=matched_certifications, missing_certifications=[],
            location_match=location_match,
            score=coverage, confidence=coverage, evidence_coverage=coverage,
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
    row: Annotated[int, Field(ge=1)] | None = None
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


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
    holder: Text | None = None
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
    holder: Text | None = None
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
    holder: Text | None = None
    certificate_id: Text | None = None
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
    source_verification: Literal["buyer_excerpts_only"] = "buyer_excerpts_only"
    decision_confidence: None = None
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


def _has_number(quote: str, label: str, number: float, currency: str | None = None) -> bool:
    unit = rf"\s+{re.escape(currency)}" if currency else ""
    pattern = rf"(?:{label})\s*[:=]?{unit}\s+([0-9]+(?:,[0-9]{{3}})*(?:\.[0-9]+)?)(?!\d|[.,]\d)"
    values = {Decimal(x.replace(",", "")) for x in re.findall(pattern, quote, re.I)}
    return values == {Decimal(str(number))}


def _bound_credential(record, entity: str, reference: str) -> bool:
    quote = record.evidence.quote
    holders = _HOLDER.findall(quote)
    return (bool(holders) and all(_same_entity(holder, entity) for holder in holders)
            and (record.holder is None or _same_entity(record.holder, entity))
            and not _NEGATIVE.search(quote) and _clause_supports(reference, quote)
            and record.expires_on is not None and _expiry(quote) == {record.expires_on})


def _credential_conflict(records, identity) -> bool:
    dates: dict[str, set[date]] = {}
    for record in records:
        key = identity(record)
        if key:
            dates.setdefault(key.casefold(), set()).add(record.expires_on)
    return any(len(values) > 1 for values in dates.values())


@measured
def prequalify_vendor(request: PrequalificationRequest) -> VendorPrequalification:
    """Score a supplied vendor packet against licensing, insurance, safety, financial, legal and capacity criteria."""
    packet, req = request.packet, request.requirements
    criteria: list[CriterionResult] = []

    legal = packet.legal
    name_match = _same_entity(legal.legal_name, packet.legal_name)
    legal_parts = re.split(r"[·;\n]", legal.evidence.quote)
    legal_status = re.findall(r"\bstatus\s*[:=]\s*(active|inactive|unknown)\b", legal.evidence.quote, re.I)
    quote_supports_legal = (
        _same_entity(legal_parts[0], legal.legal_name) and _matches(legal.jurisdiction, legal.evidence.quote)
        and legal.registration_id.casefold() in legal.evidence.quote.casefold()
        and {status.casefold() for status in legal_status} == {legal.status}
    )
    if not name_match or not quote_supports_legal:
        criteria.append(_criterion("legal", "Legal registration", "needs_data",
                                   "Confirm the exact legal entity, jurisdiction and current status on the registration.", [legal.evidence]))
    elif legal.status == "inactive":
        criteria.append(_criterion("legal", "Legal registration", "fail",
                                   f"The registration evidence marks {legal.legal_name} inactive.", [legal.evidence]))
    elif legal.status == "unknown":
        criteria.append(_criterion("legal", "Legal registration", "needs_data",
                                   "The packet does not establish whether the legal registration is active.", [legal.evidence]))
    else:
        criteria.append(_criterion("legal", "Legal registration", "pass",
                                   f"{legal.legal_name} is recorded active in {legal.jurisdiction}.", [legal.evidence]))

    for jurisdiction in req.license_jurisdictions:
        held_records = [license for license in packet.licenses if _matches(jurisdiction, license.jurisdiction)]
        if not held_records:
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "needs_data",
                                       f"No license record for {jurisdiction} was supplied."))
            continue
        proven = [record for record in held_records if _bound_credential(record, packet.legal_name, record.number)
                  and _matches(jurisdiction, record.evidence.quote)]
        if not proven or _credential_conflict(held_records, lambda record: record.number):
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "needs_data",
                                       "Confirm one cited holder, license identifier and expiry for this jurisdiction.",
                                       [record.evidence for record in held_records]))
            continue
        valid = [license for license in proven if license.expires_on >= packet.as_of]
        if valid:
            held = max(valid, key=lambda license: license.expires_on)
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "pass",
                                       f"License {held.number} is valid through {held.expires_on.isoformat()}.", [held.evidence]))
        else:
            held = max(proven, key=lambda license: license.expires_on)
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "fail",
                                       f"License {held.number} expired on {held.expires_on.isoformat()}.", [held.evidence]))

    for wanted in req.insurance:
        held_records = [record for record in packet.insurance if record.coverage == wanted.coverage]
        label = f"Insurance · {wanted.coverage.replace('_', ' ')}"
        if not held_records:
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "needs_data",
                                       f"No {wanted.coverage.replace('_', ' ')} certificate was supplied."))
            continue
        proven = [record for record in held_records
                  if _bound_credential(record, packet.legal_name, wanted.coverage.replace("_", " "))
                  and _has_number(record.evidence.quote, r"each occurrence|limit|liability ·", record.limit, record.currency)]
        if not proven:
            criteria.append(_criterion(f"insurance:{wanted.coverage}", label, "needs_data",
                                       "Confirm the named insured, coverage, limit basis, currency and expiry on the certificate.",
                                       [record.evidence for record in held_records]))
            continue
        passing = [
            record for record in proven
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
        unexpired = [record for record in proven if record.expires_on >= packet.as_of]
        if not unexpired:
            held = max(proven, key=lambda record: record.expires_on)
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
        if packet.safety is None or packet.safety.emr is None or not _has_number(packet.safety.evidence.quote, r"\bEMR", packet.safety.emr):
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
        if packet.safety is None or packet.safety.trir is None or not _has_number(packet.safety.evidence.quote, r"\bTRIR", packet.safety.trir):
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
        expression = r"annual revenue" if key == "financial:revenue" else r"bonding capacity"
        if (financial is None or stated is None
                or not _has_number(financial.evidence.quote, expression, stated, financial.currency)
                or not re.search(rf"(?<!\d){financial.fiscal_year}(?!\d)", financial.evidence.document + " " + financial.evidence.quote)
                or financial.fiscal_year > packet.as_of.year):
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
        elif not re.search(r"\b(?:no|none)\s+(?:pending\s+)?(?:litigation|disclosure matters|legal proceedings)\b",
                           packet.litigation.evidence.quote, re.I):
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "needs_data",
                                       "Confirm the absence of disclosures in a cited statement.", [packet.litigation.evidence]))
        else:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "pass",
                                       "The packet states no litigation or disclosure matters.", [packet.litigation.evidence]))

    for required in req.required_certifications:
        held_records = [record for record in packet.certifications if _matches(required, record.name)]
        if not held_records:
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "needs_data",
                                       f"No {required} certificate was supplied."))
            continue
        proven = [record for record in held_records if _bound_credential(record, packet.legal_name, required)
                  and _credential_assertion(required, record.evidence.quote, packet.legal_name, holder_required=True)
                  and (not record.certificate_id or _clause_supports(record.certificate_id, record.evidence.quote))]
        contradicted = any(_NEGATIVE.search(record.evidence.quote) for record in held_records)
        if not proven or contradicted or _credential_conflict(held_records, lambda record: record.certificate_id):
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "needs_data",
                                       "Resolve certificate holder, affirmative status and expiry against the issuer.",
                                       [record.evidence for record in held_records]))
            continue
        valid = [record for record in proven if record.expires_on >= packet.as_of]
        if valid:
            held = max(valid, key=lambda record: record.expires_on or date.max)
            expires = f" through {held.expires_on.isoformat()}" if held.expires_on else ""
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "pass",
                                       f"Certificate supplied{expires}.", [held.evidence]))
        else:
            held = max(proven, key=lambda record: record.expires_on or date.min)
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
                          if (req.capacity_unit is None or _matches(req.capacity_unit, record.unit))
                          and _clause_supports(f"{record.category} {record.largest_unit:g} {record.unit}", record.evidence.quote)
                          and not _NEGATIVE.search(record.evidence.quote)]
            if not compatible:
                held = held_records[0]
                criteria.append(_criterion("capacity", label, "needs_data",
                                           "Supply an affirmative excerpt that ties the rated capacity and comparable unit to the required equipment category.", [held.evidence]))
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


# =============================================================================
# T2.9: Alias, DBA, Subsidiary & Parent Legal-Entity Resolution
# =============================================================================

_DBA_SPLIT = re.compile(r"\b(?:d/?b/?a|doing\s+business\s+as|trading\s+as|t/a|a/?k/?a)\b", re.I)


class EntityNode(BaseModel):
    """One corporate entity with optional aliases, DBAs, parent, subsidiaries, and affiliates."""

    canonical_name: Text
    aliases: list[Text] = Field(default_factory=list)
    dba_names: list[Text] = Field(default_factory=list)
    parent_entity: Text | None = None
    subsidiaries: list[Text] = Field(default_factory=list)
    affiliates: list[Text] = Field(default_factory=list)
    country_code: str | None = None


class CorporateEntityGraph(BaseModel):
    """Registry of corporate entities for alias, DBA, parent, and affiliate resolution."""

    nodes: list[EntityNode] = Field(default_factory=list)

    def _index(self) -> tuple[dict[tuple[str, ...], EntityNode], dict[str, EntityNode]]:
        by_norm: dict[tuple[str, ...], EntityNode] = {}
        by_canonical: dict[str, EntityNode] = {}
        for node in self.nodes:
            by_canonical[node.canonical_name.casefold()] = node
            for candidate in [node.canonical_name, *node.aliases, *node.dba_names]:
                key = _entity(candidate)
                if key:
                    by_norm[key] = node
        return by_norm, by_canonical

    def ultimate_parent(self, name: str) -> str:
        """Walk parent links (cycle-safe) to find the ultimate parent corporate group."""
        by_norm, by_canonical = self._index()
        parts = [p.strip() for p in _DBA_SPLIT.split(name) if p.strip()]
        node = None
        for part in parts:
            node = by_norm.get(_entity(part))
            if node is not None:
                break
        if node is None:
            return name.strip()
        seen: set[str] = set()
        cur = node
        while cur.parent_entity and cur.canonical_name.casefold() not in seen:
            seen.add(cur.canonical_name.casefold())
            parent_node = by_canonical.get(cur.parent_entity.casefold()) or by_norm.get(_entity(cur.parent_entity))
            if parent_node is None:
                return cur.parent_entity
            cur = parent_node
        return cur.canonical_name


class EntityResolutionResult(BaseModel):
    input_name: str
    normalized_tokens: tuple[str, ...]
    canonical_name: str
    ultimate_parent: str
    matched_via: Literal["exact", "normalized_suffix", "dba", "alias", "unresolved"]
    dba_names_extracted: list[str] = Field(default_factory=list)
    affiliates: list[str] = Field(default_factory=list)


def resolve_entity_name(name: str, graph: CorporateEntityGraph | None = None) -> EntityResolutionResult:
    """Resolve a vendor name, DBA string, or alias against an optional corporate entity graph."""
    parts = [p.strip() for p in _DBA_SPLIT.split(name) if p.strip()]
    primary = parts[0] if parts else name.strip()
    dba_extracted = parts[1:] if len(parts) > 1 else []
    norm_tokens = _entity(primary)

    if graph is None:
        return EntityResolutionResult(
            input_name=name,
            normalized_tokens=norm_tokens,
            canonical_name=primary,
            ultimate_parent=primary,
            matched_via="dba" if dba_extracted else "unresolved",
            dba_names_extracted=dba_extracted,
        )

    by_norm, _ = graph._index()
    for idx, part in enumerate(parts or [name]):
        node = by_norm.get(_entity(part))
        if node is not None:
            if part.casefold() == node.canonical_name.casefold():
                via: Literal["exact", "normalized_suffix", "dba", "alias", "unresolved"] = "exact"
            elif idx > 0 or any(_entity(part) == _entity(d) for d in node.dba_names):
                via = "dba"
            elif any(_entity(part) == _entity(a) for a in node.aliases):
                via = "alias"
            else:
                via = "normalized_suffix"
            return EntityResolutionResult(
                input_name=name,
                normalized_tokens=_entity(part),
                canonical_name=node.canonical_name,
                ultimate_parent=graph.ultimate_parent(node.canonical_name),
                matched_via=via,
                dba_names_extracted=dba_extracted,
                affiliates=list(dict.fromkeys([*node.subsidiaries, *node.affiliates])),
            )

    return EntityResolutionResult(
        input_name=name,
        normalized_tokens=norm_tokens,
        canonical_name=primary,
        ultimate_parent=primary,
        matched_via="dba" if dba_extracted else "unresolved",
        dba_names_extracted=dba_extracted,
    )


def are_related_entities(
    left: str,
    right: str,
    graph: CorporateEntityGraph | None = None,
) -> tuple[bool, str]:
    """Determine if two entity names refer to the same company or corporate family."""
    if left.strip().casefold() == right.strip().casefold():
        return True, "exact"
    left_parts = [p.strip() for p in _DBA_SPLIT.split(left) if p.strip()]
    right_parts = [p.strip() for p in _DBA_SPLIT.split(right) if p.strip()]
    for lp in left_parts:
        for rp in right_parts:
            if _entity(lp) and _entity(lp) == _entity(rp):
                if len(left_parts) > 1 or len(right_parts) > 1:
                    return True, "dba"
                return True, "normalized_suffix"

    if graph is not None:
        rl = resolve_entity_name(left, graph)
        rr = resolve_entity_name(right, graph)
        if rl.canonical_name.casefold() == rr.canonical_name.casefold():
            return True, rl.matched_via if rl.matched_via != "unresolved" else "alias"
        if rl.ultimate_parent.casefold() == rr.ultimate_parent.casefold():
            if rr.canonical_name.casefold() in {a.casefold() for a in rl.affiliates}:
                return True, "affiliate_or_subsidiary"
            return True, "shared_parent"
        if rr.canonical_name.casefold() in {a.casefold() for a in rl.affiliates} or rl.canonical_name.casefold() in {a.casefold() for a in rr.affiliates}:
            return True, "affiliate_or_subsidiary"

    return False, "unrelated"


# =============================================================================
# T2.8: ISO-3166 Country/Region Normalization & International Sourcing / Incoterms
# =============================================================================

class CountryInfo(BaseModel):
    alpha2: str
    alpha3: str
    name: str
    region: str
    eu_member: bool = False


_COUNTRIES: list[CountryInfo] = [
    CountryInfo(alpha2="US", alpha3="USA", name="United States", region="North America"),
    CountryInfo(alpha2="CA", alpha3="CAN", name="Canada", region="North America"),
    CountryInfo(alpha2="MX", alpha3="MEX", name="Mexico", region="North America"),
    CountryInfo(alpha2="GB", alpha3="GBR", name="United Kingdom", region="Europe"),
    CountryInfo(alpha2="DE", alpha3="DEU", name="Germany", region="Europe", eu_member=True),
    CountryInfo(alpha2="FR", alpha3="FRA", name="France", region="Europe", eu_member=True),
    CountryInfo(alpha2="IT", alpha3="ITA", name="Italy", region="Europe", eu_member=True),
    CountryInfo(alpha2="ES", alpha3="ESP", name="Spain", region="Europe", eu_member=True),
    CountryInfo(alpha2="NL", alpha3="NLD", name="Netherlands", region="Europe", eu_member=True),
    CountryInfo(alpha2="BE", alpha3="BEL", name="Belgium", region="Europe", eu_member=True),
    CountryInfo(alpha2="IE", alpha3="IRL", name="Ireland", region="Europe", eu_member=True),
    CountryInfo(alpha2="AT", alpha3="AUT", name="Austria", region="Europe", eu_member=True),
    CountryInfo(alpha2="SE", alpha3="SWE", name="Sweden", region="Europe", eu_member=True),
    CountryInfo(alpha2="DK", alpha3="DNK", name="Denmark", region="Europe", eu_member=True),
    CountryInfo(alpha2="FI", alpha3="FIN", name="Finland", region="Europe", eu_member=True),
    CountryInfo(alpha2="PL", alpha3="POL", name="Poland", region="Europe", eu_member=True),
    CountryInfo(alpha2="CH", alpha3="CHE", name="Switzerland", region="Europe"),
    CountryInfo(alpha2="NO", alpha3="NOR", name="Norway", region="Europe"),
    CountryInfo(alpha2="AE", alpha3="ARE", name="United Arab Emirates", region="Middle East"),
    CountryInfo(alpha2="SA", alpha3="SAU", name="Saudi Arabia", region="Middle East"),
    CountryInfo(alpha2="QA", alpha3="QAT", name="Qatar", region="Middle East"),
    CountryInfo(alpha2="KW", alpha3="KWT", name="Kuwait", region="Middle East"),
    CountryInfo(alpha2="OM", alpha3="OMN", name="Oman", region="Middle East"),
    CountryInfo(alpha2="BH", alpha3="BHR", name="Bahrain", region="Middle East"),
    CountryInfo(alpha2="IN", alpha3="IND", name="India", region="South Asia"),
    CountryInfo(alpha2="SG", alpha3="SGP", name="Singapore", region="Asia-Pacific"),
    CountryInfo(alpha2="JP", alpha3="JPN", name="Japan", region="Asia-Pacific"),
    CountryInfo(alpha2="KR", alpha3="KOR", name="South Korea", region="Asia-Pacific"),
    CountryInfo(alpha2="CN", alpha3="CHN", name="China", region="Asia-Pacific"),
    CountryInfo(alpha2="TW", alpha3="TWN", name="Taiwan", region="Asia-Pacific"),
    CountryInfo(alpha2="AU", alpha3="AUS", name="Australia", region="Asia-Pacific"),
    CountryInfo(alpha2="NZ", alpha3="NZL", name="New Zealand", region="Asia-Pacific"),
    CountryInfo(alpha2="BR", alpha3="BRA", name="Brazil", region="Latin America"),
    CountryInfo(alpha2="ZA", alpha3="ZAF", name="South Africa", region="Africa"),
]

_COUNTRY_LOOKUP: dict[str, CountryInfo] = {}
for _c in _COUNTRIES:
    _COUNTRY_LOOKUP[_c.alpha2.lower()] = _c
    _COUNTRY_LOOKUP[_c.alpha3.lower()] = _c
    _COUNTRY_LOOKUP[_c.name.lower()] = _c

_COUNTRY_ALIASES: dict[str, str] = {
    "u.s.": "US", "u.s.a.": "US", "usa": "US", "united states of america": "US",
    "uk": "GB", "u.k.": "GB", "great britain": "GB", "britain": "GB", "england": "GB",
    "uae": "AE", "u.a.e.": "AE", "dubai": "AE", "abu dhabi": "AE",
    "ksa": "SA", "kingdom of saudi arabia": "SA",
    "deutschland": "DE", "holland": "NL", "the netherlands": "NL",
    "republic of korea": "KR", "korea": "KR", "republic of singapore": "SG",
}


def normalize_country(value: str) -> CountryInfo | None:
    """Normalize a country code, name, or common alias to ISO-3166 CountryInfo."""
    cleaned = re.sub(r"\s+", " ", (value or "").strip()).lower()
    if not cleaned:
        return None
    if cleaned in _COUNTRY_LOOKUP:
        return _COUNTRY_LOOKUP[cleaned]
    alias_code = _COUNTRY_ALIASES.get(cleaned)
    if alias_code:
        return _COUNTRY_LOOKUP.get(alias_code.lower())
    # Also check trailing country token in location strings like "Munich, Germany" or "Austin, TX, US"
    parts = [p.strip().lower() for p in re.split(r"[,;/]+", value) if p.strip()]
    for part in reversed(parts):
        if part in _COUNTRY_LOOKUP:
            return _COUNTRY_LOOKUP[part]
        if part in _COUNTRY_ALIASES:
            return _COUNTRY_LOOKUP.get(_COUNTRY_ALIASES[part].lower())
    return None


class IncotermRule(BaseModel):
    code: str
    name: str
    seller_pays_main_freight: bool
    seller_pays_insurance: bool
    seller_clears_import_customs: bool
    risk_transfer_point: str


INCOTERMS_2020: dict[str, IncotermRule] = {
    "EXW": IncotermRule(code="EXW", name="Ex Works", seller_pays_main_freight=False, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Seller premises"),
    "FCA": IncotermRule(code="FCA", name="Free Carrier", seller_pays_main_freight=False, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Named carrier / place"),
    "FAS": IncotermRule(code="FAS", name="Free Alongside Ship", seller_pays_main_freight=False, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Alongside vessel at port of shipment"),
    "FOB": IncotermRule(code="FOB", name="Free On Board", seller_pays_main_freight=False, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="On board vessel at port of shipment"),
    "CFR": IncotermRule(code="CFR", name="Cost and Freight", seller_pays_main_freight=True, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="On board vessel at port of shipment"),
    "CIF": IncotermRule(code="CIF", name="Cost Insurance and Freight", seller_pays_main_freight=True, seller_pays_insurance=True, seller_clears_import_customs=False, risk_transfer_point="On board vessel at port of shipment"),
    "CPT": IncotermRule(code="CPT", name="Carriage Paid To", seller_pays_main_freight=True, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Handover to first carrier"),
    "CIP": IncotermRule(code="CIP", name="Carriage and Insurance Paid To", seller_pays_main_freight=True, seller_pays_insurance=True, seller_clears_import_customs=False, risk_transfer_point="Handover to first carrier"),
    "DAP": IncotermRule(code="DAP", name="Delivered at Place", seller_pays_main_freight=True, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Ready for unloading at named destination"),
    "DPU": IncotermRule(code="DPU", name="Delivered at Place Unloaded", seller_pays_main_freight=True, seller_pays_insurance=False, seller_clears_import_customs=False, risk_transfer_point="Unloaded at named destination"),
    "DDP": IncotermRule(code="DDP", name="Delivered Duty Paid", seller_pays_main_freight=True, seller_pays_insurance=True, seller_clears_import_customs=True, risk_transfer_point="Ready for unloading at destination, duties paid"),
}


class SourcingEvaluationRequest(BaseModel):
    vendor: Text
    origin_country: Text
    destination_country: Text
    quoted_price: Annotated[Decimal, Field(ge=0)]
    currency: Currency
    incoterm: str | None = None
    tariff_pct: float = Field(default=0.0, ge=0.0, le=200.0)
    estimated_freight: Annotated[Decimal, Field(ge=0)] = Decimal("0")
    estimated_insurance: Annotated[Decimal, Field(ge=0)] = Decimal("0")
    customs_clearance_fee: Annotated[Decimal, Field(ge=0)] = Decimal("0")
    customs_lead_time_weeks: float = Field(default=0.0, ge=0.0)


class SourcingEvaluationResult(BaseModel):
    vendor: str
    origin: CountryInfo | None
    destination: CountryInfo | None
    cross_border: bool
    incoterm_rule: IncotermRule | None
    tariff_amount: Decimal
    buyer_freight_adder: Decimal
    buyer_insurance_adder: Decimal
    buyer_customs_adder: Decimal
    landed_cost: Decimal
    customs_lead_time_weeks: float
    holds: list[str] = Field(default_factory=list)


def evaluate_international_sourcing(req: SourcingEvaluationRequest) -> SourcingEvaluationResult:
    """Normalize origin/destination ISO-3166 countries and compute landed cost under Incoterms 2020."""
    origin = normalize_country(req.origin_country)
    dest = normalize_country(req.destination_country)
    holds: list[str] = []
    if origin is None:
        holds.append(f"Unrecognized origin country: {req.origin_country!r}.")
    if dest is None:
        holds.append(f"Unrecognized destination country: {req.destination_country!r}.")

    cross_border = bool(origin and dest and origin.alpha2 != dest.alpha2)
    rule: IncotermRule | None = None
    if req.incoterm:
        code = req.incoterm.strip().upper().split()[0]
        rule = INCOTERMS_2020.get(code)
        if rule is None:
            holds.append(f"Unrecognized Incoterm {req.incoterm!r}; specify a valid Incoterms 2020 code.")
    else:
        holds.append("No Incoterm stated; confirm freight, insurance, and import duty responsibility.")

    tariff_amt = Decimal("0")
    freight_adder = Decimal("0")
    ins_adder = Decimal("0")
    customs_adder = Decimal("0")

    if cross_border:
        if rule is None or not rule.seller_pays_main_freight:
            freight_adder = req.estimated_freight
        if rule is None or not rule.seller_pays_insurance:
            ins_adder = req.estimated_insurance
        if rule is None or not rule.seller_clears_import_customs:
            tariff_amt = (req.quoted_price * Decimal(str(req.tariff_pct)) / Decimal("100")).quantize(Decimal("0.01"))
            customs_adder = req.customs_clearance_fee

    landed = req.quoted_price + freight_adder + ins_adder + tariff_amt + customs_adder
    return SourcingEvaluationResult(
        vendor=req.vendor,
        origin=origin,
        destination=dest,
        cross_border=cross_border,
        incoterm_rule=rule,
        tariff_amount=tariff_amt,
        buyer_freight_adder=freight_adder,
        buyer_insurance_adder=ins_adder,
        buyer_customs_adder=customs_adder,
        landed_cost=landed,
        customs_lead_time_weeks=req.customs_lead_time_weeks if cross_border else 0.0,
        holds=holds,
    )


# =============================================================================
# T2.11: Single-Source & Geographic Concentration Risk Scoring
# =============================================================================

class VendorSourcingRecord(BaseModel):
    vendor: Text
    country: Text
    award_share: float = Field(default=1.0, gt=0.0)


class ConcentrationRiskReport(BaseModel):
    total_vendors: int
    unique_corporate_groups: int
    unique_countries: int
    unique_regions: int
    corporate_hhi: float
    country_hhi: float
    region_hhi: float
    corporate_shares: dict[str, float]
    country_shares: dict[str, float]
    region_shares: dict[str, float]
    single_source_risk: bool
    high_geographic_concentration: bool
    high_corporate_concentration: bool
    risk_score: float = Field(ge=0.0, le=100.0)
    risk_level: Literal["low", "moderate", "high", "critical"]
    findings: list[str]


def assess_concentration_risk(
    records: list[VendorSourcingRecord],
    graph: CorporateEntityGraph | None = None,
) -> ConcentrationRiskReport:
    """Assess single-source, corporate-family, and geographic concentration risk using HHI."""
    if not records:
        return ConcentrationRiskReport(
            total_vendors=0, unique_corporate_groups=0, unique_countries=0, unique_regions=0,
            corporate_hhi=1.0, country_hhi=1.0, region_hhi=1.0,
            corporate_shares={}, country_shares={}, region_shares={},
            single_source_risk=True, high_geographic_concentration=True, high_corporate_concentration=True,
            risk_score=100.0, risk_level="critical",
            findings=["No qualified vendors supplied; 100% supply risk."],
        )

    total_weight = sum(r.award_share for r in records)
    corp_buckets: dict[str, float] = {}
    country_buckets: dict[str, float] = {}
    region_buckets: dict[str, float] = {}

    for rec in records:
        w = rec.award_share / total_weight
        res = resolve_entity_name(rec.vendor, graph)
        corp_key = res.ultimate_parent
        corp_buckets[corp_key] = corp_buckets.get(corp_key, 0.0) + w

        c_info = normalize_country(rec.country)
        c_key = c_info.alpha2 if c_info else rec.country.strip().upper()
        r_key = c_info.region if c_info else "Unknown"
        country_buckets[c_key] = country_buckets.get(c_key, 0.0) + w
        region_buckets[r_key] = region_buckets.get(r_key, 0.0) + w

    corp_hhi = round(sum(s * s for s in corp_buckets.values()), 4)
    country_hhi = round(sum(s * s for s in country_buckets.values()), 4)
    region_hhi = round(sum(s * s for s in region_buckets.values()), 4)

    single_source = len(corp_buckets) <= 1
    max_country_share = max(country_buckets.values())
    max_corp_share = max(corp_buckets.values())
    high_geo = max_country_share >= 0.70 or len(country_buckets) <= 1
    high_corp = max_corp_share >= 0.70 or single_source

    # Composite 0-100 score: 50% corporate HHI + 35% country HHI + 15% region HHI
    score = round(min(100.0, (0.50 * corp_hhi + 0.35 * country_hhi + 0.15 * region_hhi) * 100.0), 2)
    if single_source or score >= 80.0:
        level: Literal["low", "moderate", "high", "critical"] = "critical"
    elif score >= 55.0:
        level = "high"
    elif score >= 35.0:
        level = "moderate"
    else:
        level = "low"

    findings: list[str] = []
    if single_source:
        only_group = next(iter(corp_buckets))
        findings.append(f"Single-source corporate concentration: all {len(records)} vendor(s) resolve to '{only_group}'.")
    elif high_corp:
        top_corp = max(corp_buckets, key=lambda k: corp_buckets[k])
        findings.append(f"High corporate concentration: '{top_corp}' accounts for {corp_buckets[top_corp]:.0%} of supply.")
    if high_geo:
        top_c = max(country_buckets, key=lambda k: country_buckets[k])
        findings.append(f"High geographic concentration: '{top_c}' accounts for {country_buckets[top_c]:.0%} of supply.")
    if not findings:
        findings.append("Supply base is diversified across multiple independent corporate groups and countries.")

    return ConcentrationRiskReport(
        total_vendors=len(records),
        unique_corporate_groups=len(corp_buckets),
        unique_countries=len(country_buckets),
        unique_regions=len(region_buckets),
        corporate_hhi=corp_hhi,
        country_hhi=country_hhi,
        region_hhi=region_hhi,
        corporate_shares={k: round(v, 4) for k, v in sorted(corp_buckets.items())},
        country_shares={k: round(v, 4) for k, v in sorted(country_buckets.items())},
        region_shares={k: round(v, 4) for k, v in sorted(region_buckets.items())},
        single_source_risk=single_source,
        high_geographic_concentration=high_geo,
        high_corporate_concentration=high_corp,
        risk_score=score,
        risk_level=level,
        findings=findings,
    )


# =============================================================================
# T3.12: Country-Specific Qualification Rulebooks (US, EU, UK, AE, SA, IN, SG)
# =============================================================================

class CountryRulebook(BaseModel):
    code: Literal["US", "EU", "UK", "AE", "SA", "IN", "SG"]
    jurisdiction_name: str
    default_currency: Currency
    required_registrations: list[str]
    required_tax_ids: list[str]
    mandatory_product_standards: list[str]
    recommended_certifications: list[str]
    safety_or_local_content_rules: list[str]


COUNTRY_RULEBOOKS: dict[str, CountryRulebook] = {
    "US": CountryRulebook(
        code="US",
        jurisdiction_name="United States",
        default_currency="USD",
        required_registrations=["State Secretary of State Good Standing", "SAM.gov / DUNS-UEI (if federal)"],
        required_tax_ids=["W-9", "EIN"],
        mandatory_product_standards=["UL", "ANSI/IEEE", "NFPA 70 / NEC"],
        recommended_certifications=["ISO 9001", "OSHA 300A"],
        safety_or_local_content_rules=["EMR <= 1.00", "Buy American / BABA check if public"],
    ),
    "EU": CountryRulebook(
        code="EU",
        jurisdiction_name="European Union",
        default_currency="EUR",
        required_registrations=["National Commercial Register", "EORI"],
        required_tax_ids=["EU VAT"],
        mandatory_product_standards=["CE Marking", "EN / IEC", "RoHS / REACH"],
        recommended_certifications=["ISO 9001", "ISO 14001", "ISO 45001"],
        safety_or_local_content_rules=["GDPR data processing compliance", "EU Directive 2014/35/EU (LVD)"],
    ),
    "UK": CountryRulebook(
        code="UK",
        jurisdiction_name="United Kingdom",
        default_currency="GBP",
        required_registrations=["Companies House Active Status"],
        required_tax_ids=["UK VAT", "UTR"],
        mandatory_product_standards=["UKCA or CE", "BS EN / IEC"],
        recommended_certifications=["ISO 9001", "ISO 45001", "CHAS / SafeContractor"],
        safety_or_local_content_rules=["HSE compliance", "Modern Slavery Act statement (if threshold)"],
    ),
    "AE": CountryRulebook(
        code="AE",
        jurisdiction_name="United Arab Emirates",
        default_currency="AED",
        required_registrations=["DED / Free Zone Trade License", "Chamber of Commerce Membership"],
        required_tax_ids=["UAE TRN (VAT)"],
        mandatory_product_standards=["ESMA / EQM", "DEWA / ADDC / ADQCC approval"],
        recommended_certifications=["ISO 9001", "ISO 14001", "ISO 45001"],
        safety_or_local_content_rules=["ICV (In-Country Value) certificate"],
    ),
    "SA": CountryRulebook(
        code="SA",
        jurisdiction_name="Saudi Arabia",
        default_currency="SAR",
        required_registrations=["Commercial Registration (CR)", "Chamber of Commerce"],
        required_tax_ids=["ZATCA VAT Certificate"],
        mandatory_product_standards=["SASO / SABER", "SEC / Saudi Aramco vendor approval"],
        recommended_certifications=["ISO 9001", "ISO 45001"],
        safety_or_local_content_rules=["Saudization (Nitaqat) certificate", "GOSI compliance"],
    ),
    "IN": CountryRulebook(
        code="IN",
        jurisdiction_name="India",
        default_currency="INR",
        required_registrations=["MCA / CIN Incorporation", "Factory / Udyam MSME (if applicable)"],
        required_tax_ids=["GSTIN", "PAN"],
        mandatory_product_standards=["BIS / ISI", "CEA / IS Standards"],
        recommended_certifications=["ISO 9001", "ISO 45001"],
        safety_or_local_content_rules=["EPFO / ESIC labor compliance", "Make in India Class-I/II declaration (if public)"],
    ),
    "SG": CountryRulebook(
        code="SG",
        jurisdiction_name="Singapore",
        default_currency="SGD",
        required_registrations=["ACRA BizFile (UEN)"],
        required_tax_ids=["IRAS GST Registration (if taxable)"],
        mandatory_product_standards=["EMA / SPRING", "SS / IEC Standards"],
        recommended_certifications=["ISO 9001", "bizSAFE Level 3+"],
        safety_or_local_content_rules=["MOM WSH compliance", "BCA CRS workhead (if construction)"],
    ),
}


class CountryQualificationInput(BaseModel):
    vendor: Text
    country: Text
    registrations: list[str] = Field(default_factory=list)
    tax_ids: list[str] = Field(default_factory=list)
    product_standards: list[str] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    safety_or_local_docs: list[str] = Field(default_factory=list)


class CountryQualificationResult(BaseModel):
    vendor: str
    rulebook_code: str
    status: Literal["pass", "needs_data", "unsupported_jurisdiction"]
    matched_items: list[str] = Field(default_factory=list)
    missing_registrations: list[str] = Field(default_factory=list)
    missing_tax_ids: list[str] = Field(default_factory=list)
    missing_standards: list[str] = Field(default_factory=list)
    completeness: float = Field(ge=0.0, le=1.0)
    needs_human: list[str] = Field(default_factory=list)


def _resolve_rulebook_code(country: str) -> str | None:
    cleaned = (country or "").strip().upper()
    if cleaned in COUNTRY_RULEBOOKS:
        return cleaned
    c_info = normalize_country(country)
    if c_info is None:
        return None
    if c_info.alpha2 == "GB":
        return "UK"
    if c_info.alpha2 in COUNTRY_RULEBOOKS:
        return c_info.alpha2
    if c_info.eu_member:
        return "EU"
    return None


def evaluate_country_qualification(inp: CountryQualificationInput) -> CountryQualificationResult:
    """Evaluate a vendor's supplied credentials against a country-specific rulebook."""
    code = _resolve_rulebook_code(inp.country)
    if code is None:
        return CountryQualificationResult(
            vendor=inp.vendor,
            rulebook_code=inp.country,
            status="unsupported_jurisdiction",
            completeness=0.0,
            needs_human=[f"No country qualification rulebook configured for {inp.country!r}."],
        )

    book = COUNTRY_RULEBOOKS[code]

    def _has_any(required_list: list[str], supplied_list: list[str]) -> tuple[list[str], list[str]]:
        matched, missing = [], []
        for req in required_list:
            req_options = [opt.strip() for opt in re.split(r"\s*/\s*|\s+or\s+", req, flags=re.I)]
            if any(_matches(opt, sup) for opt in req_options for sup in supplied_list):
                matched.append(req)
            else:
                missing.append(req)
        return matched, missing

    m_reg, miss_reg = _has_any(book.required_registrations, inp.registrations)
    m_tax, miss_tax = _has_any(book.required_tax_ids, inp.tax_ids)
    m_std, miss_std = _has_any(book.mandatory_product_standards, [*inp.product_standards, *inp.certifications])

    matched = m_reg + m_tax + m_std
    total_req = len(book.required_registrations) + len(book.required_tax_ids) + len(book.mandatory_product_standards)
    completeness = round(len(matched) / total_req, 3) if total_req else 1.0

    needs_human: list[str] = []
    if miss_reg:
        needs_human.append(f"Missing {code} registration(s): {', '.join(miss_reg)}.")
    if miss_tax:
        needs_human.append(f"Missing {code} tax ID(s): {', '.join(miss_tax)}.")
    if miss_std:
        needs_human.append(f"Missing {code} product standard(s): {', '.join(miss_std)}.")

    return CountryQualificationResult(
        vendor=inp.vendor,
        rulebook_code=code,
        status="pass" if not needs_human else "needs_data",
        matched_items=matched,
        missing_registrations=miss_reg,
        missing_tax_ids=miss_tax,
        missing_standards=miss_std,
        completeness=completeness,
        needs_human=needs_human,
    )


# =============================================================================
# T3.11: Signed vs Unsigned vs Cryptographically Verified Document Classification
# =============================================================================

DocumentVerificationTier = Literal[
    "cryptographically_verified",
    "signed",
    "unsigned",
    "invalid_signature",
]


class DocumentSignatureInfo(BaseModel):
    document_name: Text
    sha256: str | None = None
    has_signature: bool = False
    signature_type: Literal[
        "none", "wet_ink", "electronic_image", "pkcs7", "x509", "pgp", "docusign_audit"
    ] = "none"
    signer_name: str | None = None
    signer_role: str | None = None
    signed_at: date | None = None
    certificate_thumbprint: str | None = None
    signature_verified: bool | None = None
    tamper_detected: bool = False


class DocumentClassificationResult(BaseModel):
    document_name: str
    tier: DocumentVerificationTier
    binding_eligible: bool
    trust_weight: float = Field(ge=0.0, le=1.0)
    rationale: str
    needs_human: list[str] = Field(default_factory=list)


_CRYPTO_SIG_TYPES = {"pkcs7", "x509", "pgp", "docusign_audit"}


def classify_document_verification(doc: DocumentSignatureInfo) -> DocumentClassificationResult:
    """Classify a submitted vendor document as cryptographically_verified, signed, unsigned, or invalid_signature."""
    if doc.tamper_detected or doc.signature_verified is False:
        return DocumentClassificationResult(
            document_name=doc.document_name,
            tier="invalid_signature",
            binding_eligible=False,
            trust_weight=0.0,
            rationale="Signature verification failed or post-signing tampering was detected.",
            needs_human=[f"Reject or re-request {doc.document_name!r}: invalid or tampered signature."],
        )

    if doc.has_signature and doc.signature_type in _CRYPTO_SIG_TYPES and doc.signature_verified is True and doc.signer_name:
        return DocumentClassificationResult(
            document_name=doc.document_name,
            tier="cryptographically_verified",
            binding_eligible=True,
            trust_weight=1.0,
            rationale=f"Cryptographic signature ({doc.signature_type}) verified for signer {doc.signer_name!r}.",
            needs_human=[],
        )

    if doc.has_signature and doc.signature_type != "none" and doc.signer_name:
        return DocumentClassificationResult(
            document_name=doc.document_name,
            tier="signed",
            binding_eligible=True,
            trust_weight=0.75,
            rationale=f"Document carries a {doc.signature_type} signature by {doc.signer_name!r}, without cryptographic verification.",
            needs_human=[f"Confirm authenticity of non-cryptographic signature on {doc.document_name!r}."],
        )

    return DocumentClassificationResult(
        document_name=doc.document_name,
        tier="unsigned",
        binding_eligible=False,
        trust_weight=0.25,
        rationale="Document is unsigned or lacks an identifiable signer.",
        needs_human=[f"Request an executed/signed copy of {doc.document_name!r} before binding approval."],
    )


# =============================================================================
# T2.3, T3.3, T3.4, T3.5, T3.7: Pluggable Registry / License / Public-Record Verifier
# =============================================================================

RecordType = Literal[
    "corporate_registry",
    "contractor_license",
    "tax_compliance",
    "sanctions_debarment",
    "certification_issuer",
]

VerificationStatus = Literal[
    "verified",
    "mismatch",
    "not_found",
    "expired",
    "flagged",
    "unverified_offline",
]


class VerificationQuery(BaseModel):
    record_type: RecordType
    entity_name: Text
    identifier: str | None = None
    jurisdiction: str | None = None
    as_of: date | None = None


class VerificationResult(BaseModel):
    query: VerificationQuery
    verifier_name: str
    status: VerificationStatus
    matched_entity: str | None = None
    matched_identifier: str | None = None
    expires_on: date | None = None
    source_reference: str | None = None
    checked_at: date | None = None
    details: str


@runtime_checkable
class RegistryVerifier(Protocol):
    """Protocol for pluggable corporate, license, tax, sanctions, or issuer verifiers."""

    name: str
    record_types: tuple[RecordType, ...]

    def verify(self, query: VerificationQuery) -> VerificationResult:
        ...


class StaticTableVerifier:
    """Deterministic verifier backed by a caller-supplied table of public-record snapshots."""

    def __init__(self, name: str, record_types: tuple[RecordType, ...], records: list[dict[str, Any]]) -> None:
        self.name = name
        self.record_types = record_types
        self.records = records

    def verify(self, query: VerificationQuery) -> VerificationResult:
        for rec in self.records:
            rec_type = rec.get("record_type")
            if rec_type and rec_type != query.record_type:
                continue
            rec_id = rec.get("identifier")
            rec_entity = str(rec.get("entity_name", ""))
            id_match = bool(query.identifier and rec_id and query.identifier.strip().casefold() == str(rec_id).strip().casefold())
            entity_match = _same_entity(query.entity_name, rec_entity)
            if not (id_match or entity_match):
                continue
            if query.identifier and rec_id and not id_match:
                return VerificationResult(
                    query=query, verifier_name=self.name, status="mismatch",
                    matched_entity=rec_entity, matched_identifier=str(rec_id),
                    source_reference=rec.get("source_reference"),
                    details=f"Identifier mismatch: expected {query.identifier!r}, registry has {rec_id!r}.",
                )
            if rec.get("flagged") or rec.get("debarred") or rec.get("sanctioned"):
                return VerificationResult(
                    query=query, verifier_name=self.name, status="flagged",
                    matched_entity=rec_entity, matched_identifier=rec_id,
                    source_reference=rec.get("source_reference"),
                    details=str(rec.get("details") or "Entity flagged on sanctions/debarment list."),
                )
            exp = rec.get("expires_on")
            if isinstance(exp, str):
                exp = date.fromisoformat(exp)
            if exp and query.as_of and exp < query.as_of:
                return VerificationResult(
                    query=query, verifier_name=self.name, status="expired",
                    matched_entity=rec_entity, matched_identifier=rec_id, expires_on=exp,
                    source_reference=rec.get("source_reference"),
                    details=f"Record expired on {exp.isoformat()}.",
                )
            return VerificationResult(
                query=query, verifier_name=self.name, status="verified",
                matched_entity=rec_entity, matched_identifier=rec_id, expires_on=exp,
                source_reference=rec.get("source_reference"),
                checked_at=query.as_of,
                details=str(rec.get("details") or "Record verified against supplied registry snapshot."),
            )

        # For sanctions_debarment, absence from a populated sanctions list means verified clear;
        # for corporate/license/tax/certification, absence means not_found.
        if query.record_type == "sanctions_debarment":
            return VerificationResult(
                query=query, verifier_name=self.name, status="verified",
                checked_at=query.as_of,
                details="No sanctions or debarment match found in supplied screening list.",
            )
        return VerificationResult(
            query=query, verifier_name=self.name, status="not_found",
            checked_at=query.as_of,
            details="No matching record found in supplied registry snapshot.",
        )


class CallableVerifier:
    """Adapter wrapping a callable `(VerificationQuery) -> VerificationResult`."""

    def __init__(self, name: str, record_types: tuple[RecordType, ...], fn: Callable[[VerificationQuery], VerificationResult]) -> None:
        self.name = name
        self.record_types = record_types
        self._fn = fn

    def verify(self, query: VerificationQuery) -> VerificationResult:
        return self._fn(query)


class NullOfflineVerifier:
    """Fallback verifier when no live or snapshot registry is configured."""

    name = "offline_stub"
    record_types: tuple[RecordType, ...] = (
        "corporate_registry", "contractor_license", "tax_compliance", "sanctions_debarment", "certification_issuer",
    )

    def verify(self, query: VerificationQuery) -> VerificationResult:
        return VerificationResult(
            query=query,
            verifier_name=self.name,
            status="unverified_offline",
            details="No live registry adapter configured; external public-record verification is required.",
        )


class VerifierRegistry:
    """Manages pluggable registry verifiers by record type."""

    def __init__(self) -> None:
        self._verifiers: list[RegistryVerifier] = []

    def register(self, verifier: RegistryVerifier) -> None:
        self._verifiers.append(verifier)

    def get_for(self, record_type: RecordType) -> RegistryVerifier:
        for v in reversed(self._verifiers):
            if record_type in v.record_types:
                return v
        return NullOfflineVerifier()

    def verify(self, query: VerificationQuery) -> VerificationResult:
        return self.get_for(query.record_type).verify(query)


class PublicRecordVerificationReport(BaseModel):
    overall_status: Literal["cleared", "flagged", "incomplete"]
    results: list[VerificationResult]
    needs_human: list[str] = Field(default_factory=list)


def run_public_record_checks(
    queries: list[VerificationQuery],
    registry: VerifierRegistry | None = None,
) -> PublicRecordVerificationReport:
    """Run all public-record, license, tax, and sanctions checks via the pluggable registry."""
    reg = registry or VerifierRegistry()
    results = [reg.verify(q) for q in queries]
    needs_human: list[str] = []
    has_flag = False
    has_incomplete = False

    for res in results:
        if res.status in {"flagged", "mismatch", "expired"}:
            has_flag = True
            needs_human.append(f"{res.query.record_type} ({res.query.entity_name}): {res.status} — {res.details}")
        elif res.status in {"not_found", "unverified_offline"}:
            has_incomplete = True
            needs_human.append(f"{res.query.record_type} ({res.query.entity_name}): {res.status} — {res.details}")

    if has_flag:
        overall: Literal["cleared", "flagged", "incomplete"] = "flagged"
    elif has_incomplete or not results:
        overall = "incomplete"
    else:
        overall = "cleared"

    return PublicRecordVerificationReport(
        overall_status=overall,
        results=results,
        needs_human=needs_human,
    )
