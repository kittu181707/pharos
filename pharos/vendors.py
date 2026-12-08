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
from typing import Annotated, Any, Callable, ClassVar, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, BeforeValidator, Field, model_validator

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
    r"lapsed?|terminated|pending|awaiting|planned|applied for|subject to|does(?:n.t| not)|excludes?|unlisted)\b", re.I,
)
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE = (rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}"
         rf"|\d{{1,2}}(?:st|nd|rd|th)?[\s-]+(?:of\s+)?{_MONTH}\.?,?[\s-]+\d{{4}}"
         rf"|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})")
_EXPIRY = re.compile(
    rf"\b(?:expir(?:es|ed|ing|y|ation)(?:\s+(?:on|date|day))*|valid\s+(?:until|till|through|thru)(?:\s+(?:on|date))?"
    rf"|good\s+(?:until|through))\s*[:=]?\s*({_DATE})(?![\w/-])", re.I)
_MONTH_NUMBER = {name: number for number, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _parse_date(value: str) -> date:
    """Parse one ISO, US numeric (MM/DD/YYYY) or spelled-out ("30 June 2027", "June 30, 2027") date."""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    if "/" in value:
        return datetime.strptime(value, "%m/%d/%Y").date()
    match = (re.fullmatch(rf"(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s-]+(?:of\s+)?(?P<m>{_MONTH})\.?,?[\s-]+(?P<y>\d{{4}})", value, re.I)
             or re.fullmatch(rf"(?P<m>{_MONTH})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})", value, re.I))
    if not match:
        raise ValueError(value)
    return date(int(match["y"]), _MONTH_NUMBER[match["m"][:3].casefold()], int(match["d"]))
_HOLDER = re.compile(r"\b(?:certificate holder|credential holder|named insured|licensee|issued to|holder)\s*[:=]\s*([^·;|\n]+)", re.I)


_DOTTED_SUFFIX = re.compile(
    r"\b(?:s\.?\s*a\.?\s*r\.?\s*l\.?|s\.?\s*a\.?\s*s\.?|s\.?\s*p\.?\s*a\.?|s\.?\s*r\.?\s*l\.?|"
    r"s\.?\s*a\.?|s\.?\s*l\.?|b\.?\s*v\.?|n\.?\s*v\.?|k\.?\s*k\.?|g\.?\s*k\.?|p\.?\s*t\.?\s*y\.?)\b",
    re.I,
)
_LEGAL_SUFFIXES = {
    "llc", "limited", "ltd", "incorporated", "inc", "corp", "corporation", "pvt", "private",
    "gmbh", "ag", "kg", "ug", "mbh", "ohg", "sa", "sas", "sarl", "sl", "spa", "srl",
    "bv", "nv", "pty", "pte", "sdn", "bhd", "kk", "gk", "plc", "llp", "lp",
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


_US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "PR": "Puerto Rico",
}
_STATE_BY_NAME = {name.casefold(): code for code, name in _US_STATES.items()}


def _state_code(value: str) -> str | None:
    """The USPS code for a US state, territory or DC written as a name or as a postal code."""
    text = " ".join(value.replace(".", " ").split())
    if text.upper() in _US_STATES and (len(text) == 2):
        return text.upper()
    return _STATE_BY_NAME.get(text.casefold())


def _jurisdiction_aliases(value: str) -> list[str]:
    """Spellings that name the same jurisdiction (state name <-> postal code); otherwise the value itself."""
    code = _state_code(value)
    return [value] if code is None else [value, code, _US_STATES[code]]


def _jurisdiction_match(required: str, offered: str) -> bool:
    code = _state_code(required)
    if code is not None:
        return _state_code(offered) == code
    return _matches(required, offered)


def _jurisdiction_in_text(jurisdiction: str, text: str) -> bool:
    """The text names the jurisdiction; a two-letter postal code counts only when written in capitals."""
    code = _state_code(jurisdiction)
    if code is None:
        return _matches(jurisdiction, text)
    return (_matches(_US_STATES[code], text)
            or re.search(rf"(?<![A-Za-z0-9]){code}(?![A-Za-z0-9])", text) is not None)


_COVERAGE_WORDS = {
    "general_liability": (r"general\s+liability", "CGL", "GL"),
    "products_liability": (r"products?\s+liability", r"products?[\s/-]+completed\s+operations", "PCO"),
    "workers_compensation": (r"workers['’]?\s+comp(?:ensation)?", "WC"),
    "auto": (r"auto(?:mobile)?(?:\s+liability)?", "AL"),
    "umbrella": (r"umbrella", r"excess\s+liability", "XS"),
}
_COVERAGE_ALIASES = {
    "gl": "general_liability", "cgl": "general_liability", "commercial_general_liability": "general_liability",
    "general_liability": "general_liability",
    "products_liability": "products_liability", "products": "products_liability", "product_liability": "products_liability",
    "pco": "products_liability", "products_completed_operations": "products_liability",
    "wc": "workers_compensation", "workers_comp": "workers_compensation", "workers_compensation": "workers_compensation",
    "workman_s_compensation": "workers_compensation", "workmens_compensation": "workers_compensation",
    "workers_compensation_and_employers_liability": "workers_compensation",
    "auto": "auto", "al": "auto", "auto_liability": "auto", "automobile": "auto", "automobile_liability": "auto",
    "commercial_auto": "auto", "business_auto": "auto",
    "umbrella": "umbrella", "excess": "umbrella", "excess_liability": "umbrella", "umbrella_liability": "umbrella",
    "excess_umbrella": "umbrella", "umbrella_excess": "umbrella", "xs": "umbrella",
}


def _normalize_coverage(value):
    """Map common insurance abbreviations and spellings (GL, CGL, WC, Auto/AL, Umbrella) to the full line."""
    if not isinstance(value, str):
        return value
    key = re.sub(r"[^a-z0-9]+", "_", value.casefold().replace("'", "").replace("’", "")).strip("_")
    return _COVERAGE_ALIASES.get(key, value)


def _coverage_named(coverage: str, text: str) -> bool:
    """The text names the coverage line in full or by its standard abbreviation (capital letters only for 2-3 letters)."""
    for alternative in _COVERAGE_WORDS[coverage]:
        flags = 0 if re.fullmatch(r"[A-Z]{2,3}", alternative) else re.I
        if re.search(rf"(?<![A-Za-z0-9])(?:{alternative})(?![A-Za-z])", text, flags):
            return True
    return False


def _expiry(quote: str) -> set[date]:
    dates: set[date] = set()
    for value in _EXPIRY.findall(quote):
        try:
            dates.add(_parse_date(value))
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


_RELATED_CAPABILITY = re.compile(
    r"\b(?:sister compan(?:y|ies)|parent compan(?:y|ies)|affiliates?|subsidiar(?:y|ies)|"
    r"partner compan(?:y|ies)|group compan(?:y|ies)|subcontractors?|third part(?:y|ies)|"
    r"another (?:company|vendor|supplier)|on behalf of|purchased from|can source from|"
    r"through (?:our|its|their) (?:partner|network|supplier))\b", re.I,
)
_CAPABILITY_ACTION = re.compile(
    r"\b(?:manufactur(?:e|es|ing)|produc(?:e|es)|builds?|assembles?|makes?|"
    r"suppl(?:y|ies)|sells?|provides?|offers?|distributes?|resells?|stocks?|owns?)(?=\s)", re.I,
)
_RESALE_AUTHORITY = re.compile(
    r"\b(?:authori[sz]ed|appointed|licensed)\s+(?:(?:exclusive|regional|official)\s+)?"
    r"(?:reseller|distributor|dealer)\b"
    r"|\b(?:authori[sz]ed|appointed|licensed)\s+to\s+(?:sell|resell|distribute)\b", re.I,
)
_RESALE_APPOINTMENT = re.compile(
    r"\b(?:appoints?|authori[sz]es?|licenses?)\s+(?P<actor>[^:;]+?)\s+"
    r"(?:to\s+(?:sell|resell|distribute)|as\s+(?:(?:an?|its|the|authori[sz]ed|exclusive|official)\s+)*"
    r"(?:reseller|dealer|distributor))\b", re.I,
)
_RESALE_WITHOUT_AUTHORITY = re.compile(
    r"\b(?:resells?|resold|resellers?|broker(?:s|ed|ing)?|dealers?|distributors?|distributes?)\b", re.I,
)
_MANUFACTURING_REQUIREMENT = re.compile(r"\b(?:manufactur\w*|in[- ]house|own factory|produc(?:e|es|tion))\b", re.I)
_PASSIVE_CAPABILITY = re.compile(
    r"\b(?:manufactured|made|produced|built|assembled|supplied|sold|distributed)\s+by\s+", re.I,
)
_NONCURRENT_CAPABILITY = re.compile(
    r"\b(?:formerly|previously|historically|in the past|"
    r"(?:plans?|intends?|expects?|seeks?|hopes?|proposes?|will|would|might)(?:\s+to)?\s+"
    r"(?:be|suppl\w*|sell|resell|manufactur\w*|authori[sz]\w*|appoint\w*))\b", re.I,
)


def _capability_actor(prefix: str, entity: str) -> bool:
    """An explicit action must belong to the registry entity, not a related maker."""
    subject = re.sub(
        r"(?:\s+(?:are|is|has been|have been|currently|directly|also|officially|commercially|locally|an?|the))+$",
        "", prefix.strip(), flags=re.I,
    ).strip(" :–—,")
    return subject.casefold() == "we" or (bool(subject) and _same_entity(subject, entity))


def _capability_assertion(required: str, quote: str, entity: str) -> bool:
    """Keep registry descriptions, but do not transfer a third party's capacity."""
    for clause in re.split(r"[;\n·|]|\.(?=\s+[A-Z])", quote):
        clause = clause.strip()
        if not _matches(required, clause) or _NONCURRENT_CAPABILITY.search(clause):
            continue
        appointment = _RESALE_APPOINTMENT.search(clause)
        if appointment:
            if not _MANUFACTURING_REQUIREMENT.search(required) and _same_entity(appointment["actor"], entity):
                return True
            continue
        authority = _RESALE_AUTHORITY.search(clause)
        if authority:
            if not _MANUFACTURING_REQUIREMENT.search(required) and _capability_actor(clause[:authority.start()], entity):
                return True
            continue
        if _RELATED_CAPABILITY.search(clause) or _RESALE_WITHOUT_AUTHORITY.search(clause):
            continue
        passive = _PASSIVE_CAPABILITY.search(clause)
        if passive:
            if _same_entity(clause[passive.end():], entity):
                return True
            continue
        action = _CAPABILITY_ACTION.search(clause)
        if action and not _capability_actor(clause[:action.start()], entity):
            continue
        # A noun-only line in the cited registry (e.g. an equipment rating) can
        # describe that entity's product; an explicitly attributed action cannot.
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
        credential = certification or _CREDENTIAL.search(required)
        if credential:
            if not _credential_assertion(required, quote, entry.legal_name, holder_required=certification or required.casefold() != "ul listed"):
                return None, "unsupported"
        supported = (_clause_supports(required, quote) if credential
                     else _capability_assertion(required, quote, entry.legal_name))
        if _matches(required, claim.value) and supported:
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

    review_owner: ClassVar[str] = "buyer_procurement"

    def review_signals(self):
        out = []
        for name in ("public_award_search", "public_us_award_search"):
            search = getattr(self, name)
            if search is not None and search.source_status == "unavailable":
                out.append(("unavailable", f"{name} source was unavailable."))
        if self.none_found:
            out.append(("abstained", "No registry entry matched with cited evidence."))
        return out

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
        confidence=_capped_confidence(sum(c.confidence for c in candidates) / len(candidates), bool(needs_human)),
        confidence_basis=(
            f"{len(candidates)} of {len(request.registry)} registry entries matched all required criteria with cited claims; "
            "the registry is buyer-supplied and not independently verified. "
            f"Capped at {CONFIDENCE_CAP_PENDING_REVIEW} while needs_human items (availability, capacity, price, lead time "
            "and credential owner confirmation) remain open; confidence measures citation coverage, not supplier suitability."
        ),
        needs_human=needs_human,
        limitations=limitations,
    )


