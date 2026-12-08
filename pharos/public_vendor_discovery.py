"""Public-source vendor and product discovery.

Widens a buyer's pool beyond a supplied registry using free, key-less public
sources, and ranks only real companies that a resolvable public record names:

* Wikidata SPARQL (``P1056`` product or material produced, ``P856`` official
  website, ``P17`` country) for manufacturers of a product class.
* The manufacturer catalogue lookups already in :mod:`pharos.public_catalog`
  (Schneider Electric US catalogue, Generac) for first-party product listings.

Nothing here invents a company, URL or model: a candidate without a
resolvable source URL and a readable name is dropped and reported. Public
records name what a company makes, never ratings, capacity, certification or
current willingness to quote, so those stay as questions for a person.
Results reuse the suite's ``ReviewedOutput`` handoff block and emit
``VendorRegistryEntry`` records that feed ``discover_vendors`` /
``prequalify_vendor``; the ``bid_vendor_label`` matches the vendor label used by
``level_bids``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from typing import Annotated, Any, Callable, ClassVar, Literal
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from pydantic import BaseModel, Field, model_validator

from .record_linking import normalize_vendor
from .scope import Text
from .telemetry import ReviewedOutput, measured
from .vendor_sources import (
    WIDENED_PRODUCT_CLASSES,
    lookup_gleif_entities,
    lookup_sam_entities,
    query_nominatim_vendors,
    query_osm_vendors,
    sparql_widened_url,
    widened_wikidata_records,
)
from .vendors import MatchedClaim, VendorClaim, VendorRegistryEntry

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
ENTITY_URL = "https://www.wikidata.org/wiki/{qid}"
USER_AGENT = "PharosPublicVendorDiscovery/1.0 (procurement research; non-commercial)"
MAX_RESPONSE_BYTES = 4_000_000
OFFLINE_MESSAGE = "Public lookup unavailable offline: no companies were searched and none are suggested."
SNAPSHOT_MAX_AGE = timedelta(days=30)

# Wikidata product-class items, each confirmed by a Wikidata entity search
# (label and description checked) before inclusion. Unknown categories are
# refused rather than guessed.
PRODUCT_CLASSES: dict[str, dict[str, Any]] = {
    "transformer": {"qids": ["Q11658"], "catalogue": [None]},
    "switchgear": {"qids": ["Q1273786"], "catalogue": []},
    "generator": {"qids": ["Q131502", "Q1753139"], "catalogue": ["generac"]},
    "ups": {"qids": [], "catalogue": []},
    "busway": {"qids": [], "catalogue": []},
    "cable_tray": {"qids": [], "catalogue": []},
    "electrical_subcontractor": {"qids": [], "catalogue": []},
}
CATEGORY_ALIASES = {
    "transformer": "transformer", "transformers": "transformer",
    "liquid filled transformer": "transformer", "oil filled transformer": "transformer",
    "liquid filled distribution transformer": "transformer",
    "power transformer": "transformer", "distribution transformer": "transformer",
    "pad mounted transformer": "transformer", "dry type transformer": "transformer",
    "switchgear": "switchgear", "medium voltage switchgear": "switchgear",
    "low voltage switchgear": "switchgear", "metal clad switchgear": "switchgear",
    "generator": "generator", "generators": "generator", "generator set": "generator",
    "generating set": "generator", "genset": "generator", "diesel generator": "generator",
    "standby generator": "generator", "diesel generator set": "generator",
    "ups": "ups", "uninterruptible power supply": "ups", "uninterruptible power system": "ups",
    "busway": "busway", "busduct": "busway", "bus duct": "busway", "busbar": "busway",
    "cable tray": "cable_tray", "cable trays": "cable_tray", "cable ladder": "cable_tray",
    "electrical subcontractor": "electrical_subcontractor",
    "electrical contractor": "electrical_subcontractor",
    "electrician": "electrical_subcontractor",
}
# Qualifiers that Wikidata's class-level statements cannot confirm.
SUBTYPE_TERMS = ("liquid filled", "oil filled", "dry type", "pad mounted", "medium voltage",
                 "low voltage", "metal clad", "diesel", "standby")
COUNTRY_ALIASES = {"us": "united states", "usa": "united states", "united states of america": "united states",
                   "uk": "united kingdom", "gb": "united kingdom", "great britain": "united kingdom",
                   "prc": "people's republic of china", "china": "people's republic of china",
                   "uae": "united arab emirates"}

Fetch = Callable[[str], "tuple[bytes, str]"]
CatalogueProvider = Callable[[str, "str | None"], dict]
RatingValue = float | int | Text


def _norm(value: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())


def _country(value: str) -> str:
    key = " ".join(value.casefold().replace(".", "").split())
    return COUNTRY_ALIASES.get(key, key)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------- models --
class RecordedVendorResponse(BaseModel, extra="forbid"):
    source_url: str = Field(pattern=r"^https://[^\s]+$", max_length=2000)
    retrieved_at: str
    response: dict[str, Any]
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$",
                               description="SHA-256 of response JSON encoded as UTF-8 with sorted keys and compact separators.")


class PublicVendorRequest(BaseModel, extra="forbid"):
    """A structured need: equipment category, ratings and region."""

    category: Text = Field(description="Equipment category, e.g. 'liquid-filled transformer', 'switchgear', 'generator set'.")
    ratings: dict[Text, RatingValue] = Field(
        default_factory=dict,
        description="Required ratings, e.g. {'rated_kva': 2500, 'primary_voltage_v': 11000, 'cooling': 'liquid-filled'}.",
    )
    region: Text | None = Field(default=None, description="Buyer region/country used to rank and flag, e.g. 'United States'.")
    max_candidates: Annotated[int, Field(ge=1, le=50)] = 10
    specified_manufacturer: Text | None = Field(
        default=None, description="Manufacturer already specified; product alternatives come only from other manufacturers.")
    specified_model: Text | None = None
    include_products: bool = True
    use_manufacturer_catalogue: bool = True
    include_indexed_manufacturers: bool = Field(default=False, description="Also use the bundled transformer datasheet index for sourced manufacturer leads.")
    offline: bool = Field(default=False, description="Refuse network use. PHAROS_OFFLINE=1 has the same effect.")
    snapshot_path: Text | None = Field(default=None, description="Offline recording JSON path relative to PHAROS_MCP_FILE_ROOT (defaults to samples).")
    snapshot: RecordedVendorResponse | None = Field(default=None, description="Offline recording with source URL, retrieval timestamp, response and SHA-256.")

    @model_validator(mode="after")
    def _limits(self):
        if len(self.ratings) > 30:
            raise ValueError("Provide at most 30 rating requirements.")
        if self.snapshot_path and self.snapshot:
            raise ValueError("Supply one of snapshot_path or snapshot.")
        if self.snapshot and not self.snapshot.sha256:
            raise ValueError("An inline snapshot requires sha256.")
        return self


class PublicSource(BaseModel):
    url: str = Field(pattern=r"^https://[^\s]+$", max_length=2000)
    kind: Literal[
        "wikidata_entity",
        "wikidata_sparql_query",
        "wikidata_widened_sparql",
        "manufacturer_catalogue_page",
        "manufacturer_catalogue_index",
        "gleif_lei",
        "osm_overpass",
        "osm_nominatim",
        "sam_gov",
    ]
    retrieved_at: str = Field(description="UTC retrieval timestamp of the response this URL names.")
    sha256: str | None = Field(default=None, description="Hash of the retrieved bytes where the lookup recorded one.")


class ScoringFactor(BaseModel):
    factor: str
    delta: float
    source_url: str = Field(pattern=r"^https://[^\s]+$", max_length=2000)
    retrieved_at: str


class PublicVendorCandidate(BaseModel):
    rank: int = Field(ge=1)
    legal_name: str
    website: str | None = None
    wikidata_id: str | None = None
    lei: str | None = None
    entity_status: str | None = None
    region: list[str] = Field(default_factory=list)
    region_match: bool | None = Field(default=None, description="None when the request named no region or the source gave none.")
    sources: list[PublicSource] = Field(min_length=1)
    matched_capabilities: list[MatchedClaim] = Field(default_factory=list)
    scoring_factors: list[ScoringFactor] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    confidence_basis: str
    needs_human: list[str] = Field(default_factory=list)
    registry_entry: VendorRegistryEntry = Field(
        description="Feed to VendorDiscoveryRequest.registry; then prequalify_vendor with a buyer-supplied packet.")
    bid_vendor_label: str = Field(description="Vendor label to use for this company in level_bids.")
    current_availability: Literal["unknown"] = "unknown"
    supplier_risk: Literal["not_assessed"] = "not_assessed"


class ProductCheck(BaseModel):
    requirement: str
    required: str
    offered: str | None = None
    status: Literal["matches", "falls_short", "needs_confirmation"]
    quote: str | None = Field(default=None, description="Exact text of the public listing the status rests on.")
    source_url: str
    note: str


class ProductAlternative(BaseModel):
    rank: int = Field(ge=1)
    manufacturer: str
    model: str
    title: str
    verdict: Literal["matches", "falls_short", "needs_confirmation"]
    source_url: str
    retrieved_at: str
    source_sha256: str | None = None
    checks: list[ProductCheck]
    confidence: float = Field(ge=0, le=1)
    confidence_basis: str
    needs_human: list[str] = Field(default_factory=list)
    explanation: str
    availability: Literal["unknown"] = "unknown"


class DroppedRecord(BaseModel):
    name: str | None = None
    source_url: str | None = None
    reason: str


class SourceStatus(BaseModel):
    source: str
    status: Literal["ok", "unavailable", "skipped"]
    detail: str
    url: str | None = None
    retrieved_at: str | None = None


class PublicVendorDiscoveryResult(ReviewedOutput):
    review_owner: ClassVar[str] = "buyer_procurement"

    status: Literal["candidates_found", "none_found", "unavailable_offline", "source_unavailable",
                    "unsupported_category", "invalid_snapshot"]
    message: str
    category: str
    resolved_category: str | None = None
    region: str | None = None
    candidates: list[PublicVendorCandidate] = Field(default_factory=list)
    product_alternatives: list[ProductAlternative] = Field(default_factory=list)
    excluded_same_manufacturer: list[str] = Field(default_factory=list)
    dropped: list[DroppedRecord] = Field(default_factory=list)
    sources: list[SourceStatus] = Field(default_factory=list)
    registry_entries: list[VendorRegistryEntry] = Field(default_factory=list)
    snapshot_retrieved_at: str | None = None
    snapshot_expires_at: str | None = None
    snapshot_expired: bool | None = None
    snapshot_sha256: str | None = None
    notice: str = ("Public records name real companies and listed products to contact and verify. They are not an "
                   "approval, an offer, stock, a rating or a certification, and not an engineering equivalence decision.")


# ------------------------------------------------------------------ fetch --
def _load_snapshot(request: PublicVendorRequest) -> tuple[RecordedVendorResponse, bytes, dict]:
    snapshot = request.snapshot
    file_hash = None
    if request.snapshot_path:
        relative = PureWindowsPath(request.snapshot_path)
        if (relative.anchor or any(part.endswith((".", " ")) for part in relative.parts) or ":" in request.snapshot_path
                or relative.suffix.lower() != ".json"):
            raise ValueError("Snapshot path must name a relative JSON file within the MCP file root.")
        root = Path(os.environ.get("PHAROS_MCP_FILE_ROOT") or Path(__file__).resolve().parent.parent / "samples").resolve()
        path = root.joinpath(*relative.parts).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Snapshot file must exist within the MCP file root.")
        with path.open("rb") as recording:
            raw = recording.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Snapshot exceeds the response size limit.")
        file_hash = hashlib.sha256(raw).hexdigest()
        snapshot = RecordedVendorResponse.model_validate_json(raw)
    assert snapshot is not None
    body = json.dumps(snapshot.response, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("Snapshot exceeds the response size limit.")
    response_hash = hashlib.sha256(body).hexdigest()
    if snapshot.sha256 and snapshot.sha256.lower() != response_hash:
        raise ValueError("Snapshot SHA-256 does not match the recorded response.")
    try:
        retrieved = datetime.fromisoformat(snapshot.retrieved_at)
        if retrieved.utcoffset() is None:
            raise ValueError
        expiry = retrieved + SNAPSHOT_MAX_AGE
    except (ValueError, OverflowError):
        raise ValueError("Snapshot retrieved_at must be a timezone-aware ISO timestamp.") from None
    now = datetime.now(timezone.utc)
    if retrieved > now:
        raise ValueError("Snapshot retrieved_at is in the future.")
    return snapshot, body, {
        "snapshot_retrieved_at": snapshot.retrieved_at, "snapshot_expires_at": expiry.isoformat(),
        "snapshot_expired": now >= expiry, "snapshot_sha256": response_hash if snapshot.sha256 else file_hash,
    }


def _matches_catalogue_snapshot(snapshot: RecordedVendorResponse, category: str) -> bool:
    publisher, host = {
        "transformer": ("Schneider Electric", "productinfo.se.com"),
        "generator": ("Generac", "www.generac.com"),
    }.get(category, (None, None))
    report = snapshot.response
    products = report.get("products")
    if (host is None or urlsplit(snapshot.source_url).netloc != host
            or report.get("category") != category or report.get("publisher") != publisher
            or not isinstance(products, list)):
        return False
    return all(
        isinstance(product, dict)
        and all(isinstance(product.get(key), str) and product[key].strip()
                for key in ("model", "title", "source_url", "retrieved_at"))
        and re.fullmatch(r"https://[^\s]{1,1992}", product["source_url"])
        and urlsplit(product["source_url"]).netloc in {host, "www.se.com"}  # Schneider's product pages
        for product in products
    )


def _http_get(url: str) -> tuple[bytes, str]:
    """Bounded GET with a short Retry-After-aware retry for public rate limits."""
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json, application/json"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise ValueError("Public response exceeds the size limit.")
            return data, _now()
        except HTTPError as exc:
            if exc.code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(min(float(exc.headers.get("Retry-After", 5) or 5), 20))
                continue
            raise
    raise OSError("unreachable")


def sparql_url(qids: list[str]) -> str:
    values = " ".join(f"wd:{q}" for q in qids)
    query = (
        "SELECT ?item ?itemLabel ?website ?countryLabel ?prod ?prodLabel WHERE {\n"
        f"  VALUES ?prod {{ {values} }}\n"
        "  ?item wdt:P1056 ?prod .\n"
        "  ?item wdt:P856 ?website .\n"
        "  OPTIONAL { ?item wdt:P17 ?country . }\n"
        '  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }\n'
        "} LIMIT 200"
    )
    return SPARQL_ENDPOINT + "?" + urlencode({"query": query, "format": "json"})


def _default_catalogue(category: str, publisher: str | None) -> dict:
    from . import public_catalog

    return public_catalog.discover(category, publisher=publisher, max_pages=3)


# ---------------------------------------------------------------- parsing --
def _resolve_category(text: str) -> tuple[str | None, list[str]]:
    key = _norm(text)
    subtypes = [t for t in SUBTYPE_TERMS if t in key]
    resolved = CATEGORY_ALIASES.get(key)
    if resolved is None:
        for alias in sorted(CATEGORY_ALIASES, key=len, reverse=True):
            if alias in key:
                resolved = CATEGORY_ALIASES[alias]
                break
    return resolved, subtypes


def _wikidata_records(body: bytes, query_url: str, retrieved_at: str, dropped: list[DroppedRecord]) -> dict[str, dict]:
    try:
        rows = json.loads(body)["results"]["bindings"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("Unexpected Wikidata response.") from exc
    companies: dict[str, dict] = {}
    for row in rows:
        try:
            qid = row["item"]["value"].rsplit("/", 1)[-1]
            label = row["itemLabel"]["value"].strip()
            product = row["prodLabel"]["value"].strip()
            product_qid = row["prod"]["value"].rsplit("/", 1)[-1]
            website = row["website"]["value"].strip()
        except (KeyError, AttributeError, TypeError):
            continue
        if not re.fullmatch(r"Q\d+", qid):
            continue
        if not label or re.fullmatch(r"Q\d+", label):
            dropped.append(DroppedRecord(name=qid, source_url=ENTITY_URL.format(qid=qid),
                                         reason="Wikidata item has no English label, so no company name can be stated."))
            continue
        entry = companies.setdefault(qid, {"qid": qid, "name": label, "websites": [], "countries": [],
                                           "claims": {}, "query_url": query_url, "retrieved_at": retrieved_at})
        if website.startswith(("http://", "https://")) and website not in entry["websites"]:
            entry["websites"].append(website)
        country = row.get("countryLabel", {}).get("value", "").strip()
        if country and not re.fullmatch(r"Q\d+", country) and country not in entry["countries"]:
            entry["countries"].append(country)
        entry["claims"].setdefault(product_qid, product)
    return companies


def _region_match(requested: str | None, countries: list[str]) -> bool | None:
    if not requested or not countries:
        return None
    want = _country(requested)
    subregion_country = {
        "texas": "united states",
        "phoenix, arizona": "united states",
        "phoenix arizona": "united states",
        "phoenix": "united states",
        "us midwest": "united states",
    }
    want_country = subregion_country.get(want, want)
    return any(_country(c) in {want, want_country} for c in countries)


def _domain(website: str | None) -> str | None:
    if not website:
        return None
    host = urlsplit(website).netloc.casefold()
    if host.startswith("www."):
        host = host[4:]
    return host or None


def _company_key(name: str, website: str | None = None, existing_domains: dict[str, str] | None = None) -> str:
    dom = _domain(website)
    if dom and existing_domains and dom in existing_domains:
        return existing_domains[dom]
    return normalize_vendor(name) or _norm(name)


def _score_candidate(
    *,
    wikidata_src: PublicSource | None,
    catalogue_src: PublicSource | None,
    gleif_src: PublicSource | None,
    gleif_active: bool,
    sam_src: PublicSource | None,
    website_src: PublicSource | None,
    region: bool | None,
    region_src: PublicSource | None,
    independent_sources: int,
) -> tuple[float, str, list[ScoringFactor]]:
    score, parts, factors = 0.0, [], []
    has_product_evidence = bool(catalogue_src or wikidata_src)
    if catalogue_src:
        score += 0.45
        parts.append("+0.45 manufacturer's own catalogue lists a product in the category")
        factors.append(ScoringFactor(factor="catalogue_product", delta=0.45,
                                     source_url=catalogue_src.url, retrieved_at=catalogue_src.retrieved_at))
    if wikidata_src:
        score += 0.30
        parts.append("+0.30 Wikidata states the company produces the product class or industry")
        factors.append(ScoringFactor(factor="wikidata_product_or_industry", delta=0.30,
                                     source_url=wikidata_src.url, retrieved_at=wikidata_src.retrieved_at))
    if gleif_src and gleif_active:
        score += 0.15
        parts.append("+0.15 GLEIF confirms active legal entity")
        factors.append(ScoringFactor(factor="gleif_active_entity", delta=0.15,
                                     source_url=gleif_src.url, retrieved_at=gleif_src.retrieved_at))
    if sam_src:
        score += 0.10
        parts.append("+0.10 SAM.gov active US federal registration")
        factors.append(ScoringFactor(factor="sam_active_entity", delta=0.10,
                                     source_url=sam_src.url, retrieved_at=sam_src.retrieved_at))
    if website_src:
        score += 0.10
        parts.append("+0.10 official website recorded")
        factors.append(ScoringFactor(factor="official_website", delta=0.10,
                                     source_url=website_src.url, retrieved_at=website_src.retrieved_at))
    if independent_sources >= 2 and (catalogue_src or wikidata_src or gleif_src):
        ref = catalogue_src or wikidata_src or gleif_src
        assert ref is not None
        score += 0.10
        parts.append("+0.10 two or more independent public records agree")
        factors.append(ScoringFactor(factor="multi_source_agreement", delta=0.10,
                                     source_url=ref.url, retrieved_at=ref.retrieved_at))
    if region and region_src:
        score += 0.10
        parts.append("+0.10 structured country matches the requested region")
        factors.append(ScoringFactor(factor="region_match", delta=0.10,
                                     source_url=region_src.url, retrieved_at=region_src.retrieved_at))
    if not has_product_evidence:
        score = min(score, 0.45)
        cap_note = "Capped below 0.50: no product-class evidence; verify product scope before relying on this company."
    else:
        score = min(score, 0.65)
        cap_note = "Capped at 0.65: public records do not evidence ratings, capacity, certification or availability."
    return round(score, 2), ("; ".join(parts) + ". " if parts else "") + cap_note, factors


def _claim(value: str, quote: str, url: str, retrieved_at: str) -> MatchedClaim:
    return MatchedClaim(value=value, quote=quote, source_url=url, retrieved_at=retrieved_at[:10],
                        citation_basis="claim_source_and_date")


# --------------------------------------------------------------- products --
_NUM = r"(\d+(?:\.\d+)?)"


def _unit_number(text: str, pattern: str, scale: dict[str, float] | None = None) -> tuple[float, str] | None:
    match = re.search(pattern, text, re.I)
    if not match:
        return None
    value = float(match.group(1))
    if scale and match.lastindex and match.lastindex >= 2 and match.group(2):
        value *= scale.get(match.group(2).casefold(), 1.0)
    return value, match.group(0)


_RATING_ALIASES = {
    "rated_kva": "kva", "kva": "kva", "capacity_kva": "kva",
    "rated_kw": "kw", "kw": "kw", "power_kw": "kw",
    "primary_voltage_v": "primary_v", "primary_voltage": "primary_v",
    "secondary_voltage_v": "secondary_v", "secondary_voltage": "secondary_v",
    "phases": "phases", "phase": "phases",
    "cooling": "type", "type": "type", "insulation": "type", "fuel": "fuel",
}


def _kv(value: str) -> float:
    match = re.search(r"([\d.]+)\s*(k?)v", value, re.I)
    if match:
        return float(match.group(1)) * (1000 if match.group(2).casefold() == "k" else 1)
    return float(value)


def _check(key: str, wanted: RatingValue, title: str, url: str) -> ProductCheck:
    canonical = _RATING_ALIASES.get(_norm(key).replace(" ", "_"))
    required = str(wanted)

    def unconfirmed(note: str) -> ProductCheck:
        return ProductCheck(requirement=key, required=required, status="needs_confirmation", source_url=url, note=note)

    if canonical is None:
        return unconfirmed("No automated reading of this requirement from listing text; confirm on the datasheet.")
    try:
        if canonical in {"kva", "kw"}:
            need = float(wanted)
            found = _unit_number(title, _NUM + r"\s*(k?)" + canonical + r"\b", {"k": 1.0})
            if not found:
                return unconfirmed(f"The listing title does not state {canonical.upper()}.")
            have, quote = found
            if have == need:
                return ProductCheck(requirement=key, required=required, offered=f"{have:g} {canonical}", status="matches",
                                    quote=quote, source_url=url, note="Listed rating equals the requirement.")
            if have < need:
                return ProductCheck(requirement=key, required=required, offered=f"{have:g} {canonical}", status="falls_short",
                                    quote=quote, source_url=url, note=f"Listed {have:g} {canonical} is below the required {need:g}.")
            return ProductCheck(requirement=key, required=required, offered=f"{have:g} {canonical}", status="needs_confirmation",
                                quote=quote, source_url=url,
                                note=f"Listed {have:g} {canonical} exceeds the required {need:g}; a person must accept the oversize.")
        if canonical in {"primary_v", "secondary_v"}:
            need = _kv(str(wanted))
            side = "primary" if canonical == "primary_v" else "secondary"
            match = re.search(_NUM + r"\s*(?:Y|Δ)?(?:/[\d.]+)?\s*(k?)V?\s*(?:delta|wye|Y|Δ)?\s*" + side, title, re.I)
            if not match:
                return unconfirmed(f"The listing title does not state a {side} voltage.")
            have = float(match.group(1)) * (1000 if match.group(2).casefold() == "k" else 1)
            status = "matches" if have == need else "falls_short"
            return ProductCheck(requirement=key, required=required, offered=f"{have:g} V", status=status, quote=match.group(0).strip(),
                                source_url=url, note=("Listed voltage equals the requirement." if status == "matches"
                                                      else f"Listed {side} {have:g} V differs from the required {need:g} V."))
        if canonical == "phases":
            match = re.search(r"(\d)\s*[- ]?phase", title, re.I)
            if not match:
                return unconfirmed("The listing title does not state the number of phases.")
            status = "matches" if int(match.group(1)) == int(float(wanted)) else "falls_short"
            return ProductCheck(requirement=key, required=required, offered=match.group(1), status=status, quote=match.group(0),
                                source_url=url, note="Phase count read from the listing title.")
    except ValueError:
        return unconfirmed("The requirement value could not be read as a number; confirm on the datasheet.")
    # Text attributes: cooling/insulation type or fuel.
    want = _norm(str(wanted))
    vocab = ("dry type", "liquid filled", "oil filled", "diesel", "natural gas", "propane") if canonical in {"type", "fuel"} else ()
    present = [term for term in vocab if term.replace(" ", "") in _norm(title).replace(" ", "")]
    wanted_terms = [t for t in vocab if t in want] or [want]
    if not present:
        return unconfirmed(f"The listing title does not state the {key}.")
    liquid = {"liquid filled", "oil filled"}
    same = any(w in present or (w in liquid and set(present) & liquid) for w in wanted_terms)
    return ProductCheck(requirement=key, required=required, offered=", ".join(present),
                        status="matches" if same else "falls_short", quote=title, source_url=url,
                        note="Read from the listing title; the datasheet governs.")


def _alternatives(request: PublicVendorRequest, report: dict, other_than: str | None,
                  excluded: list[str]) -> list[ProductAlternative]:
    out: list[ProductAlternative] = []
    for product in report.get("products", []):
        brand = report.get("publisher") or product.get("brand")  # the company publishing the catalogue
        model, title, url = product.get("model"), product.get("title"), product.get("source_url")
        if not (brand and model and title and isinstance(url, str) and url.startswith("https://")):
            continue
        if other_than and _norm(other_than) in {_norm(brand), _norm(product.get("brand") or "")}:
            excluded.append(f"{brand} {model}")
            continue
        if request.specified_model and _norm(model) == _norm(request.specified_model):
            excluded.append(f"{brand} {model}")
            continue
        checks = [_check(k, v, title, url) for k, v in request.ratings.items()]
        statuses = {c.status for c in checks}
        verdict = ("falls_short" if "falls_short" in statuses
                   else "needs_confirmation" if not checks or "needs_confirmation" in statuses else "matches")
        open_points = [f"{c.requirement}: {c.note}" for c in checks if c.status == "needs_confirmation"]
        if not checks:
            open_points.append("No ratings were supplied, so no requirement could be compared.")
        shortfalls = [f"{c.requirement}: {c.note}" for c in checks if c.status == "falls_short"]
        confidence = round(0.30 + 0.25 * (sum(c.status == "matches" for c in checks) / len(checks) if checks else 0), 2)
        if verdict == "falls_short":
            confidence = max(confidence, 0.5)  # a quoted contradiction is itself well-evidenced
        explanation = {
            "matches": "Every supplied requirement is stated in the listing and matches; the exact configuration still needs the datasheet.",
            "falls_short": "Falls short: " + "; ".join(shortfalls),
            "needs_confirmation": "Not confirmed: " + ("; ".join(open_points) if open_points else "nothing was compared."),
        }[verdict]
        out.append(ProductAlternative(
            rank=1, manufacturer=brand, model=model, title=title, verdict=verdict, source_url=url,
            retrieved_at=product.get("retrieved_at") or "", source_sha256=product.get("source_sha256"), checks=checks,
            confidence=confidence,
            confidence_basis="Catalogue listing title only (manufacturer's own page); datasheet not read.",
            needs_human=open_points, explanation=explanation))
    order = {"matches": 0, "needs_confirmation": 1, "falls_short": 2}
    out.sort(key=lambda a: (order[a.verdict], -sum(c.status == "matches" for c in a.checks), a.model))
    for i, alt in enumerate(out, 1):
        alt.rank = i
    return out


# ------------------------------------------------------------------- main --
@measured
def discover_public_vendors(request: PublicVendorRequest, *, fetch: Fetch | None = None,
                            catalogue: CatalogueProvider | None = None) -> PublicVendorDiscoveryResult:
    """Rank real companies for a structured need from free public sources, each with sources and a confidence.

    ``fetch`` and ``catalogue`` exist so tests and offline replays can supply recorded responses.
    """
    base = dict(category=request.category, region=request.region)
    offline = request.offline or os.environ.get("PHAROS_OFFLINE", "").strip().lower() in {"1", "true", "yes", "on"}
    resolved, subtypes = _resolve_category(request.category)
    snapshot_info = {}
    has_snapshot = bool(request.snapshot or request.snapshot_path)
    offline = offline or has_snapshot
    indexed_reports = []
    if request.include_indexed_manufacturers and resolved == "transformer":
        from .public_equivalents import indexed_manufacturer_reports

        indexed_reports = indexed_manufacturer_reports()
    if has_snapshot and resolved:
        try:
            snapshot, body, snapshot_info = _load_snapshot(request)
            if snapshot.source_url == sparql_url(PRODUCT_CLASSES[resolved]["qids"]):
                if not isinstance(snapshot.response.get("results"), dict) or not isinstance(
                        snapshot.response["results"].get("bindings"), list):
                    raise ValueError("Snapshot lacks Wikidata result bindings.")
                fetch = lambda url: (body, snapshot.retrieved_at)
                catalogue = None
            elif request.use_manufacturer_catalogue and _matches_catalogue_snapshot(snapshot, resolved):
                fetch = None
                catalogue = lambda category, publisher: {
                    **snapshot.response,
                    "manufacturer_index": {"source_url": snapshot.source_url, "retrieved_at": snapshot.retrieved_at},
                }
            else:
                raise ValueError("Snapshot source does not match a reviewed source for this category.")
        except (OSError, ValueError, RuntimeError) as exc:
            detail = str(exc) if type(exc) is ValueError else "Snapshot could not be read as a recorded response."
            return PublicVendorDiscoveryResult(
                status="invalid_snapshot", message=detail, resolved_category=resolved,
                confidence_basis="Snapshot validation failed.", needs_human=["Check the supplied recording."],
                **snapshot_info, **base)
    if offline and not has_snapshot and fetch is None and catalogue is None and not indexed_reports:
        return PublicVendorDiscoveryResult(
            status="unavailable_offline", message=OFFLINE_MESSAGE, resolved_category=resolved,
            confidence_basis="No public source was queried.", needs_human=["Run the public lookup while online, or supply a buyer registry."],
            limitations=["Offline: nothing is guessed or recalled from memory."], **base)
    if resolved is None:
        return PublicVendorDiscoveryResult(
            status="unsupported_category",
            message=f"No reviewed public product class for {request.category!r}; supported: {', '.join(sorted(PRODUCT_CLASSES))}.",
            confidence_basis="No source was queried.", needs_human=["Supply a registry or choose a supported category."], **base)

    spec = PRODUCT_CLASSES[resolved]
    dropped: list[DroppedRecord] = []
    statuses: list[SourceStatus] = []
    companies: dict[str, dict] = {}
    getter = fetch if offline else fetch or _http_get
    if spec["qids"]:
        url = sparql_url(spec["qids"])
        try:
            if getter is None:
                raise OSError("No offline Wikidata recording supplied.")
            body, got_at = getter(url)
            companies = _wikidata_records(body, url, got_at, dropped)
            statuses.append(SourceStatus(source="Wikidata SPARQL", status="ok", url=url, retrieved_at=got_at,
                                         detail=f"{len(companies)} labelled companies with an official website or product statement."))
        except (OSError, ValueError, URLError) as exc:
            statuses.append(SourceStatus(source="Wikidata SPARQL", status="unavailable", url=url, detail=f"Lookup failed: {type(exc).__name__}."))

    widened_spec = WIDENED_PRODUCT_CLASSES.get(resolved)
    widened_companies: dict[str, dict] = {}
    if widened_spec and getter is not None and not has_snapshot:
        w_url = sparql_widened_url(widened_spec["qids"], widened_spec["industry_qids"])
        try:
            w_body, w_at = getter(w_url)
            raw_dropped: list[dict[str, Any]] = []
            widened_companies = widened_wikidata_records(w_body, w_url, w_at, raw_dropped)
            for dr in raw_dropped:
                dropped.append(DroppedRecord(**dr))
            statuses.append(SourceStatus(source="Wikidata Widened SPARQL", status="ok", url=w_url, retrieved_at=w_at,
                                         detail=f"{len(widened_companies)} labelled companies across subclasses/industry."))
        except (OSError, ValueError, URLError) as exc:
            if not (offline and fetch is not None):
                statuses.append(SourceStatus(source="Wikidata Widened SPARQL", status="unavailable", url=w_url,
                                             detail=f"Lookup failed: {type(exc).__name__}."))

    osm_records: list[dict[str, Any]] = []
    if request.region and getter is not None and not has_snapshot:
        try:
            osm_records, osm_url, osm_at = query_nominatim_vendors(resolved, request.region, getter)
            if osm_url:
                statuses.append(SourceStatus(source="OSM Nominatim", status="ok", url=osm_url, retrieved_at=osm_at,
                                             detail=f"{len(osm_records)} regional records."))
        except (OSError, ValueError, URLError) as exc:
            if not (offline and fetch is not None):
                statuses.append(SourceStatus(source="OSM Nominatim", status="unavailable", detail=f"Lookup failed: {type(exc).__name__}."))
        if not osm_records:
            try:
                ov_records, ov_url, ov_at = query_osm_vendors(resolved, request.region, getter)
                if ov_url:
                    osm_records.extend(ov_records)
                    statuses.append(SourceStatus(source="OSM Overpass", status="ok", url=ov_url, retrieved_at=ov_at,
                                                 detail=f"{len(ov_records)} regional industrial records."))
            except (OSError, ValueError, URLError) as exc:
                if not (offline and fetch is not None):
                    statuses.append(SourceStatus(source="OSM Overpass", status="unavailable", detail=f"Lookup failed: {type(exc).__name__}."))

    reports: list[dict] = []
    if request.use_manufacturer_catalogue and spec["catalogue"]:
        provider = catalogue if offline else catalogue or _default_catalogue
        for publisher in spec["catalogue"]:
            label = f"Manufacturer catalogue ({publisher or 'default publisher'})"
            try:
                if provider is None:
                    raise OSError("No offline catalogue recording supplied.")
                report = provider(resolved, publisher)
                reports.append(report)
                statuses.append(SourceStatus(source=label, status="ok", detail=f"{len(report.get('products', []))} product listings read.",
                                             url=(report.get("manufacturer_index") or {}).get("source_url"),
                                             retrieved_at=(report.get("manufacturer_index") or {}).get("retrieved_at")))
            except (OSError, ValueError, URLError) as exc:
                statuses.append(SourceStatus(source=label, status="unavailable", detail=f"Lookup failed: {type(exc).__name__}."))
    else:
        statuses.append(SourceStatus(source="Manufacturer catalogue", status="skipped",
                                     detail="Disabled or no reviewed catalogue adapter for this category."))

    for report in indexed_reports:
        source = report["products"][0]
        statuses.append(SourceStatus(source=f"Indexed datasheet ({report['publisher']})", status="ok",
                                     url=source["source_url"], retrieved_at=source["retrieved_at"],
                                     detail="Bounded manufacturer lead; current availability unverified."))
    if all(s.status != "ok" for s in statuses):
        return PublicVendorDiscoveryResult(
            status="source_unavailable", resolved_category=resolved, sources=statuses, dropped=dropped,
            message="Every public source was unreachable; no companies are suggested.",
            confidence_basis="No source responded.", needs_human=["Retry later or supply a buyer registry."],
            **snapshot_info, **base)

    built: dict[str, dict] = {}
    domain_index: dict[str, str] = {}

    def _register_domain(key: str, website: str | None) -> None:
        dom = _domain(website)
        if dom and dom not in domain_index:
            domain_index[dom] = key

    def _add_wikidata_batch(batch: dict[str, dict], query_kind: Literal["wikidata_sparql_query", "wikidata_widened_sparql"]) -> None:
        for qid, c in batch.items():
            url_e = ENTITY_URL.format(qid=qid)
            website = c["websites"][0] if c["websites"] else None
            key = _company_key(c["name"], website, domain_index)
            claims = [_claim(f"Produces {product}",
                             f'Wikidata {qid} "{c["name"]}": product or industry = {product} ({pq})',
                             url_e, c["retrieved_at"]) for pq, product in c["claims"].items()]
            entry = built.setdefault(key, {
                "name": c["name"], "website": website, "qid": qid, "lei": None, "entity_status": None,
                "countries": [], "sources": [], "claims": [], "source_kinds": set(),
                "wikidata_src": None, "catalogue_src": None, "gleif_src": None, "sam_src": None,
            })
            if not entry["website"] and website:
                entry["website"] = website
            if not entry["qid"]:
                entry["qid"] = qid
            _register_domain(key, entry["website"])
            for country in c["countries"]:
                if country not in entry["countries"]:
                    entry["countries"].append(country)
            e_src = PublicSource(url=url_e, kind="wikidata_entity", retrieved_at=c["retrieved_at"])
            q_src = PublicSource(url=c["query_url"], kind=query_kind, retrieved_at=c["retrieved_at"])
            for s in (e_src, q_src):
                if not any(existing.url == s.url for existing in entry["sources"]):
                    entry["sources"].append(s)
            if entry["wikidata_src"] is None:
                entry["wikidata_src"] = e_src
            entry["source_kinds"].add("wikidata")
            existing_quotes = {cl.quote for cl in entry["claims"]}
            for cl in claims:
                if cl.quote not in existing_quotes:
                    entry["claims"].append(cl)
                    existing_quotes.add(cl.quote)

    _add_wikidata_batch(companies, "wikidata_sparql_query")
    _add_wikidata_batch(widened_companies, "wikidata_widened_sparql")

    for report in [*reports, *indexed_reports]:
        for product in report.get("products", []):
            brand = report.get("publisher") or product.get("brand")
            purl, title = product.get("source_url"), product.get("title")
            if not (brand and isinstance(purl, str) and purl.startswith("https://") and title and product.get("retrieved_at")):
                dropped.append(DroppedRecord(name=brand, source_url=purl, reason="Catalogue record lacked a name, https source URL, title or retrieval time."))
                continue
            key = _company_key(brand, purl, domain_index)
            entry = built.setdefault(key, {
                "name": brand, "website": None, "qid": None, "lei": None, "entity_status": None,
                "countries": [report.get("market") or ""], "sources": [], "claims": [], "source_kinds": set(),
                "wikidata_src": None, "catalogue_src": None, "gleif_src": None, "sam_src": None,
            })
            entry["source_kinds"].add("catalogue")
            c_src = PublicSource(url=purl, kind="manufacturer_catalogue_page", retrieved_at=product["retrieved_at"],
                                 sha256=product.get("source_sha256"))
            if not any(s.url == purl for s in entry["sources"]):
                entry["sources"].append(c_src)
            if entry["catalogue_src"] is None:
                entry["catalogue_src"] = c_src
            entry["claims"].append(_claim(f"Lists {resolved} product {product.get('model')}"
                                          + (f" (brand {product['brand']})" if product.get("brand") and product["brand"] != brand else ""),
                                          title, purl, product["retrieved_at"]))

    for rec in osm_records:
        name = rec.get("name")
        surl = rec.get("source_url")
        if not (name and isinstance(surl, str) and surl.startswith("https://") and rec.get("retrieved_at")):
            dropped.append(DroppedRecord(name=name, source_url=surl, reason="OSM record lacked a name, https source URL or retrieval time."))
            continue
        key = _company_key(name, rec.get("website"), domain_index)
        entry = built.setdefault(key, {
            "name": name, "website": rec.get("website"), "qid": None, "lei": None, "entity_status": None,
            "countries": [], "sources": [], "claims": [], "source_kinds": set(),
            "wikidata_src": None, "catalogue_src": None, "gleif_src": None, "sam_src": None,
        })
        if not entry["website"] and rec.get("website"):
            entry["website"] = rec["website"]
        _register_domain(key, entry["website"])
        if rec.get("country") and rec["country"] not in entry["countries"]:
            entry["countries"].append(rec["country"])
        o_kind: Literal["osm_nominatim", "osm_overpass"] = "osm_nominatim" if "nominatim" in (rec.get("query_url") or "") else "osm_overpass"
        o_src = PublicSource(url=surl, kind=o_kind, retrieved_at=rec["retrieved_at"])
        if not any(s.url == surl for s in entry["sources"]):
            entry["sources"].append(o_src)
        entry["source_kinds"].add("osm")
        if resolved == "electrical_subcontractor":
            entry["claims"].append(_claim(
                f"Regional {rec.get('tag_label', 'electrical')} record",
                f"OpenStreetMap {surl}: '{name}' ({rec.get('tag_label', 'electrical')}) in {rec.get('city') or rec.get('country')}",
                surl, rec["retrieved_at"],
            ))

    if getter is not None and not has_snapshot:
        kw_map = {
            "transformer": "Transformer",
            "switchgear": "Switchgear",
            "generator": "Generator",
            "electrical_subcontractor": "Electric",
        }
        kw = kw_map.get(resolved)
        if kw:
            kw_hits, _ = lookup_gleif_entities([kw], getter, max_queries=1)
            for _, g in kw_hits.items():
                key = _company_key(g["legal_name"], None, domain_index)
                entry = built.setdefault(key, {
                    "name": g["legal_name"], "website": None, "qid": None, "lei": g["lei"], "entity_status": g["entity_status"],
                    "countries": [], "sources": [], "claims": [], "source_kinds": set(),
                    "wikidata_src": None, "catalogue_src": None, "gleif_src": None, "sam_src": None,
                })
                entry["lei"] = g["lei"]
                entry["entity_status"] = g["entity_status"]
                if g.get("country") and g["country"] not in entry["countries"]:
                    entry["countries"].append(g["country"])
                g_src = PublicSource(url=g["record_url"], kind="gleif_lei", retrieved_at=g["retrieved_at"])
                if not any(s.url == g_src.url for s in entry["sources"]):
                    entry["sources"].append(g_src)
                entry["gleif_src"] = g_src
                if g["entity_status"] == "ACTIVE":
                    entry["source_kinds"].add("gleif")

    if built and getter is not None and not has_snapshot:
        candidate_names = [e["name"] for e in list(built.values())[:8]]
        gleif_hits, gleif_notes = lookup_gleif_entities(candidate_names, getter, max_queries=8)
        ok_gleif = sum(1 for n in gleif_notes if n["status"] == "ok" and "LEI " in n["detail"])
        if gleif_notes and (any(n["status"] == "ok" for n in gleif_notes) or not (offline and fetch is not None)):
            statuses.append(SourceStatus(
                source="GLEIF LEI",
                status="ok" if any(n["status"] == "ok" for n in gleif_notes) else "unavailable",
                detail=f"{ok_gleif} active/matched legal entities checked across {len(gleif_notes)} queries.",
            ))
        for raw_name, g in gleif_hits.items():
            key = _company_key(raw_name, None, domain_index)
            entry = built.get(key)
            if entry is None:
                continue
            entry["lei"] = g["lei"]
            entry["entity_status"] = g["entity_status"]
            if g.get("country") and g["country"] not in entry["countries"]:
                entry["countries"].append(g["country"])
            g_src = PublicSource(url=g["record_url"], kind="gleif_lei", retrieved_at=g["retrieved_at"])
            if not any(s.url == g_src.url for s in entry["sources"]):
                entry["sources"].append(g_src)
            entry["gleif_src"] = g_src
            if g["entity_status"] == "ACTIVE":
                entry["source_kinds"].add("gleif")

        sam_hits, sam_status = lookup_sam_entities(candidate_names, getter, max_queries=5)
        if sam_status != "skipped":
            statuses.append(SourceStatus(source="SAM.gov Entity API", status="ok", detail=f"{len(sam_hits)} active US registrations."))
            for raw_name, sm in sam_hits.items():
                key = _company_key(raw_name, None, domain_index)
                entry = built.get(key)
                if entry:
                    s_src = PublicSource(url=sm["url"], kind="sam_gov", retrieved_at=sm["retrieved_at"])
                    if not any(s.url == s_src.url for s in entry["sources"]):
                        entry["sources"].append(s_src)
                    entry["sam_src"] = s_src
                    entry["source_kinds"].add("sam")

    candidates: list[PublicVendorCandidate] = []
    for key, e in built.items():
        valid_sources = [s for s in e["sources"] if s.url.startswith("https://")]
        if not e["name"] or not valid_sources:
            dropped.append(DroppedRecord(name=e.get("name"), source_url=e["sources"][0].url if e["sources"] else None,
                                         reason="Candidate lacked a readable name or https source URL."))
            continue
        countries = [c for c in e["countries"] if c]
        if countries == ["US"]:
            countries = ["United States"]
        match = _region_match(request.region, countries)
        ref_src = e["catalogue_src"] or e["wikidata_src"] or e["gleif_src"] or valid_sources[0]
        confidence, basis, factors = _score_candidate(
            wikidata_src=e["wikidata_src"],
            catalogue_src=e["catalogue_src"],
            gleif_src=e["gleif_src"],
            gleif_active=(e.get("entity_status") == "ACTIVE"),
            sam_src=e["sam_src"],
            website_src=ref_src if e["website"] else None,
            region=match,
            region_src=ref_src if match else None,
            independent_sources=len(e["source_kinds"]),
        )
        needs = []
        if request.ratings:
            needs.append("Public records do not evidence the requested ratings (" + ", ".join(request.ratings) + "); obtain a datasheet or quote.")
        if subtypes:
            needs.append(f"Wikidata names the product class only; '{' '.join(subtypes)}' construction is not evidenced.")
        if request.region and match is False:
            needs.append(f"Recorded country ({', '.join(countries)}) differs from requested region {request.region!r}; confirm service reach.")
        if request.region and match is None:
            needs.append("No structured country on the public record; confirm the region of supply.")
        if len(e["source_kinds"]) < 2:
            needs.append("Single public record; confirm the company independently before outreach.")
        if e.get("entity_status") and e["entity_status"] != "ACTIVE":
            needs.append(f"GLEIF entity status is {e['entity_status']}; confirm active legal standing.")
        if not (e["wikidata_src"] or e["catalogue_src"]):
            needs.append("No product-class evidence; verify product scope before relying on this company.")
        if confidence < 0.5:
            needs.append("Evidence is thin (confidence below 0.5): a person must verify before relying on this company.")
        claims = e["claims"][:6]
        registry_claims = claims or [
            _claim(
                f"Public entity record ({valid_sources[0].kind})",
                f"Public record {valid_sources[0].url} names {e['name']}; verify product scope.",
                valid_sources[0].url,
                valid_sources[0].retrieved_at,
            )
        ]
        location = ", ".join(countries) or "Not stated in the public record"
        entry = VendorRegistryEntry(
            legal_name=e["name"], website=e["website"], location=location, categories=[resolved],
            capabilities=[VendorClaim(value=c.value, quote=c.quote, source_url=c.source_url, retrieved_at=c.retrieved_at,
                                      subject=e["name"]) for c in registry_claims],
            source_url=valid_sources[0].url, retrieved_at=valid_sources[0].retrieved_at[:10])
        candidates.append(PublicVendorCandidate(
            rank=1, legal_name=e["name"], website=e["website"], wikidata_id=e["qid"],
            lei=e["lei"], entity_status=e["entity_status"], region=countries, region_match=match,
            sources=valid_sources, matched_capabilities=claims, scoring_factors=factors,
            confidence=confidence, confidence_basis=basis,
            needs_human=needs, registry_entry=entry, bid_vendor_label=e["name"]))
    candidates.sort(key=lambda c: (c.region_match is not True and request.region is not None, -c.confidence, -len(c.sources), c.legal_name.casefold()))
    candidates = candidates[:request.max_candidates]
    for i, cand in enumerate(candidates, 1):
        cand.rank = i

    alternatives: list[ProductAlternative] = []
    excluded: list[str] = []
    if request.include_products:
        for report in reports:
            alternatives += _alternatives(request, report, request.specified_manufacturer, excluded)
        alternatives = alternatives[:request.max_candidates]
        for i, alt in enumerate(alternatives, 1):
            alt.rank = i

    limitations = [
        "Public records are leads: they name real companies and listed products, not capacity, ratings, certification, price or current willingness to quote.",
        "Wikidata coverage is incomplete and volunteer-maintained; absence from the list is not evidence a company is unsuitable or absent from the market.",
        "Official websites are as recorded by the public source and were not fetched or verified here.",
        "Catalogue coverage is bounded to reviewed manufacturer adapters and a small page window; it is not a market survey.",
    ]
    if request.specified_manufacturer is None and request.include_products:
        limitations.append("No specified manufacturer was given, so no manufacturer was excluded from product alternatives.")
    if indexed_reports:
        limitations.append("Indexed datasheets support manufacturer identity only here; use find_alternatives with public_catalogue for buyer-spec comparison.")
    if snapshot_info:
        limitations.append(
            f"Buyer-supplied recording retrieved {snapshot_info['snapshot_retrieved_at']}. "
            f"Expires {snapshot_info['snapshot_expires_at']} under the 30-day freshness policy."
        )
    needs_human = sorted({n for c in candidates for n in c.needs_human[:1]}) or ["No candidates: supply a registry or widen the category."]
    if snapshot_info.get("snapshot_expired"):
        needs_human.append("The snapshot has expired. Refresh its source records before relying on the leads.")
    top = max((c.confidence for c in candidates), default=0.0)
    return PublicVendorDiscoveryResult(
        status="candidates_found" if candidates else "none_found",
        message=(f"{len(candidates)} real companies from public sources, {len(alternatives)} product alternatives."
                 if candidates else "No public record met the evidence rules."),
        resolved_category=resolved, candidates=candidates, product_alternatives=alternatives,
        excluded_same_manufacturer=excluded, dropped=dropped, sources=statuses,
        registry_entries=[c.registry_entry for c in candidates],
        confidence=top, confidence_basis=("Highest candidate confidence; see each candidate's basis." if candidates else "No candidate."),
        needs_human=needs_human, limitations=limitations, **snapshot_info, **base)


if __name__ == "__main__":  # pragma: no cover - manual live check
    import sys

    print(discover_public_vendors(PublicVendorRequest(category=sys.argv[1] if len(sys.argv) > 1 else "transformer")).model_dump_json(indent=2))
