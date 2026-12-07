"""Source-backed vendor discovery and document pre-qualification.

Discovery reads a buyer registry and can query supported official award sources.
It never generates a company. Pre-qualification scores a supplied evidence
packet against buyer criteria; missing evidence becomes a question, not a pass.
"""
from __future__ import annotations

import base64
import binascii
from collections import Counter
import hashlib
from http.client import HTTPException
import json
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from .equipment_catalog import category_synonym
from .ingest import MAX_DOCUMENT_BYTES, ParsedDocument, parse_bytes
from .scope import Currency, Text
from .telemetry import ReviewedOutput, measured
from .vendor_identity import AwardIdentityReport, summarize_award_identity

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


def _entity(value: str) -> tuple[str, ...]:
    name = re.sub(r"\(synthetic\)", "", value, flags=re.I)
    tokens = re.findall(r"[^\W_]+", name.casefold())
    suffix = {"llc", "limited", "ltd", "incorporated", "inc", "corp", "corporation", "pvt", "private"}
    while tokens and tokens[-1] in suffix:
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
    if not candidates:
        return None, "unsupported"
    # Prefer a claim which has both its own source and retrieval date. Within the
    # same evidence tier use the freshest date, then stable citation text.
    best = min(candidates, key=lambda claim: (
        not _has_direct_citation(claim),
        -(claim.retrieved_at or entry.retrieved_at).toordinal(),
        claim.source_url or entry.source_url or "", claim.quote, claim.value,
    ))
    return best, "supported"


def _has_direct_citation(claim: VendorClaim) -> bool:
    return claim.source_url is not None and claim.retrieved_at is not None


def _category_matches(required: str, offered: str) -> bool:
    if _NEGATIVE.search(offered):
        return False
    request_key = " ".join(required.casefold().split())
    source_key = " ".join(offered.casefold().split())
    # Do not broaden technology, ratings, or qualifiers through normalization.
    canonical = category_synonym(request_key)
    return bool(canonical and category_synonym(source_key) == canonical) or _matches(required, offered)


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


class PublicAwardWindow(BaseModel, extra="forbid"):
    from_date: date
    to_date: date
    max_releases: Annotated[int, Field(ge=1, le=100)] = 30

    @model_validator(mode="after")
    def check_period(self):
        if not 0 <= (self.to_date - self.from_date).days <= 90:
            raise ValueError("Use a chronological award window of at most 90 days.")
        return self


class PublicUSAwardWindow(PublicAwardWindow):
    psc_code: Annotated[str, Field(pattern=r"^[A-Z0-9]{4}$")]
    performance_state: Annotated[str, Field(pattern=r"^[A-Z]{2}$")] | None = None

    @model_validator(mode="after")
    def check_federal_reporting_dates(self):
        if self.from_date < date(2007, 10, 1):
            raise ValueError("USAspending award search supports dates from 2007-10-01.")
        return self


class VendorDiscoveryRequest(BaseModel, extra="forbid"):
    category: Text
    as_of: date | None = None
    capabilities: list[Text] = Field(default_factory=list)
    certifications: list[Text] = Field(default_factory=list)
    location: Text | None = None
    max_candidates: Annotated[int, Field(ge=1, le=50)] = 10
    registry: list[VendorRegistryEntry] = Field(default_factory=list)
    max_registry_age_days: Annotated[int, Field(ge=1, le=3650)] | None = None
    public_uk_awards: PublicAwardWindow | None = None
    public_us_awards: PublicUSAwardWindow | None = None

    @model_validator(mode="after")
    def check_temporal_inputs(self):
        if self.max_registry_age_days is not None and self.as_of is None:
            raise ValueError("Provide as_of when requiring registry freshness.")
        if self.as_of and any(
            window and window.to_date > self.as_of for window in (self.public_uk_awards, self.public_us_awards)
        ):
            raise ValueError("The public-award window extends beyond as_of.")
        return self



class MatchedClaim(BaseModel):
    value: str
    quote: str
    source_url: str | None = None
    retrieved_at: date | None = None
    citation_basis: Literal["claim_source_and_date", "registry_fallback"] = "registry_fallback"


class VendorRankingEvidence(BaseModel):
    method: Literal["registry_citation_quality_v1"] = "registry_citation_quality_v1"
    oldest_evidence_date: date
    age_days_at_reference: int = Field(ge=0)
    reference_date: date
    directly_cited_capabilities: int = Field(ge=0)
    directly_cited_certifications: int = Field(ge=0)
    matched_claim_count: int = Field(ge=0)
    direct_citation_fraction: float | None = Field(default=None, ge=0, le=1)
    freshness_component: float = Field(ge=0, le=1)
    location_evidence: Literal["not_requested", "buyer_registry_label_only"]