CONFIDENCE_CAP_PENDING_REVIEW = 0.95


def _capped_confidence(value: float, pending_human_review: bool) -> float:
    """Evidence-completeness confidence never reads 1.0 while any item still needs a human or more data."""
    value = round(value, 3)
    return min(value, CONFIDENCE_CAP_PENDING_REVIEW) if pending_human_review else value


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


InsuranceLimitBasis = Literal[
    "per_occurrence", "aggregate", "general_aggregate", "products_completed_operations_aggregate",
    "each_accident", "each_claim", "combined_single_limit", "per_person", "per_employee", "disease_policy_limit",
]


class InsuranceRequirement(BaseModel, extra="forbid"):
    coverage: Annotated[
        Literal["general_liability", "products_liability", "workers_compensation", "auto", "umbrella"],
        BeforeValidator(_normalize_coverage),
    ] = Field(description="Coverage line. Common abbreviations (GL, CGL, WC, Auto, AL, Umbrella) are accepted and normalized.")
    minimum_limit: Annotated[float, Field(ge=0)]
    currency: Currency
    limit_basis: InsuranceLimitBasis | None = Field(
        default=None, description="Required coverage limit basis. Omit for legacy amount-only screening.")


class InsuranceRecord(BaseModel, extra="forbid"):
    coverage: Annotated[
        Literal["general_liability", "products_liability", "workers_compensation", "auto", "umbrella"],
        BeforeValidator(_normalize_coverage),
    ] = Field(description="Coverage line. Common abbreviations (GL, CGL, WC, Auto, AL, Umbrella) are accepted and normalized.")
    carrier: Text
    limit: Annotated[float, Field(ge=0)]
    currency: Currency
    expires_on: date
    holder: Text | None = None
    evidence: PacketEvidence
    limit_basis: InsuranceLimitBasis | None = None
    policy_id: Text | None = None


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
    require_litigation_disclosure: bool | None = Field(
        default=None,
        description=(
            "true: a litigation disclosure is mandatory (missing -> data request or failure per policy). false: not "
            "scored. Omitted: scored only when the packet supplies a litigation record, because a buyer who did not "
            "list the criterion has not required it."
        ),
    )
    missing_mandatory_item_policy: Literal["needs_data", "fail"] = Field(
        default="needs_data",
        description=(
            "How a mandatory item with no supplied record (license, insurance certificate, certification, "
            "capacity, litigation disclosure) is scored. 'needs_data' asks the vendor for it; 'fail' applies a buyer "
            "policy that an omitted mandatory item disqualifies the packet."
        ),
    )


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

    review_owner: ClassVar[str] = "buyer_procurement"

    def review_signals(self):
        out = []
        missing = sum(c.status == "needs_data" for c in self.criteria)
        if missing:
            out.append(("missing_evidence", f"{missing} criterion(s) lack supplied evidence."))
        if self.original_document_checks == "incomplete":
            out.append(("missing_evidence", "Original document checks are incomplete."))
        if self.sanctions_screen is not None and self.sanctions_screen.status == "unavailable":
            out.append(("unavailable", "The sanctions list could not be checked."))
        return out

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
    pattern = (rf"(?:{label})\s*(?:\([^()\n]{{0,30}}\)\s*)?(?:[:=]|\b(?:of|was|is|at)\b)?{unit}\s*"
               rf"([0-9]+(?:,[0-9]{{3}})*(?:\.[0-9]+)?)(?!\d|[.,]\d)")
    values = {Decimal(x.replace(",", "")) for x in re.findall(pattern, quote, re.I)}
    return values == {Decimal(str(number))}


_SCALE = {"k": 1000, "thousand": 1000, "m": 10**6, "mm": 10**6, "mn": 10**6, "million": 10**6,
          "b": 10**9, "bn": 10**9, "billion": 10**9}
_CURRENCY_SYMBOLS = {"USD": r"\$|US\$", "EUR": "€", "GBP": "£", "JPY": "¥", "INR": "₹"}
_AMOUNT_BODY = r"([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)(?:\s?(thousand|million|billion|mm|mn|bn|[kmb])\b)?"
_FY_NOTE = r"(?:(?:\([^()\n]{0,80}\)|(?:FY|fiscal\s+year)\s*'?\d{2,4})\s*)?"
_CURRENCY_MARK = re.compile(r"[$€£¥₹]|\b(?:USD|EUR|GBP|JPY|INR|CAD|AUD|CHF|CNY|RMB|SAR|AED)\b", re.I)
_BARE_BODY = r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)(?:\s?(thousand|million|billion|mm|mn|bn|[kmb])\b)?"


def _scaled(raw: str, scale: str | None) -> Decimal:
    value = Decimal(raw.replace(",", ""))
    return value * _SCALE[scale.casefold()] if scale else value


def _amount_values(quote: str, label: str, currency: str, *, allow_bare: bool = True) -> set[Decimal]:
    """Every amount the quote ties to ``label``, with currency code/symbol and thousand/million/bn scale words.

    The amount may follow the label ("revenue USD 48,000,000", "revenue of $48M") or precede a trailing label
    ("USD 2,000,000 per occurrence"). The currency must be present, so a figure in another currency never matches.
    """
    code = re.escape(currency)
    symbol = _CURRENCY_SYMBOLS.get(currency)
    cur = rf"(?:{code}|{symbol})" if symbol else code
    lead = (rf"(?:{label})\s*{_FY_NOTE}(?:[:=\-–]|\b(?:of|was|were|is|totall?ed|at|approximately|approx\.?|about)\b|\s)*")
    patterns = (
        rf"{lead}{cur}\s?{_AMOUNT_BODY}(?!\d|[.,]\d)",
        rf"{cur}\s?{_AMOUNT_BODY}(?!\d|[.,]\d)\s*(?:{label})",
        rf"{_AMOUNT_BODY}\s+{cur}\s*(?:{label})",
        rf"{lead}{_AMOUNT_BODY}\s+{cur}(?![A-Za-z])",
    )
    values: set[Decimal] = set()
    for pattern in patterns:
        values |= {_scaled(raw, scale or None) for raw, scale in re.findall(pattern, quote, re.I)}
    if allow_bare and not _CURRENCY_MARK.search(quote):
        # A bare figure ("Revenue: 30,000,000") is read in the record's declared currency only when the excerpt
        # names no currency at all, so a figure in another currency can never match.
        bare = (rf"{lead}{_BARE_BODY}(?![\w.,%])", rf"{_BARE_BODY}(?![\w.,%])\s*(?:{label})")
        for pattern in bare:
            values |= {_scaled(raw, scale or None) for raw, scale in re.findall(pattern, quote, re.I)
                       if scale or "," in raw or len(raw.split(".")[0]) >= 5}
    return values


def _has_amount(quote: str, label: str, number: float, currency: str) -> bool:
    """The quote states exactly this amount for the label; any other amount for it is a contradiction."""
    allow_bare = not _CURRENCY_MARK.search(quote)
    values = set().union(*(
        _amount_values(clause, label, currency, allow_bare=allow_bare)
        for clause in re.split(r"[;|·\n]", quote)
    ))
    return values == {Decimal(str(number))}


_NAMED_INSURED = re.compile(r"\bnamed\s+insured\s*[:=]?\s+(.+?)(?:\s+only)?\s*(?:[.;·|\n]|$)", re.I)
_INSURED_LABEL = re.compile(r"(?:^|[;|·\n])\s*(?:named\s+)?insured\s*[:=]\s*([^;|·\n]+)", re.I)
_CERTIFIED_ORGANIZATION = re.compile(
    r"(?:^|[;|·\n])\s*certified\s+(?:organization|organisation|entity)\s*[:=]\s*([^;|·\n]+)", re.I)
_UNLABELLED_HOLDER = re.compile(r"\b(?:issued to|granted to|named insured|licensee|holder)\s*[:=]?\s+([^·;\n,]+)", re.I)


def _own_document_binding(record, entity: str, own_documents) -> bool:
    """The structured holder is the packet vendor and the excerpt is from one of that vendor's listed documents.

    Used only when the excerpt itself names no labelled holder: the buyer-supplied structured holder then carries
    the binding. An excerpt that names a different holder, or a structured holder that differs, never qualifies.
    """
    quote = record.evidence.quote
    if record.holder is None or not _same_entity(record.holder, entity) or _HOLDER.search(quote):
        return False
    if not own_documents or record.evidence.document not in own_documents:
        return False
    return all(_same_entity(named.strip(), entity) for named in _UNLABELLED_HOLDER.findall(quote))


def _entity_leads_excerpt(record, entity: str) -> bool:
    """The excerpt is a record row whose first cell is the vendor itself and which names no other labelled holder."""
    quote = record.evidence.quote
    cells = [cell.strip() for cell in re.split(r"[·;|\n]", quote) if cell.strip()]
    return (bool(cells) and _same_entity(cells[0], entity) and not _HOLDER.search(quote)
            and not _NAMED_INSURED.search(quote)
            and (record.holder is None or _same_entity(record.holder, entity)))


def _bound_credential(record, entity: str, reference: str, own_documents=None, coverage: str | None = None,
                      *, negative_text: str | None = None, expiry_dates: set[date] | None = None) -> bool:
    quote = record.evidence.quote
    holders = _HOLDER.findall(quote)
    if coverage is not None:
        holders.extend(_INSURED_LABEL.findall(quote))
    elif isinstance(record, CertificationRecord):
        holders.extend(_CERTIFIED_ORGANIZATION.findall(quote))
    holder_matches = (all(_same_entity(holder, entity) for holder in holders) if holders else
                      _own_document_binding(record, entity, own_documents) or _entity_leads_excerpt(record, entity))
    expires = _expiry(quote) if expiry_dates is None else expiry_dates
    return (holder_matches
            and (record.holder is None or _same_entity(record.holder, entity))
            and not _NEGATIVE.search(quote if negative_text is None else negative_text)
            and (_clause_supports(reference, quote) or (coverage is not None and _coverage_named(coverage, quote)))
            and record.expires_on is not None and expires == {record.expires_on})