class VendorCandidate(BaseModel):
    evidence_coverage: float = Field(default=0.0, ge=0, le=1)
    decision_confidence: None = None
    legal_name: str
    website: str | None = None
    location: str
    source_url: str | None = None
    retrieved_at: date | None = None
    current_availability: Literal["unknown"] = "unknown"
    supplier_risk: Literal["not_assessed"] = "not_assessed"
    ranking_basis: str = (
        "Buyer-supplied citation quality and freshness only; not supplier performance, verified risk or award suitability."
    )
    ranking_evidence: VendorRankingEvidence | None = None
    tied_candidate_count: int = Field(default=1, ge=1)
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


class PublicAwardCitation(BaseModel):
    award_id: str | None = None
    notice_id: str
    matched_award_titles: list[str]
    related_lots: list[str]
    published_date: date
    source_url: Url


class PublicVendorAwardLead(BaseModel):
    supplier_id: str
    display_name: str
    publisher_legal_name: str | None = None
    publisher_company_id: str | None = None
    publisher_company_id_scheme: str | None = None
    publisher_website: str | None = None
    website_verified: Literal[False] = False
    country: str | None = None
    locality: str | None = None
    source_status: Literal["publisher_reported_historical_award"]
    current_availability: Literal["unknown"] = "unknown"
    capacity: Literal["unknown"] = "unknown"
    evidence: PublicAwardCitation


class PublicAwardConcentration(BaseModel):
    distinct_publisher_ids: int
    lead_count: int
    highest_lead_count_for_one_id: int
    basis: str


class PublicAwardSearch(BaseModel):
    publisher: Literal["UK Find a Tender"]
    source_status: Literal["queried", "unavailable"] = "queried"
    source_url: Url | None = None
    source_sha256: str | None = None
    retrieved_at: date | None = None
    release_count: int | None = None
    more_pages: bool | None = None
    location_excluded_count: int | None = None
    withheld_scope_award_count: int | None = Field(default=None, ge=0)
    supplier_concentration: PublicAwardConcentration | None = None
    award_identity: AwardIdentityReport | None = None
    leads: list[PublicVendorAwardLead] = Field(default_factory=list)


class FederalAwardCitation(BaseModel):
    award_id: str
    publisher_award_id: str
    psc_code: str
    psc_title: str | None = None
    performance_start_date: date
    publisher_performance_country_code: str | None = None
    publisher_performance_subdivision_code: str | None = None
    awarding_agency: str | None = None
    description_excerpt: str | None = None
    source_url: Url


class PublicFederalAwardLead(BaseModel):
    recipient_name: str
    publisher_recipient_uei: str | None = None
    reported_performance_state: str | None = None
    reported_performance_country: str | None = None
    performance_location_status: Literal["publisher_country_and_subdivision_agree", "us_subdivision_unestablished"] = "us_subdivision_unestablished"
    supplier_location_verified: Literal[False] = False
    availability: Literal["unknown"] = "unknown"
    current_capacity: Literal["unknown"] = "unknown"
    source_status: Literal["publisher_reported_historical_prime_contract"]
    evidence: FederalAwardCitation