def _expiry_evidenced(record, entity: str, reference: str) -> bool:
    """The record's own excerpt states its number and expiry date. A holder named in the excerpt must match.

    This is enough to disqualify on an expired credential even when the excerpt does not repeat the holder: the
    structured holder field is the buyer-supplied binding, and naming the holder cannot cure an expired credential.
    """
    quote = record.evidence.quote
    holders = _HOLDER.findall(quote)
    return (all(_same_entity(holder, entity) for holder in holders)
            and (record.holder is None or _same_entity(record.holder, entity))
            and not _NEGATIVE.search(quote) and _clause_supports(reference, quote)
            and record.expires_on is not None and _expiry(quote) == {record.expires_on})


def _expired_on_evidence(records, entity: str, as_of: date, reference) -> list:
    """Records that are evidenced expired, when no held record is unexpired or ambiguous; else []."""
    if any(record.expires_on is None or record.expires_on >= as_of for record in records):
        return []
    if _credential_conflict(records, reference):
        return []
    evidenced = [record for record in records if _expiry_evidenced(record, entity, reference(record))]
    return evidenced if len(evidenced) == len(records) else []


_EMR_LABEL = (r"\b(?:EMR|E\.M\.R\.|experience\s+modification\s+(?:rate|factor|rating|ratio)|"
              r"experience\s+modifier|experience\s+mod(?:\s+(?:rate|factor))?)(?:\s*\(\s*EMR\s*\))?")
_TRIR_LABEL = (r"\b(?:TRIR|T\.R\.I\.R\.|TRCR|total\s+recordable\s+(?:incident|injury|case)\s+(?:rate|frequency)|"
               r"recordable\s+(?:incident|injury)\s+rate)(?:\s*\(\s*TRIR\s*\))?")
_UNVERIFIED_FIGURE = re.compile(
    r"\b(?:project(?:ed|ion|ions)|forecast\w*|estimat(?:ed|e|es)|pro[- ]?forma|unaudited|un-audited|budget(?:ed)?|"
    r"anticipated|expected|plan(?:ned)?|target(?:ed)?|guidance|draft|management\s+accounts)\b", re.I)
_POLICY_DEAD = re.compile(
    r"\b(?:cancel+ed|cancel+ation\s+(?:notice\s+)?(?:issued|received|sent|served|effective|in\s+effect)|"
    r"notice\s+of\s+(?:cancel+ation|termination)\s+(?:has\s+been\s+|was\s+)?(?:issued|received|sent|served|given)|"
    r"(?<!no\s)(?<!without\s)laps(?:e[ds]?|ing)|terminated|suspended|rescinded|revoked|void(?:ed)?"
    r"|status\s*[:=]\s*(?:inactive|withdrawn)|(?:policy|coverage)\s+(?:is|was|has\s+been)\s+"
    r"(?:inactive|withdrawn|not\s+in\s+(?:full\s+)?force))\b", re.I)
_POLICY_AT_RISK = re.compile(
    r"\b(?:non[- ]?renew\w*|not\s+(?:be\s+)?renew\w*|pending\s+cancel+ation|cancel+ation\s+pending|"
    r"intent\s+to\s+cancel|notice\s+of\s+non[- ]?renew\w*)\b", re.I)
_POLICY_NEGATED_DEATH = re.compile(
    r"\b(?:(?:not|never)\s+(?:(?:currently|previously|been|yet|ever)\s+)*"
    r"(?:cancel+ed|terminated|suspended|rescinded|revoked|void(?:ed)?|lapsed|withdrawn|inactive)"
    r"|no\s+(?:notice\s+of\s+)?(?:cancel+ation|lapse|termination|suspension|revocation)"
    r"(?:\s+notice)?(?:\s+(?:has\s+been|was|is)\s+(?:issued|received|sent|served|effective))?"
    r"|(?:cancel+ation|termination)\s+(?:notice\s+)?(?:has\s+been\s+|was\s+)?"
    r"(?:withdrawn|rescinded|reversed))\b", re.I)
_RESCINDED_NOTICE = re.compile(
    rf"\bnotice\s+of\s+(?:cancel+ation|termination)\s+dated\s+{_DATE}\s+"
    r"(?:was|has\s+been)\s+(?:withdrawn|rescinded|reversed)\b", re.I)
_POLICY_AFFIRMATIVE = re.compile(
    r"\b(?:in\s+(?:full\s+)?force|remains?\s+active|status\s*[:=]\s*active"
    r"|(?:coverage|policy)\s+(?:is\s+)?(?:active|currently\s+effective))\b", re.I)
_POLICY_EVENT = re.compile(
    rf"\b(?:cancel+ed|cancel+ation|terminat(?:ed|ion)|laps(?:ed|e)|suspend(?:ed|s)|suspension|"
    rf"rescinded|revoked|void(?:ed)?|inactive|withdrawn)\b[^.;|\n]{{0,150}}?\b(?:effective(?:\s+(?:on|as\s+of|date))?"
    rf"|as\s+of|on)\s*[:=]?\s*({_DATE})(?![\w/-])", re.I)
_POLICY_UNCERTAIN = re.compile(
    r"\b(?:if|may|might|could|would|unless|subject to|proposed|pending|intends?|may be)\b", re.I)
_POLICY_STATUS_UNKNOWN = re.compile(
    r"\b(?:status|coverage)\s+(?:(?:is|remains)\s+)?(?:unknown|uncertain|unconfirmed|unverified|not known)\b", re.I)
_POLICY_STATUS_BASIS = {
    "per_occurrence": r"(?:each|per)\s+occurrence|occurrence\s+limit",
    "aggregate": r"(?<!general )(?<!operations )aggregate(?:\s+limit)?",
    "general_aggregate": r"general\s+aggregate(?:\s+limit)?",
    "products_completed_operations_aggregate": r"products?\s*[-–/&]?\s*completed\s+operations\s+aggregate(?:\s+limit)?",
    "each_accident": r"(?:each|per)\s+accident",
    "each_claim": r"(?:each|per)\s+claim",
    "combined_single_limit": r"combined\s+single\s+limit|\bCSL\b",
    "per_person": r"(?:each|per)\s+person",
    "per_employee": r"(?:each|per)\s+employee",
    "disease_policy_limit": r"disease\s*[-–]?\s*policy\s+limit",
}
_POLICY_PERIOD = re.compile(
    rf"\bpolicy\s+period\s*[:=]?\s*(?:from\s+)?({_DATE})\s+(?:to|through)\s+({_DATE})(?![\w/-])", re.I)
_POLICY_FORCE_THROUGH = re.compile(rf"\bin\s+(?:full\s+)?force\s+through\s+({_DATE})(?![\w/-])", re.I)
_ISSUER_LABEL = re.compile(r"(?:^|[;|·\n])\s*(?:insurer|insurance carrier|carrier)\s*[:=]\s*([^;|·\n]+)", re.I)


def _policy_periods(text: str) -> set[tuple[date, date]]:
    try:
        return {(_parse_date(start), _parse_date(end)) for start, end in _POLICY_PERIOD.findall(text)}
    except ValueError:
        return set()


def _policy_expiries(text: str) -> set[date]:
    try:
        return (_expiry(text) | {end for _, end in _policy_periods(text)}
                | {_parse_date(end) for end in _POLICY_FORCE_THROUGH.findall(text)})
    except ValueError:
        return set()

_INSURANCE_LIMIT = (r"each occurrence|per occurrence|occurrence limit|limit of liability|liability limit|"
                    r"combined single limit|limit|liability ·")
_REVENUE_LABEL = r"(?:(?:annual|audited|total|net|gross|group|consolidated|yearly|operating)\s+)*(?:revenues?|turnover|net sales|sales)"
_BONDING_LABEL = (r"(?:(?:single|aggregate|surety)\s+)*(?:bonding|bond|bonded)\s+(?:capacity|limit|program)"
                  r"|surety\s+(?:capacity|limit)")


def _currency_amounts(quote: str, currency: str) -> set[Decimal]:
    """Every amount in the quote written with this currency's code or symbol, label or no label."""
    marks = {mark.casefold() for mark in _CURRENCY_MARK.findall(quote)}
    if len(marks) > 1:
        return set()
    symbol = _CURRENCY_SYMBOLS.get(currency)
    cur = rf"(?:{re.escape(currency)}|{symbol})" if symbol else re.escape(currency)
    values: set[Decimal] = set()
    for pattern in (rf"{cur}\s?{_AMOUNT_BODY}(?!\d|[.,]\d)", rf"{_AMOUNT_BODY}\s+{cur}(?![A-Za-z])"):
        values |= {_scaled(raw, scale or None) for raw, scale in re.findall(pattern, quote, re.I)}
    return values


def _has_insurance_limit(record: InsuranceRecord, required_basis: InsuranceLimitBasis | None = None,
                         *, quote_text: str | None = None) -> bool:
    """The certificate excerpt states exactly the record's limit.

    A certificate row often gives the coverage line and a single currency amount without a limit label
    ("GL USD 2,000,000"); that lone amount is read as the limit. Several different amounts need a label.
    """
    quote = record.evidence.quote if quote_text is None else quote_text
    basis = required_basis or record.limit_basis
    if basis is not None:
        if record.limit_basis not in {None, basis}:
            return False
        # When a basis is specified, never fall back to a free-floating amount. Search only
        # the clause with that limit label; a separate aggregate/deductible is not evidence.
        labeled = r"\b(?:" + _POLICY_STATUS_BASIS[basis] + r")\b"
        values = set().union(*(_amount_values(clause, labeled, record.currency, allow_bare=False)
                               for clause in re.split(r"[;|·\n]", quote)))
        return values == {Decimal(str(record.limit))}
    values = _amount_values(quote, _INSURANCE_LIMIT, record.currency) or _currency_amounts(quote, record.currency)
    return values == {Decimal(str(record.limit))}


def _wrong_insured(record, entity: str) -> str | None:
    """Name of a different insured when the certificate is for someone other than the vendor, else None."""
    quote = record.evidence.quote
    names = [name.strip() for name in (_INSURED_LABEL.findall(quote) or _NAMED_INSURED.findall(quote))]
    if any(_same_entity(name, entity) for name in names):
        return None
    if names:
        return names[0]
    cells = [cell.strip() for cell in re.split(r"[·;|\n]", quote) if cell.strip()]
    if cells and _same_entity(cells[0], entity):
        return None
    if record.holder is not None and not _same_entity(record.holder, entity):
        return record.holder
    return None


def _insurance_disqualified(records, wanted, entity: str, as_of: date):
    """Definitive insurance disqualifier on every record: expired, issued to another insured, or below the limit.

    A disqualifier that the cited evidence states outranks a request for cleaner formatting. It applies only when
    no held record is unexpired, correctly insured and adequate, which the caller has already ruled out.
    """
    findings: list[str] = []
    for record in records:
        quote = record.evidence.quote
        reasons: list[str] = []
        other = _wrong_insured(record, entity)
        if other is not None:
            reasons.append(f"The certificate names {other} as insured, not {entity}.")
        if (record.expires_on is not None and record.expires_on < as_of and _expiry(quote) == {record.expires_on}
                and not re.search(r"\brenew\w*|\breinstat\w*|\bextend\w*", quote, re.I)):
            reasons.append(f"The certificate expired on {record.expires_on.isoformat()}.")
        if (not reasons and record.currency == wanted.currency and record.limit < wanted.minimum_limit
                and _has_insurance_limit(record, wanted.limit_basis) and not _NEGATIVE.search(quote)
                and all(_same_entity(holder, entity) for holder in _HOLDER.findall(quote))
                and (record.holder is None or _same_entity(record.holder, entity))):
            reasons.append(f"The stated limit {record.limit:,.0f} {record.currency} is below the "
                           f"required {wanted.minimum_limit:,.0f} {wanted.currency}.")
        if not reasons:
            return None
        findings.append(" ".join(reasons))
    return (findings[0], [record.evidence for record in records]) if findings else None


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
    r"\b(?:insurance\s+)?policy(?:\s+(?:(number|no\.?|id)\s*[:#]?\s*|(#)\s*)|\s*:\s*|\s+)"
    r"([A-Za-z0-9][A-Za-z0-9_./-]{1,127}?)(?![\w/-]|\.[\w/-])", re.I,
)


def _exact_policy_id(quote: str) -> str | None:
    identifiers = {value for _, value in _policy_anchors(quote)}
    return next(iter(identifiers)) if len(identifiers) == 1 else None


def _policy_anchors(quote: str) -> list[tuple[int, str]]:
    return [(match.start(), match[3].casefold()) for match in _POLICY_ANCHOR.finditer(quote)
            if match[1] or match[2] or re.search(r"\d", match[3])]


def _insurance_policy_scope(record: InsuranceRecord) -> tuple[str | None, str]:
    """Conservatively bind status to a cited policy, not another number in the same excerpt."""
    quote = record.evidence.quote
    anchors = _policy_anchors(quote)
    if not anchors:
        # Older packets commonly have a labeled issuer immediately followed by the policy ID.
        carrier = re.escape(record.carrier)
        anchor = re.search(
            rf"(?<!\w){carrier}\s+([A-Za-z0-9]+(?:[-/][A-Za-z0-9]+)+)(?![\w/-])", quote, re.I)
        if anchor and re.search(r"\d", anchor[1]):
            anchors = [(anchor.start(), anchor[1].casefold())]
    identifiers = {identity for _, identity in anchors}
    wanted = record.policy_id.casefold() if record.policy_id else (next(iter(identifiers)) if len(identifiers) == 1 else None)
    if wanted not in identifiers:
        return None, quote
    # A prefix may identify the issuer and insured, but any status before the ID is ambiguous
    # if several different policies are present.
    if len(identifiers) > 1:
        prefix = quote[:anchors[0][0]]
        if (anchors[0][1] != wanted or _POLICY_DEAD.search(prefix) or _POLICY_EVENT.search(prefix)
                or _POLICY_AFFIRMATIVE.search(prefix)):
            prefix = ""
        return wanted, prefix + " ".join(
            quote[start:(anchors[i + 1][0] if i + 1 < len(anchors) else len(quote))]
            for i, (start, identity) in enumerate(anchors) if identity == wanted)
    return wanted, quote