class PublicFederalAwardSearch(BaseModel):
    publisher: Literal["USAspending.gov"]
    source_status: Literal["queried", "unavailable"]
    source_url: Url
    source_sha256: str | None = None
    retrieved_at: datetime | None = None
    from_date: date
    to_date: date
    requested_psc_code: str
    performance_state_filter: str | None = None
    returned_count: int | None = None
    more_pages: bool | None = None
    withheld_count: int | None = None
    withheld_performance_location_count: int | None = Field(default=None, ge=0)
    reason: str | None = None
    award_identity: AwardIdentityReport | None = None
    leads: list[PublicFederalAwardLead] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class VendorDiscoveryResult(ReviewedOutput):
    source_verification: Literal["buyer_registry_only", "buyer_registry_and_public_award_leads"] = "buyer_registry_only"
    public_award_search: PublicAwardSearch | None = None
    public_us_award_search: PublicFederalAwardSearch | None = None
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
    public_search = None
    if request.public_uk_awards:
        from .vendor_public import find_uk_award_leads

        window = request.public_uk_awards
        try:
            public_search = find_uk_award_leads(
                request.category, window.from_date, window.to_date, window.max_releases,
            )
            if request.location:
                prior_count = len(public_search["leads"])
                region = request.location.strip().casefold()
                if region in {"uk", "gb"}:
                    region = "united kingdom"
                public_search["leads"] = [
                    lead for lead in public_search["leads"]
                    if _matches(region, " ".join(str(lead[key] or "") for key in ("locality", "country")))
                ]
                public_search["location_excluded_count"] = prior_count - len(public_search["leads"])
            public_search["award_identity"] = summarize_award_identity(public_search["leads"], "GB-COH")
            counts: dict[str, int] = {}
            for lead in public_search["leads"]:
                counts[lead["supplier_id"]] = 1 + counts.get(lead["supplier_id"], 0)
            public_search["supplier_concentration"] = {
                "distinct_publisher_ids": len(counts), "lead_count": len(public_search["leads"]),
                "highest_lead_count_for_one_id": max(counts.values(), default=0),
                "basis": "Publisher party IDs only; they are not legal entity IDs, market diversity or spending.",
            }
        except (ValueError, OSError, HTTPException):
            public_search = {"publisher": "UK Find a Tender", "source_status": "unavailable", "leads": []}
    public_us_search = None
    if request.public_us_awards:
        from .vendor_us import ENDPOINT, find_us_award_leads

        us_window = request.public_us_awards
        try:
            public_us_search = find_us_award_leads(
                us_window.psc_code, us_window.from_date, us_window.to_date,
                us_window.max_releases, us_window.performance_state,
            )
            public_us_search["award_identity"] = summarize_award_identity(public_us_search["leads"], "US-UEI")
        except (OSError, ValueError, HTTPException):
            public_us_search = {
                "publisher": "USAspending.gov", "source_status": "unavailable", "source_url": ENDPOINT,
                "from_date": us_window.from_date, "to_date": us_window.to_date,
                "requested_psc_code": us_window.psc_code, "performance_state_filter": us_window.performance_state,
                "reason": "Official search could not be retrieved or did not return valid prime-award results.",
            }
    public = ({
        "source_verification": "buyer_registry_and_public_award_leads",
        "public_award_search": public_search,
        "public_us_award_search": public_us_search,
    } if public_search is not None or public_us_search is not None else {})
    scope_notice = ("Public award leads are historical and were not scored as qualified candidates."
                    if public
                    else "Discovery is limited to the buyer-supplied registry; no open-market search is performed.")
    if not request.registry:
        return VendorDiscoveryResult(
            **public,
            status="needs_data", request=request, candidates=[], excluded=[], none_found=False,
            summary=("No current vendor registry was supplied. Any public award leads are separate and require review."
                     if public else "No vendor registry was supplied. Pharos does not search the open market or invent vendors."),
            confidence=0.0,
            confidence_basis="No registry entries were available to evaluate.",
            needs_human=["Supply a vendor registry with a source URL and retrieval date for every entry."],
            limitations=[
                scope_notice,
                "A registry match does not confirm availability, capacity, price, lead time or certification status.",
            ],
        )

    candidates: list[VendorCandidate] = []
    excluded: list[ExcludedVendor] = []
    # Do not combine unsupported facts across affiliate or similarly named records.
    # Deduplicate only identical normalized names and locations on identical cited source pages.
    seen_entries: set[tuple] = set()
    score_date = request.as_of or max((row.retrieved_at for row in request.registry if row.retrieved_at), default=None)
    ordered_entries = sorted(request.registry, key=lambda row: -(row.retrieved_at.toordinal() if row.retrieved_at else 0))
    def entry_identity(entry: VendorRegistryEntry) -> tuple:
        return (_entity(entry.legal_name), tuple(sorted(_tokens(entry.location))), entry.source_url)

    newest_rows: dict[tuple, tuple[date, VendorRegistryEntry]] = {}
    conflicted: set[tuple] = set()
    for entry in ordered_entries:
        if not entry.source_url or not entry.retrieved_at or (request.as_of and entry.retrieved_at > request.as_of):
            continue
        key = entry_identity(entry)
        newest = newest_rows.setdefault(key, (entry.retrieved_at, entry))
        if entry.retrieved_at == newest[0]:
            # Compare meaningful category and assertion content, not presentation order.
            def assertions(row: VendorRegistryEntry) -> tuple:
                groups = tuple(frozenset(claim.model_dump_json() for claim in group)
                               for group in (row.capabilities, row.certifications))
                return (frozenset(row.categories), row.website, *groups)
            if assertions(entry) != assertions(newest[1]):
                conflicted.add(key)

    for entry in ordered_entries:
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
        if (request.max_registry_age_days is not None and request.as_of is not None
                and (request.as_of - entry.retrieved_at).days > request.max_registry_age_days):
            excluded.append(ExcludedVendor(legal_name=entry.legal_name, source_url=entry.source_url,
                                          reason="Registry row is older than the requested evidence window."))
            continue
        identity = entry_identity(entry)
        if identity in conflicted:
            excluded.append(ExcludedVendor(legal_name=entry.legal_name, source_url=entry.source_url,
                                          reason="Conflicting latest same-date registry rows; reconcile their claims with the cited source."))
            continue
        if identity in seen_entries:
            excluded.append(ExcludedVendor(legal_name=entry.legal_name, source_url=entry.source_url,
                                          reason="Duplicate name, location and source; only the newest record was evaluated."))
            continue
        seen_entries.add(identity)
        if not any(_category_matches(request.category, category) for category in entry.categories):
            excluded.append(ExcludedVendor(
                legal_name=entry.legal_name, source_url=entry.source_url,
                reason=f"Registry categories do not cover {request.category!r}.",
            ))
            continue

        matched_capabilities, missing_capabilities, unsupported_capabilities = [], [], []
        for required in request.capabilities:
            viable = [claim for claim in entry.capabilities
                      if (request.max_registry_age_days is None or request.as_of is None
                          or (request.as_of - (claim.retrieved_at or entry.retrieved_at)).days <= request.max_registry_age_days)]
            claim, claim_status = _find_claim(required, viable, entry, request.as_of)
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
                    citation_basis="claim_source_and_date" if _has_direct_citation(claim) else "registry_fallback",
                ))
        matched_certifications, missing_certifications, unsupported_certifications = [], [], []
        for required in request.certifications:
            viable = [claim for claim in entry.certifications
                      if (request.max_registry_age_days is None or request.as_of is None
                          or (request.as_of - (claim.retrieved_at or entry.retrieved_at)).days <= request.max_registry_age_days)]
            claim, claim_status = _find_claim(required, viable, entry, request.as_of, certification=True)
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
                    citation_basis="claim_source_and_date" if _has_direct_citation(claim) else "registry_fallback",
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

        # Coverage remains distinct from ranking. Use the oldest relied-upon
        # assertion date; a freshly collected registry cannot refresh a stale claim.
        coverage = 1.0
        oldest = min([entry.retrieved_at, *(
            claim.retrieved_at for claim in matched_capabilities + matched_certifications if claim.retrieved_at
        )])
        reference_date = score_date or entry.retrieved_at
        age_days = max(0, (reference_date - oldest).days)
        freshness = 365 / (365 + age_days)
        direct_caps = sum(claim.citation_basis == "claim_source_and_date" for claim in matched_capabilities)
        direct_certs = sum(claim.citation_basis == "claim_source_and_date" for claim in matched_certifications)
        claim_count = len(matched_capabilities) + len(matched_certifications)
        direct_share = (direct_caps + direct_certs) / claim_count if claim_count else None
        ranking_score = round(0.75 + 0.15 * freshness + 0.10 * (direct_share or 0), 6)
        ranking_evidence = VendorRankingEvidence(
            oldest_evidence_date=oldest, age_days_at_reference=age_days, reference_date=reference_date,
            directly_cited_capabilities=direct_caps, directly_cited_certifications=direct_certs,
            matched_claim_count=claim_count, direct_citation_fraction=direct_share,
            freshness_component=freshness,
            location_evidence="buyer_registry_label_only" if request.location is not None else "not_requested",
        )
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
            score=ranking_score, ranking_evidence=ranking_evidence, confidence=coverage, evidence_coverage=coverage,
            confidence_basis=(
                "Every required capability and certification is matched to a quoted registry claim with a source URL "
                "and retrieval date; the registry itself is buyer-supplied."
            ),
            needs_human=needs_human,
        ))

    candidates.sort(key=lambda c: (-c.score, -(c.retrieved_at.toordinal() if c.retrieved_at else 0), c.legal_name.casefold()))
    score_counts = Counter(candidate.score for candidate in candidates)
    for candidate in candidates:
        candidate.tied_candidate_count = score_counts[candidate.score]
    total_matches = len(candidates)
    candidates = candidates[: request.max_candidates]
    omitted = total_matches - len(candidates)
    if not candidates:
        return VendorDiscoveryResult(
            **public,
            status="none_found", request=request, candidates=[], excluded=excluded, none_found=True,
            summary=(
                f"No supplied registry entry matched every required criterion for {request.category!r}. "
                + ("Historical public award leads, where found, are listed separately."
                   if public else "Pharos did not search the open market or generate a vendor.")
            ),
            confidence=0.0,
            confidence_basis="No registry entry matched all required criteria with cited evidence.",
            needs_human=["Supply additional sourced vendors, or confirm which requirement can be relaxed."],
            limitations=[
                scope_notice,
                "No vendor is proposed when the registry cannot evidence every requirement.",
            ],
        )
    limitations = [
        scope_notice,
        "A registry match does not confirm availability, capacity, price, lead time or certification status.",
        "Vendor financial, safety and legal standing are not assessed here; run vendor pre-qualification next.",
    ]
    needs_human = sorted({item for candidate in candidates for item in candidate.needs_human})
    if omitted:
        limitations.insert(0, f"{omitted} additional matching entr{'y was' if omitted == 1 else 'ies were'} omitted by "
                               f"max_candidates={request.max_candidates}; this cutoff is not a supplier suitability judgement.")
        needs_human.append(f"Review the {omitted} omitted match{'es' if omitted != 1 else ''} by raising max_candidates.")
    summary = (
        f"{len(candidates)} of {total_matches} matching supplied registry entr"
        f"{'y is' if total_matches == 1 else 'ies are'} shown for {request.category!r}."
        if omitted else
        f"{len(candidates)} supplied registry entr{'y' if len(candidates) == 1 else 'ies'} matched every required "
        f"criterion for {request.category!r}."
    )
    return VendorDiscoveryResult(
        **public,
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


class VendorDetachedSignature(BaseModel, extra="forbid"):
    key_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
    signature_base64: Annotated[str, Field(min_length=88, max_length=88)]


class VendorOriginalDocument(BaseModel, extra="forbid"):
    document: Text
    content_base64: Annotated[str, Field(min_length=4, max_length=4 * ((MAX_DOCUMENT_BYTES + 2) // 3))]


    detached_signature: VendorDetachedSignature | None = None


class PrequalificationRequest(BaseModel, extra="forbid"):
    packet: VendorPacket
    requirements: PrequalificationRequirements
    require_original_documents: bool = False
    original_documents: list[VendorOriginalDocument] = Field(default_factory=list, max_length=12)
    check_uk_sanctions: bool = False
    require_trusted_document_signatures: bool = False


class CriterionResult(BaseModel):
    key: str
    label: str
    status: VendorStatus
    finding: str
    evidence: list[PacketEvidence] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
    provenance: Literal["buyer_excerpt_only", "original_bytes_checked", "original_missing_or_mismatched",
                        "publisher_sanctions_list"] = "buyer_excerpt_only"


class UKSanctionsScreen(BaseModel):
    source_url: Url
    requested_as_of: date
    method: str
    status: Literal["unavailable", "no_name_match", "potential_name_match"]
    reason: str | None = None
    report_date: date | None = None
    sha256: str | None = None
    designation_ids: list[str] = Field(default_factory=list)
    limitations: list[str]


class VendorDocumentSignatureCheck(BaseModel):
    document: str
    signature_status: Literal["not_supplied", "invalid", "untrusted_signer", "verified_trusted_key",
                              "verification_unavailable", "document_unavailable"]
    document_sha256: str | None = None
    key_id: str | None = None
    trusted_key_fingerprint_sha256: str | None = None
    issuer_status: Literal["not_independently_vetted"] = "not_independently_vetted"


class VendorPrequalification(ReviewedOutput):
    vendor: str
    packet_source: str
    packet_sha256: str
    as_of: date
    status: Literal["pass", "pass_with_flags", "fail", "needs_data"]
    criteria: list[CriterionResult]
    source_verification: Literal["buyer_excerpts_only", "buyer_document_bytes_checked"] = "buyer_excerpts_only"
    original_document_checks: Literal["not_requested", "complete", "incomplete"] = "not_requested"
    sanctions_screen: UKSanctionsScreen | None = None
    document_signatures: list[VendorDocumentSignatureCheck] = Field(default_factory=list)
    decision_confidence: None = None
    counts: dict[str, int]
    summary: str
    notice: str = (
        "Pre-qualification only. Pharos compares supplied packet text with buyer criteria; it does not verify "
        "issuer identity, credential registries or insurance binding, and it never awards a contract."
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


_CREDENTIAL_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{1,127}")
_CREDENTIAL_TYPE = {"license": r"licen[cs]e", "certificate": "certificate", "policy": r"(?:insurance\s+)?policy"}
_POLICY_ANCHOR = re.compile(
    r"(?:^|[;·]\s*)(?:insurance\s+)?policy\s+"
    r"(?:(?:number|no\.?|id)\s*[:#]?\s*|#\s*)?([A-Za-z0-9][A-Za-z0-9_./-]{1,127})(?![\w./-])", re.I,
)


def _exact_policy_id(quote: str) -> str | None:
    identifiers = {value.casefold() for value in _POLICY_ANCHOR.findall(quote) if re.search(r"\d", value)}
    return next(iter(identifiers)) if len(identifiers) == 1 else None

_INACTIVE_STATUS = r"(?:revoked|suspended|expired|inactive|withdrawn|cancelled|canceled)"


def _credential_text_conflict(kind: str, identifier: str, expiry: date, text: str) -> bool:
    """Detect explicit contradictory status/date statements bound to the exact same number."""
    if not _CREDENTIAL_IDENTIFIER.fullmatch(identifier):
        return False
    marker = _CREDENTIAL_TYPE[kind]
    trigger = re.compile(
        rf"(?:^|[;·]\s*){marker}\s+(?:(?:number|no\.?|id)\s*[:#]?\s*|#\s*)?"
        rf"{re.escape(identifier)}(?![\w./-])(?P<assertion>.*)", re.I,
    )
    for line in text.splitlines():
        match = trigger.search(line.strip())
        if not match:
            continue
        # Do not carry a status or date across to a second numbered credential.
        assertion = re.split(r"[;·]\s*(?:licen[cs]e|certificate|(?:insurance\s+)?policy)\s+", match["assertion"], maxsplit=1, flags=re.I)[0]
        inactive = re.match(rf"\s+(?:(?:is|was|has been)\s+)?{_INACTIVE_STATUS}\b", assertion, re.I)
        inactive_field = re.search(rf"(?:^|[;·,:])\s*status\s*[:=]\s*{_INACTIVE_STATUS}\b", assertion, re.I)
        stated_expiries = _expiry(assertion)
        if inactive or inactive_field or (stated_expiries and stated_expiries != {expiry}):
            return True
    return False


def _original_credential_conflicts(doc: ParsedDocument, anchor: PacketEvidence,
                                   reference: tuple[str, str, date]) -> list[PacketEvidence]:
    citations = []
    for page in doc.pages:
        if page.status != "ok":
            continue
        for row, line in enumerate(page.text.splitlines(), 1):
            # Bound repeated/large machine-generated line excerpts; this is not
            # a general revocation-notice language or document layout engine.
            if len(line) > 2048 or not _credential_text_conflict(*reference, line):
                continue
            citations.append(PacketEvidence(document=anchor.document, sha256=doc.sha256, page=page.number,
                                            row=row, quote=line.strip()))
            if len(citations) == 4:
                return citations
    return citations


def _check_originals(criteria: list[CriterionResult], originals: list[VendorOriginalDocument],
                     require_signatures: bool, credential_refs: dict[str, tuple[str, str, date]]) -> list[VendorDocumentSignatureCheck]:
    """Verify submitted excerpts against exact supplied bytes, never against an inferred filename."""
    from .vendor_signatures import verify_detached

    files: dict[str, list] = {}
    checks: list[VendorDocumentSignatureCheck] = []
    signature_statuses: dict[str, str] = {}
    remaining = 24 * 1024 * 1024
    for item in originals:
        digest = fingerprint = None
        signature_status = "document_unavailable"
        try:
            if len(item.content_base64) > 4 * ((remaining + 2) // 3):
                raise ValueError("Evidence volume limit reached.")
            data = base64.b64decode(item.content_base64, validate=True)
            remaining -= len(data)
            if remaining < 0:
                raise ValueError("Evidence volume limit reached.")
            digest = hashlib.sha256(data).hexdigest()
            if item.detached_signature:
                signature_status, fingerprint = verify_detached(
                    data, item.detached_signature.key_id, item.detached_signature.signature_base64
                )
            else:
                signature_status = "not_supplied"
            document = parse_bytes(item.document, data, "vendor_evidence")
        except (ValueError, binascii.Error):
            document = None
        files.setdefault(item.document, []).append(document)
        checks.append(VendorDocumentSignatureCheck(
            document=item.document, signature_status=signature_status, document_sha256=digest,
            key_id=item.detached_signature.key_id if item.detached_signature else None,
            trusted_key_fingerprint_sha256=fingerprint,
        ))
        signature_statuses[item.document] = signature_status

    for criterion in criteria:
        if not criterion.evidence:
            continue
        problems = []
        cited_documents: dict[str, tuple[ParsedDocument, PacketEvidence]] = {}
        for ev in criterion.evidence:
            related = files.get(ev.document, [])
            doc = related[0] if len(related) == 1 else None
            if doc is None or not ev.sha256 or ev.sha256 != doc.sha256:
                problems.append(f"{ev.document}: missing, duplicate, or incorrect original/hash")
                continue
            if ev.page is None:
                problems.append(f"{ev.document}: an exact page is required")
                continue
            page = next((page for page in doc.pages if page.number == ev.page and page.status == "ok"), None)
            if page is None:
                problems.append(f"{ev.document}: the cited page was not readable")
                continue
            text = page.text
            if ev.row is not None:
                lines = text.splitlines()
                text = lines[ev.row - 1] if ev.row <= len(lines) else ""
            quote = " ".join(ev.quote.casefold().split())
            normalized = " ".join(text.casefold().split())
            if not quote or not re.search(r"(?<!\w)" + re.escape(quote) + r"(?![\w]|[.,]\d)", normalized):
                problems.append(f"{ev.document}: no matching quotation on the cited page/row")
            else:
                cited_documents[ev.document] = (doc, ev)
        if problems:
            criterion.status = "needs_data"
            criterion.confidence = 0.0
            criterion.provenance = "original_missing_or_mismatched"
            criterion.finding = "Original-document check needs review: " + "; ".join(problems) + "."
        else:
            criterion.provenance = "original_bytes_checked"
            if require_signatures:
                unsigned = [
                    ev.document for ev in criterion.evidence
                    if signature_statuses.get(ev.document) != "verified_trusted_key"
                ]
                if unsigned:
                    criterion.status = "needs_data"
                    criterion.confidence = 0.0
                    criterion.finding = "Trusted detached signature required for: " + ", ".join(dict.fromkeys(unsigned)) + "."
            reference = credential_refs.get(criterion.key)
            if criterion.status == "pass" and reference:
                counterevidence = [other for doc, anchor in cited_documents.values()
                                   for other in _original_credential_conflicts(doc, anchor, reference)]
                if counterevidence:
                    criterion.status = "needs_data"
                    criterion.confidence = 0.0
                    criterion.evidence.extend(counterevidence)
                    criterion.finding = (
                        "The cited original also states an inactive status or different expiry for this exact credential. "
                        "Resolve the conflict with the issuer before relying on it."
                    )
    return checks


def _legal_excerpt_binds_record(legal: LegalRecord) -> bool:
    """Screen one concise, self-contained legal record without borrowing fields."""
    parts = [" ".join(part.split()).casefold() for part in re.split(r"[·;\n]", legal.evidence.quote)]
    if len(parts) != 4 or parts[0] != " ".join(legal.legal_name.split()).casefold():
        return False

    jurisdiction = re.escape(" ".join(legal.jurisdiction.split()).casefold())
    identifier = re.escape(" ".join(legal.registration_id.split()).casefold())
    patterns = {
        "jurisdiction": rf"(?:jurisdiction\s*[:=]\s*)?{jurisdiction}",
        "identifier": rf"registration(?:\s+(?:number|no\.?|id))?(?:\s*[:=#]\s*|\s+){identifier}",
        "status": rf"status\s*[:=]\s*{legal.status}",
    }
    covered = set()
    for part in parts[1:]:
        roles = [name for name, pattern in patterns.items() if re.fullmatch(pattern, part)]
        if len(roles) != 1 or roles[0] in covered:
            return False
        covered.add(roles[0])
    return covered == patterns.keys()


@measured
def prequalify_vendor(request: PrequalificationRequest) -> VendorPrequalification:
    """Score a supplied vendor packet against licensing, insurance, safety, financial, legal and capacity criteria."""
    packet, req = request.packet, request.requirements
    criteria: list[CriterionResult] = []
    credential_refs: dict[str, tuple[str, str, date]] = {}

    legal = packet.legal
    name_match = _same_entity(legal.legal_name, packet.legal_name)
    if not name_match or not _legal_excerpt_binds_record(legal):
        criteria.append(_criterion("legal", "Legal registration", "needs_data",
                                   "Confirm one registration record citing the exact legal name, identifier, jurisdiction "
                                   "and explicit status together.", [legal.evidence]))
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
            conflicts = [other.evidence for other in held_records if other.number.casefold() == held.number.casefold()
                         and _credential_text_conflict("license", held.number, held.expires_on, other.evidence.quote)]
            key = f"license:{jurisdiction}"
            if conflicts:
                criteria.append(_criterion(
                    key, f"License · {jurisdiction}", "needs_data",
                    "The packet gives an inactive status or different expiry for this exact license. Resolve with the issuer.",
                    [held.evidence, *conflicts],
                ))
            else:
                credential_refs[key] = ("license", held.number, held.expires_on)
                criteria.append(_criterion(key, f"License · {jurisdiction}", "pass",
                                           f"The packet states license {held.number} expires {held.expires_on.isoformat()}.",
                                           [held.evidence]))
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
            key = f"insurance:{wanted.coverage}"
            policy_id = _exact_policy_id(held.evidence.quote)
            conflicts = [record.evidence for record in held_records
                         if policy_id and _credential_text_conflict("policy", policy_id, held.expires_on, record.evidence.quote)]
            if conflicts:
                criteria.append(_criterion(
                    key, label, "needs_data",
                    "The packet gives an inactive status or different expiry for this exact insurance policy. Resolve with the issuer.",
                    [held.evidence, *conflicts],
                ))
            else:
                if policy_id:
                    credential_refs[key] = ("policy", policy_id, held.expires_on)
                criteria.append(_criterion(key, label, "pass",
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
            if held.certificate_id and held.expires_on is not None:
                credential_refs[f"certification:{required}"] = ("certificate", held.certificate_id, held.expires_on)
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

    check_originals = (request.require_original_documents or bool(request.original_documents)
                       or request.require_trusted_document_signatures)
    signature_checks = (
        _check_originals(criteria, request.original_documents, request.require_trusted_document_signatures, credential_refs)
        if check_originals else []
    )
    original_document_checks = "not_requested"
    if check_originals:
        cited = [criterion for criterion in criteria if criterion.evidence]
        original_document_checks = ("complete" if cited and all(c.provenance == "original_bytes_checked" for c in cited)
                                    else "incomplete")
    sanctions_screen = None
    if request.check_uk_sanctions:
        from .vendor_sanctions import check_uk_sanctions

        sanctions_screen = check_uk_sanctions(packet.legal_name, packet.as_of)
        list_status = sanctions_screen["status"]
        statuses = {"potential_name_match": "flag", "no_name_match": "flag", "unavailable": "needs_data"}
        finding = {
            "potential_name_match": "Potential name/alias match on the UK list. Resolve legal identifiers and ownership before approval.",
            "no_name_match": "No exact legal-name or alias match in the retrieved UK list. This is not sanctions clearance.",
            "unavailable": "The official UK list could not support the requested screening date or could not be retrieved.",
        }[list_status]
        evidence = []
        if sanctions_screen.get("sha256"):
            publisher_date = date.fromisoformat(sanctions_screen["report_date"]).strftime("%d-%b-%Y")
            evidence.append(PacketEvidence(document=sanctions_screen["source_url"],
                                           quote=f"Report Date: {publisher_date}",
                                           sha256=sanctions_screen["sha256"]))
        criterion = _criterion("sanctions:uk", "Legal · UK sanctions name screening", statuses[list_status], finding, evidence)
        criterion.provenance = "publisher_sanctions_list"
        criteria.append(criterion)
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
        source_verification="buyer_document_bytes_checked" if check_originals else "buyer_excerpts_only",
        original_document_checks=original_document_checks,
        sanctions_screen=sanctions_screen, document_signatures=signature_checks,
        confidence=round(assessed / len(criteria), 3) if criteria else 0.0,
        confidence_basis=(
            f"{assessed}/{len(criteria)} criteria have supplied evidence; this is evidence completeness, "
            "not a probability that the vendor performs."
        ),
        needs_human=human or ["A named buyer still approves or rejects the vendor; this scorecard is a pre-screen."],
        limitations=[
            "Packet and original files are buyer-supplied; a byte hash or quote match does not authenticate a signer.",
            "Detached signature matching authenticates bytes against an operator-selected key only; issuer identity, "
            "embedded PDF signatures, certificate status, signing dates and policy binding are not independently vetted.",
            "Insurance limits are compared as stated; aggregate versus per-occurrence basis is not evaluated unless labelled.",
            "Safety, financial and capacity figures are not independently audited.",
            "A pass is not an award, a contract or a guarantee of availability.",
        ],
    )