def _insurance_policy_state(record: InsuranceRecord, as_of: date, *,
                            legacy_bound: bool = False) -> tuple[str | None, str, str]:
    """Read policy state, separating current coverage, ended coverage, and an unresolved notice."""
    key, text = _insurance_policy_scope(record)
    legacy_anonymous = legacy_bound and key is None and not _policy_anchors(text)
    cleaned = _POLICY_NEGATED_DEATH.sub("", _RESCINDED_NOTICE.sub("", text))
    clauses = re.split(r"[;|·\n]|(?<=[.!?])\s+", cleaned)
    active = False
    ended = False
    at_risk = False
    for clause in clauses:
        uncertain = bool(_POLICY_UNCERTAIN.search(clause))
        if (_POLICY_AFFIRMATIVE.search(clause) and not uncertain
                and not re.search(r"\b(?:not|no longer|never|without)\b", clause, re.I)
                and not _POLICY_DEAD.search(clause)):
            active = True
        if (_POLICY_AT_RISK.search(clause) or _POLICY_STATUS_UNKNOWN.search(clause)
                or (uncertain and (_POLICY_AFFIRMATIVE.search(clause) or _POLICY_PERIOD.search(clause)))):
            at_risk = True
        event_dates = _POLICY_EVENT.findall(clause)
        if not event_dates and not _POLICY_DEAD.search(clause):
            continue
        if uncertain or (not key and not legacy_anonymous):
            at_risk = True
            continue
        if event_dates:
            try:
                dates = {_parse_date(value) for value in event_dates}
            except ValueError:
                at_risk = True
                continue
            if len(dates) != 1 or min(dates) > as_of:
                at_risk = True
                continue
        elif (re.search(r"\b(?:will|scheduled|future|effective)\b", clause, re.I)
              or (not legacy_anonymous and re.search(r"\bnotice\b", clause, re.I))):
            # Issuing a notice is not itself an effective termination.
            at_risk = True
            continue
        ended = True
    state = ("conflicting" if ended and (active or at_risk) else
             ("legacy_rejected" if legacy_anonymous else "ended") if ended else
             "review" if at_risk else "active" if key and active else "unconfirmed")
    # Negative language about expressly negated or foreign cancellation does not invalidate
    # the certificate's independent holder, coverage and expiration claims.
    return key, state, cleaned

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


_REGISTRATION_STATUS_PHRASES = {
    "active": ("active", "active and in good standing", "active & in good standing", "active, in good standing",
               "in existence and active"),
    "inactive": ("inactive",),
    "unknown": ("unknown",),
}
_US_INACTIVE_REGISTRATION = ("administratively dissolved", "administratively revoked")
_OTHER_INACTIVE_REGISTRATION = {
    "united kingdom": ("dissolved",),
    "uk": ("dissolved",),
    "india": ("struck off", "strike off"),
}


def _legal_excerpt_binds_record(legal: LegalRecord) -> bool:
    """Screen one concise, self-contained legal record without borrowing fields."""
    parts = [" ".join(part.split()).casefold().rstrip(".") for part in re.split(r"[·;|\n]", legal.evidence.quote)]
    name = " ".join(legal.legal_name.split()).casefold().rstrip(".")
    jurisdiction = "|".join(re.escape(" ".join(alias.split()).casefold())
                            for alias in _jurisdiction_aliases(legal.jurisdiction))
    status_phrases = _REGISTRATION_STATUS_PHRASES[legal.status]
    if legal.status == "inactive":
        status_phrases += (_US_INACTIVE_REGISTRATION if _state_code(legal.jurisdiction)
                           else _OTHER_INACTIVE_REGISTRATION.get(" ".join(legal.jurisdiction.casefold().split()), ()))
    status = "|".join(re.escape(phrase) for phrase in status_phrases)
    identifier = re.escape(" ".join(legal.registration_id.split()).casefold())
    patterns = {
        "jurisdiction": rf"(?:(?:jurisdiction|(?:state|jurisdiction) of formation)\s*[:=]\s*)?(?:{jurisdiction})",
        "identifier": rf"(?:(?:registration|entity|company|corporate|file|filing|reg\.?)(?:\s+(?:number|no\.?|id))?"
                      rf"(?:\s*[:=#]\s*|\s+))?{identifier}",
        "status": rf"(?:status\s*[:=]\s*)?(?:{status})",
    }
    if len(parts) != 4 or parts[0] != name:
        labels = {
            "name": r"(?:entity|legal|registered|company) name",
            "identifier": r"(?:registration|entity|company|corporate|file|filing) (?:number|no\.?|id)",
            "jurisdiction": r"jurisdiction|(?:state|jurisdiction) of formation",
            "status": r"status",
        }
        expected = {"name": re.escape(name), "identifier": identifier, "jurisdiction": jurisdiction, "status": status}
        for role, label in labels.items():
            values = [hit[1] for part in parts if (hit := re.fullmatch(rf"(?:{label})\s*[:=]\s*(.+)", part))]
            if len(values) != 1 or not re.fullmatch(expected[role], values[0]):
                return False
        return True
    covered = set()
    for part in parts[1:]:
        roles = [name for name, pattern in patterns.items() if re.fullmatch(pattern, part)]
        if len(roles) != 1 or roles[0] in covered:
            return False
        covered.add(roles[0])
    return covered == patterns.keys()


def _cites_other_license_jurisdiction(record: LicenseRecord, required: str, entity: str) -> bool:
    quote = record.evidence.quote
    labels = re.findall(r"(?:^|[;|·\n])\s*jurisdiction\s*[:=]\s*([^;|·\n]+)", quote, re.I)
    return (len(labels) == 1 and _jurisdiction_match(record.jurisdiction, labels[0].strip().rstrip("."))
            and not _jurisdiction_in_text(required, quote)
            and _bound_credential(record, entity, record.number))


_CERTIFICATE_TITLE = re.compile(
    r"^\s*(?:ISO(?:/IEC)?\s+)?\d{3,}(?::\d{4})?\s+(?:[\w/-]+\s+){0,8}certificate\s*$", re.I | re.M)


def _certification_assertion(record: CertificationRecord, required: str, entity: str, own_docs: set[str]) -> bool:
    quote = record.evidence.quote
    if _credential_assertion(required, quote, entity,
                             holder_required=not _own_document_binding(record, entity, own_docs)):
        return True
    return (record.certificate_id is not None and bool(_CERTIFIED_ORGANIZATION.search(quote))
            and not _NON_ASSERTION.search(quote) and not _NEGATIVE.search(quote)
            and any(_matches(required, title.group()) for title in _CERTIFICATE_TITLE.finditer(quote)))


# A disqualifier the vendor can cure before award is a hold (needs_data), not a fail. Only these two disqualifiers can
# be cured by the vendor, and only when the cited evidence itself states the cure is under way:
#   - an expired certificate, licence or policy with a renewal, reinstatement or replacement in progress;
#   - a cancelled or lapsed policy with a replacement binder or policy pending.
# No cure path (expired with no renewal stated, wrong insured, below the required limit, revoked licence, inactive
# registration, non-renewal declined) stays a fail.
_CURE_PATH = re.compile(
    r"\b(?:renewal|replacement|reinstatement|successor|new\s+(?:policy|binder|certificate|licen[cs]e|coverage))\b[^.;]{0,50}?"
    r"\b(?:pending|in\s+progress|in\s+process|underway|under\s+way|submitted|applied|filed|to\s+follow|expected|requested|"
    r"being\s+(?:processed|issued|bound|obtained)|will\s+be\s+(?:issued|bound|provided|effective)|binder\s+(?:issued|attached))\b"
    r"|\bbinder\b[^.;]{0,40}\b(?:pending|to\s+follow|expected|requested|issued|attached)\b"
    r"|\b(?:has|have)\s+applied\s+for\s+(?:renewal|reinstatement|a\s+replacement)\b"
    r"|\b(?:renewal|replacement|reinstatement)\s+(?:application|certificate|policy)\s+(?:filed|submitted|requested|pending)\b", re.I)
_NO_CURE = re.compile(
    r"\b(?:no|not|never|without|declined|denied|refused|will\s+not|won'?t)\b[^.;]{0,25}\b(?:renew\w*|replac\w*|reinstat\w*|binder)\b", re.I)
_CURABLE_FINDING = re.compile(r"expired on|not in force", re.I)


def _cure_statement(quotes: list[str]) -> str | None:
    for quote in quotes:
        flat = " ".join(quote.split())
        hit = _CURE_PATH.search(flat)
        if hit and not _NO_CURE.search(flat[max(0, hit.start() - 30):hit.end()]):
            return hit.group(0).strip()
    return None


def _apply_cure_paths(criteria: list["CriterionResult"], packet) -> None:
    """Turn a curable disqualifier into a hold that states the cure; leave incurable ones as fail."""
    for criterion in criteria:
        if criterion.status not in {"fail", "needs_data"} or "Cure path stated" in criterion.finding:
            continue
        kind, _, name = criterion.key.partition(":")
        records = {"insurance": [r for r in packet.insurance if r.coverage == name],
                   "license": [r for r in packet.licenses if _jurisdiction_match(name, r.jurisdiction)],
                   "certification": [r for r in packet.certifications if _matches(name, r.name)]}.get(kind)
        if records is None:
            continue
        if criterion.status == "fail" and not _CURABLE_FINDING.search(criterion.finding):
            continue
        if criterion.status == "needs_data" and not any(r.expires_on is not None and r.expires_on < packet.as_of for r in records):
            continue
        quotes = [e.quote for e in criterion.evidence] + [r.evidence.quote for r in records]
        cure = _cure_statement(quotes)
        if cure is None:
            continue
        criterion.status = "needs_data"
        criterion.confidence = 0.0
        criterion.finding += (f" Cure path stated in the evidence (\u201c{cure}\u201d): hold the award until the replacement or "
                              "renewed document is supplied and checked; this is not a fail while the cure is open.")


@measured
def prequalify_vendor(request: PrequalificationRequest) -> VendorPrequalification:
    """Score a supplied vendor packet against licensing, insurance, safety, financial, legal and capacity criteria.

    Fail versus hold: a disqualifier the vendor can cure before award (policy cancelled but a replacement binder is
    pending, certificate expired with renewal in progress) is needs_data with the cure stated; one with no cure path
    (expired with no renewal, wrong insured, licence revoked, limit below requirement) is fail.
    """
    packet, req = request.packet, request.requirements
    criteria: list[CriterionResult] = []
    credential_refs: dict[str, tuple[str, str, date]] = {}
    absent_status: VendorStatus = "fail" if req.missing_mandatory_item_policy == "fail" else "needs_data"

    def absent(key: str, label: str, finding: str) -> CriterionResult:
        # Buyer policy decides whether an omitted mandatory item fails or is requested from the vendor.
        suffix = " Buyer policy treats an omitted mandatory item as a failure." if absent_status == "fail" else ""
        return _criterion(key, label, absent_status, finding + suffix)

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

    own_docs = set(packet.documents)
    for jurisdiction in req.license_jurisdictions:
        held_records = [license for license in packet.licenses if _jurisdiction_match(jurisdiction, license.jurisdiction)]
        if not held_records:
            if packet.licenses:
                # Keep what was submitted so the buyer sees why it does not satisfy this jurisdiction.
                held_elsewhere = ", ".join(sorted({f"{record.number} ({record.jurisdiction})" for record in packet.licenses}))
                wrong = [record for record in packet.licenses
                         if _cites_other_license_jurisdiction(record, jurisdiction, packet.legal_name)]
                criteria.append(_criterion(
                    f"license:{jurisdiction}", f"License · {jurisdiction}", "fail" if wrong else absent_status,
                    f"No {jurisdiction} license was supplied; the license(s) submitted are for other jurisdictions "
                    f"({held_elsewhere}) and do not establish authority in {jurisdiction}.",
                    [record.evidence for record in packet.licenses]))
                continue
            criteria.append(absent(f"license:{jurisdiction}", f"License · {jurisdiction}",
                                   f"No license record for {jurisdiction} was supplied."))
            continue
        proven = [record for record in held_records if _bound_credential(record, packet.legal_name, record.number, own_docs)
                  and _jurisdiction_in_text(jurisdiction, record.evidence.quote)]
        expired = _expired_on_evidence(held_records, packet.legal_name, packet.as_of, lambda record: record.number)
        if expired and not proven:
            held = max(expired, key=lambda license: license.expires_on)
            criteria.append(_criterion(f"license:{jurisdiction}", f"License · {jurisdiction}", "fail",
                                       f"License {held.number} expired on {held.expires_on.isoformat()}.", [held.evidence]))
            continue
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
        key = f"insurance:{wanted.coverage}"
        if not held_records:
            criteria.append(absent(key, label,
                                   f"No {wanted.coverage.replace('_', ' ')} certificate was supplied."))
            continue
        legacy_bound = (
            len(held_records) == 1 and wanted.limit_basis is None
            and held_records[0].limit_basis is None and held_records[0].policy_id is None
            and _bound_credential(held_records[0], packet.legal_name, wanted.coverage.replace("_", " "),
                                  own_docs, wanted.coverage, negative_text="")
        )
        entries = [(record, *_insurance_policy_state(record, packet.as_of, legacy_bound=legacy_bound))
                   for record in held_records]
        flagged = [(record, policy, state) for record, policy, state, _ in entries
                   if state in {"ended", "legacy_rejected", "review", "conflicting"}]
        flagged_ids = {policy for _, policy, _ in flagged}
        live_entries = [(record, policy, state, cleaned) for record, policy, state, cleaned in entries
                        if state in {"active", "unconfirmed"}
                        and (not flagged_ids or (policy is not None and None not in flagged_ids
                                                 and policy not in flagged_ids))]
        if flagged and not live_entries:
            conflicting = any(state == "active" and policy in flagged_ids for _, policy, state, _ in entries)
            confirmed_ended = (not conflicting and all(policy and state == "ended"
                                                        for _, policy, state in flagged))
            legacy_rejected = len(flagged) == 1 and flagged[0][2] == "legacy_rejected"
            status = "fail" if confirmed_ended or legacy_rejected else "needs_data"
            if confirmed_ended:
                finding = "The cited notice says the matching policy is not in force on the assessment date."
            elif legacy_rejected:
                finding = ("The cancellation or interruption reported by this certificate prevents document clearance; "
                           "the effective policy status has not been verified with the issuer.")
            else:
                finding = ("The cited cancellation, non-renewal or status evidence is future, uncertain, or conflicting; "
                           "confirm the policy identifier and effective status with the issuer.")
            finding += f" Cited text: “{flagged[0][0].evidence.quote}”"
            criteria.append(_criterion(key, label, status, finding,
                                       [record.evidence for record, _, _, _ in entries]))
            continue
        held_records = [record for record, _, _, _ in live_entries]
        proven = []
        for record, policy, state, cleaned in live_entries:
            if (record.policy_id is not None and policy is None
                    or policy is None and len({value for _, value in _policy_anchors(record.evidence.quote)}) > 1):
                continue
            periods = _policy_periods(cleaned)
            expiries = _policy_expiries(cleaned)
            period_current = len(periods) == 1 and any(
                start <= packet.as_of <= end and end == record.expires_on for start, end in periods)
            issuer_labels = _ISSUER_LABEL.findall(cleaned)
            issuer_on_certificate = (len(issuer_labels) == 1
                                     and _same_entity(issuer_labels[0], record.carrier))
            if ((wanted.limit_basis or record.limit_basis) and
                    (not (state == "active" or (policy and issuer_on_certificate and period_current))
                     or (periods and not period_current)
                     or not _clause_supports(record.carrier, cleaned)
                     or expiries != {record.expires_on})):
                continue
            if (_bound_credential(record, packet.legal_name, wanted.coverage.replace("_", " "), own_docs,
                                  wanted.coverage, negative_text=cleaned, expiry_dates=expiries)
                    and _has_insurance_limit(record, wanted.limit_basis, quote_text=cleaned)):
                proven.append(record)
        if not proven:
            disqualified = _insurance_disqualified(held_records, wanted, packet.legal_name, packet.as_of)
            if disqualified:
                criteria.append(_criterion(key, label, "fail", disqualified[0], disqualified[1]))
                continue
            criteria.append(_criterion(key, label, "needs_data",
                                       "Confirm the named insured, coverage, exact limit basis, currency, expiry, and "
                                       "current issuer status on the certificate.",
                                       [record.evidence for record, _, _, _ in entries]))
            continue
        passing = [
            record for record in proven
            if record.expires_on >= packet.as_of
            and record.currency == wanted.currency
            and record.limit >= wanted.minimum_limit
        ]
        if passing:
            held = max(passing, key=lambda record: (record.limit, record.expires_on))
            policy_id, _ = _insurance_policy_scope(held)
            conflicts = [record.evidence for record, policy, _, _ in entries
                         if policy_id and policy == policy_id and record.expires_on != held.expires_on]
            if conflicts:
                criteria.append(_criterion(
                    key, label, "needs_data",
                    "The packet gives an inactive status or different expiry for this exact insurance policy. Resolve with the issuer.",
                    [held.evidence, *conflicts],
                ))
            else:
                if policy_id:
                    credential_refs[key] = ("policy", policy_id, held.expires_on)
                basis = wanted.limit_basis or held.limit_basis
                finding = (f"The cited {held.carrier} excerpt states status and a "
                           f"{held.limit:,.0f} {held.currency} {basis.replace('_', ' ')} limit through "
                           f"{held.expires_on.isoformat()}; issuer authentication is not implied."
                           if basis else f"Limit {held.limit:,.0f} {held.currency} is valid through {held.expires_on.isoformat()}.")
                criteria.append(_criterion(key, label, "pass", finding, [held.evidence]))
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
        if packet.safety is None or packet.safety.emr is None or not _has_number(packet.safety.evidence.quote, _EMR_LABEL, packet.safety.emr):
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
        if packet.safety is None or packet.safety.trir is None or not _has_number(packet.safety.evidence.quote, _TRIR_LABEL, packet.safety.trir):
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
        expression = _REVENUE_LABEL if key == "financial:revenue" else _BONDING_LABEL
        fiscal_text = (financial.evidence.document + " " + financial.evidence.quote) if financial else ""
        if financial is not None and stated is not None and _UNVERIFIED_FIGURE.search(financial.evidence.quote):
            criteria.append(_criterion(key, label, "needs_data",
                                       "The figure is described as projected, estimated, forecast, budgeted or unaudited, "
                                       "so it cannot meet a financial requirement. Supply an audited actual: "
                                       f"\u201c{financial.evidence.quote}\u201d", [financial.evidence]))
        elif (financial is None or stated is None
                or not _has_amount(financial.evidence.quote, expression, stated, financial.currency)
                or not (re.search(rf"(?<!\d){financial.fiscal_year}(?!\d)", fiscal_text)
                        or re.search(rf"\b(?:FY|fiscal\s+year)\s*'?{str(financial.fiscal_year)[-2:]}\b", fiscal_text, re.I))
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

    litigation_required = (req.require_litigation_disclosure if req.require_litigation_disclosure is not None
                           else packet.litigation is not None)
    if litigation_required:
        if packet.litigation is None:
            criteria.append(absent("litigation", "Legal · litigation disclosure",
                                   "No litigation or disclosure record was supplied."))
        elif packet.litigation.disclosures:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "flag",
                                       "The packet discloses matters that need legal review: "
                                       + "; ".join(packet.litigation.disclosures) + ".", [packet.litigation.evidence]))
        elif not re.search(r"\b(?:no|none)\s+(?:pending\s+)?(?:litigation|disclosure matters|legal proceedings)\b"
                           r"|\bno\s+(?:pending\s+(?:or\s+adjudicated\s+)?|adjudicated\s+)claims\b",
                           packet.litigation.evidence.quote, re.I):
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "needs_data",
                                       "Confirm the absence of disclosures in a cited statement.", [packet.litigation.evidence]))
        else:
            criteria.append(_criterion("litigation", "Legal · litigation disclosure", "pass",
                                       "The packet reports no matters within the scope of the cited disclosure.", [packet.litigation.evidence]))

    for required in req.required_certifications:
        held_records = [record for record in packet.certifications if _matches(required, record.name)]
        if not held_records:
            criteria.append(absent(f"certification:{required}", f"Certification · {required}",
                                   f"No {required} certificate was supplied."))
            continue
        proven = [record for record in held_records if _bound_credential(record, packet.legal_name, required, own_docs)
                  and _certification_assertion(record, required, packet.legal_name, own_docs)
                  and (not record.certificate_id or _clause_supports(record.certificate_id, record.evidence.quote))]
        contradicted = any(_NEGATIVE.search(record.evidence.quote) for record in held_records)
        expired = [] if contradicted else _expired_on_evidence(
            held_records, packet.legal_name, packet.as_of, lambda record: record.certificate_id or record.name)
        if expired and not proven:
            held = max(expired, key=lambda record: record.expires_on)
            criteria.append(_criterion(f"certification:{required}", f"Certification · {required}", "fail",
                                       f"The certificate expired on {held.expires_on.isoformat()}.", [held.evidence]))
            continue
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
            criteria.append(absent("capacity", label,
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
    _apply_cure_paths(criteria, packet)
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
        confidence=_capped_confidence(assessed / len(criteria) if criteria else 0.0, True),
        confidence_basis=(
            f"{assessed}/{len(criteria)} criteria have supplied evidence; this is evidence completeness, "
            "not a probability that the vendor performs. "
            + f"Capped at {CONFIDENCE_CAP_PENDING_REVIEW} because needs_human is always set: "
            + (f"{len(human)} criterion(s) are flagged, failed or lack data and need follow-up."
               if human else "a named buyer must still approve the pre-screen.")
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
