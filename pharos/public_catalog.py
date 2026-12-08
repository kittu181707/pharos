"""Opt-in public product lookup. Source listings never constitute an engineering approval."""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .catalogue_freshness import MAX_CLAIM_AGE_HOURS, review_catalogue_freshness

HOST = "www.se.com"
ROCKWELL_HOST = "configurator.rockwellautomation.com"
REGION = "US"
INDEXES = {
    "transformer": (
        "https://productinfo.se.com/nadigest/5c51d645347bdf0001f1f280/Master/"
        "17714_MAIN%20%28bookmap%29_0000061044.xml/%24/DOE-2016-EE-Three-Phase-Transformers-EXN-EX"
    ),
}
SEEDS = {
    "transformer": ("EX75T3H", "EE75T3H"),
    "drive": ("ATV630D15N4",),
    "circuit breaker": ("QDL22200",),
    "ups": ("SRT3000XLA",),
    "motor starter": ("GV2ME14",),
}
ALIASES = {
    "transformer": "transformer", "transformers": "transformer",
    "dry type transformer": "transformer", "distribution transformer": "transformer",
    "drive": "drive", "vfd": "drive", "variable frequency drive": "drive",
    "variable speed drive": "drive",
    "breaker": "circuit breaker", "circuit breaker": "circuit breaker", "circuit breakers": "circuit breaker",
    "ups": "ups", "uninterruptible power supply": "ups", "uninterruptible power supplies": "ups",
    "motor starter": "motor starter", "motor starters": "motor starter",
    "trash pump": "trash pump", "trash pumps": "trash pump", "trash dewatering pump": "trash pump",
    "generator": "generator", "generators": "generator", "generator set": "generator", "genset": "generator",
}
CATEGORY = {
    "transformer": re.compile(r"\btransformers?\b", re.I),
    "drive": re.compile(r"\b(?:variable (?:speed|frequency) drive|vfd)\b", re.I),
    "circuit breaker": re.compile(r"\bcircuit breakers?\b", re.I),
    "ups": re.compile(r"\b(?:ups|uninterruptible power supply)\b", re.I),
    "motor starter": re.compile(r"\b(?:motor|manual) starters?\b", re.I),
}
PRODUCT_PATH = re.compile(r"/us/en/product/([A-Za-z0-9_-]{1,48})(?:/(?:[A-Za-z0-9_+-]|%2[Bb]){1,350})?/?")
SKU = re.compile(r"[A-Za-z0-9_-]{1,48}")
MAX_BYTES = 4_000_000
MAX_PAGES = 12


def _model(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
            return None
    except ValueError:
        return None
    match = PRODUCT_PATH.fullmatch(parts.path)
    return match[1].upper() if match else None


def _url(model: str) -> str:
    if not SKU.fullmatch(model) or model.lower() == "download-pdf":
        raise ValueError("Model must be a single manufacturer catalogue identifier.")
    return f"https://{HOST}/us/en/product/{model.upper()}/"


class _CatalogueRedirectError(URLError):
    pass


def _fetch_failure(exc: OSError | ValueError) -> str:
    if isinstance(exc, _CatalogueRedirectError):
        return "Manufacturer redirected away from the exact requested model."
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    return type(exc).__name__


class _Redirects(HTTPRedirectHandler):
    max_redirections = 3

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        from .generator_catalog import _same_page
        from .multiquip_catalog import same_page as same_multiquip_page

        if (not _same_page(req.full_url, newurl) and not same_multiquip_page(req.full_url, newurl)
                and (not _model(newurl) or _model(newurl) != _model(req.full_url))):
            raise _CatalogueRedirectError("Redirect left the exact manufacturer product.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url: str) -> tuple[str, bytes]:
    from .generator_catalog import approved_url
    from .multiquip_catalog import approved_url as approved_multiquip_url

    if (not _model(url) and not _rockwell_model(url) and url not in INDEXES.values()
            and not approved_url(url) and not approved_multiquip_url(url)):
        raise ValueError("Only reviewed manufacturer product and index URLs are allowed.")
    request = Request(url, headers={"User-Agent": "Pharos-Catalog/1.0", "Accept": "text/html"})
    with build_opener(_Redirects()).open(request, timeout=8) as response:
        if response.headers.get_content_type() != "text/html":
            raise ValueError("Expected a manufacturer HTML product page.")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise ValueError("Manufacturer page exceeds the byte limit.")
        return response.url, body


class _ProductPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.records: list[dict] = []
        self._json: list[str] | None = None
        self.replacements: list[str] = []
        self._section_depth = 0
        self._replacement_header: list[str] | None = None
        self._labeled_section = False
        self._section_links: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "section":
            if self._section_depth:
                self._section_depth += 1
            elif "substitutions" in (attrs.get("class") or "").split():
                self._section_depth = 1
                self._labeled_section = False
                self._section_links = []
        elif tag == "h2" and self._section_depth == 1:
            self._replacement_header = []
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
            if self._section_depth:
                self._section_links.append(attrs["href"])
        elif tag == "script" and attrs.get("type") == "application/ld+json":
            self._json = []

    def handle_data(self, data):
        if self._json is not None:
            self._json.append(data)
        if self._replacement_header is not None:
            self._replacement_header.append(data)

    def handle_endtag(self, tag):
        if tag == "h2" and self._replacement_header is not None:
            header = " ".join("".join(self._replacement_header).lower().split())
            self._labeled_section |= header in {"recommended replacement", "recommended replacements", "recommended replacement(s)"}
            self._replacement_header = None
        if tag == "section" and self._section_depth:
            self._section_depth -= 1
            if not self._section_depth:
                if self._labeled_section:
                    self.replacements.extend(self._section_links)
                self._replacement_header = None
        if tag == "script" and self._json is not None:
            raw = "".join(self._json)
            self._json = None
            try:
                root = json.loads(raw)
            except (ValueError, RecursionError):
                return
            records = root.get("@graph", [root]) if isinstance(root, dict) else root
            if isinstance(records, list):
                self.records.extend(item for item in records if isinstance(item, dict))


class _OrderableLinks(HTMLParser):
    """Catalogues label links with the orderable model; descriptive links are not SKUs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.models: dict[str, None] = {}
        self._link: tuple[str, list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            model = _model(dict(attrs).get("href") or "")
            self._link = (model, []) if model and model.lower() != "download-pdf" else None

    def handle_data(self, data):
        if self._link is not None:
            self._link[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._link is not None:
            model, label = self._link
            if "".join(label).strip().upper() == model:
                self.models[model] = None
            self._link = None


def _parse(url: str, body: bytes, category: str, retrieved_at: str) -> tuple[dict | None, list[str]]:
    model = _model(url)
    if model is None:
        return None, []
    parser = _ProductPage()
    parser.feed(body.decode("utf-8", errors="replace"))
    parser.close()
    matches = [
        p for p in parser.records
        if p.get("@type") == "Product" and isinstance(p.get("sku"), str)
        and p["sku"].upper() == model and isinstance(p.get("name"), str)
    ]
    if len(matches) != 1 or not CATEGORY[category].search(matches[0]["name"]):
        return None, []
    p = matches[0]
    raw = p.get("offers")
    offer = raw if isinstance(raw, dict) and raw.get("@type") == "Offer" else {}
    if not isinstance(offer.get("url"), str) or _model(offer["url"]) != model:
        offer = {}
    availability = offer.get("availability")
    states = {
        "InStock": "listed_in_stock", "OutOfStock": "listed_out_of_stock",
        "BackOrder": "listed_backorder", "PreOrder": "listed_preorder",
        "Discontinued": "listed_discontinued",
    }
    prefix = "https://schema.org/"
    status = states.get(availability[len(prefix):], "unknown") if isinstance(availability, str) and availability.startswith(prefix) else "unknown"
    price = None
    currency = offer.get("priceCurrency")
    valid_fields = {
        key: (offer[key] if isinstance(offer[key], str) or offer[key] is None
              else {"unsupported_value_type": type(offer[key]).__name__})
        for key in ("validThrough", "priceValidUntil") if key in offer
    }
    if status != "listed_discontinued" and isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency):
        try:
            amount = Decimal(str(offer.get("price")))
            if amount.is_finite() and 0 < amount <= Decimal("1000000000000") and amount.as_tuple().exponent >= -6:
                price = {"amount": str(amount), "currency": currency, "kind": "manufacturer_listed_price"}
        except InvalidOperation:
            pass
    brand = p.get("brand")
    brand_name = brand.get("name") if isinstance(brand, dict) and isinstance(brand.get("name"), str) else None
    edges: list[str] = []
    datasheets: list[str] = []
    for link in parser.links:
        try:
            resolved = urljoin(url, link)
            parts = urlsplit(resolved)
        except ValueError:
            continue
        next_model = _model(resolved)
        if next_model and next_model != model and next_model.lower() != "download-pdf":
            edges.append(next_model)
        if (parts.scheme, parts.netloc, parts.path, parts.fragment) == (
            "https", HOST, f"/us/en/product/download-pdf/{p['sku']}", "",
        ):
            datasheets.append(resolved)
    replacements = {}
    for link in parser.replacements:
        try:
            linked = urljoin(url, link)
            replacement = _model(linked)
        except ValueError:
            continue
        if replacement and replacement != model:
            replacements[replacement] = {"model": replacement, "source_url": linked}
    return {
        "model": p["sku"], "brand": brand_name, "title": p["name"], "market": REGION,
        "source_url": url, "source_sha256": hashlib.sha256(body).hexdigest(),
        "retrieved_at": retrieved_at, "document_revision": None,
        "evidence": {"sku": p["sku"], "name": p["name"], "availability": availability,
                     "price": offer.get("price") if price else None, "priceCurrency": currency if price else None,
                     "offer_validity": valid_fields},
        "availability": status, "price": price, "datasheet_links": sorted(set(datasheets)),
        "manufacturer_recommended_replacements": list(replacements.values()),
        "engineering_status": "not_evaluated",
    }, list(dict.fromkeys(edges))


def _rockwell_model(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if (parts.scheme, parts.netloc, parts.query, parts.fragment) != ("https", ROCKWELL_HOST, "", ""):
        return None
    match = re.fullmatch(r"/api/Product/([A-Za-z0-9_-]{1,48})/cutsheet", parts.path)
    return match[1].upper() if match else None


class _CutSheet(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._tag = None
        self._value: list[str] = []
        self._cells: list[str] = []
        self.rows: dict[str, set[str]] = {}
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._cells = []
        elif tag in {"title", "td"}:
            self._tag, self._value = tag, []
        elif tag == "a" and (href := dict(attrs).get("href")):
            self.links.append(href)

    def handle_data(self, data):
        if self._tag:
            self._value.append(data)

    def handle_endtag(self, tag):
        if tag == self._tag:
            value = " ".join("".join(self._value).split())
            self._tag = None
            if tag == "title":
                self.title = value
            elif tag == "td":
                self._cells.append(value)
        if tag == "tr" and len(self._cells) == 2:
            label, value = self._cells
            self.rows.setdefault(label, set()).add(value)


def _rockwell_discover(start_model, fetch):
    model = start_model or "25B-D024N104"
    if not SKU.fullmatch(model):
        raise ValueError("Model must be a single manufacturer catalogue identifier.")
    model = model.upper()
    url = f"https://{ROCKWELL_HOST}/api/Product/{model}/cutsheet"
    records, skipped = [], []
    try:
        final, body = fetch(url)
        if _rockwell_model(final) != model or len(body) > MAX_BYTES:
            raise ValueError("Response does not match the requested cut sheet.")
        page = _CutSheet()
        page.feed(body.decode("utf-8", errors="replace"))
        page.close()
        bulletin = page.rows.get("Bulletin Number", set())
        exact_link = f"https://{ROCKWELL_HOST}/#/configurator/{model}/summary"
        if (page.title.casefold() != f"cut sheet {model}".casefold()
                or exact_link.casefold() not in {link.casefold() for link in page.links}
                or len(bulletin) != 1 or not re.search(r"\b(?:AC|variable (?:frequency|speed)) drive\b", next(iter(bulletin)), re.I)):
            skipped.append({"source_url": url, "reason": "No unambiguous exact drive cut sheet."})
        else:
            tracked = ("Voltage Class", "Output Current", "Enclosure Type", "Frame Size", "EMC Filtering Options")
            fields = {
                label: next(iter(page.rows[label])) for label in tracked
                if len(page.rows.get(label, set())) == 1 and next(iter(page.rows[label]))
            }
            conflicts = {label: sorted(page.rows[label]) for label in tracked if len(page.rows.get(label, set())) > 1}
            records.append({
                "model": model, "brand": "Allen-Bradley", "title": next(iter(bulletin)), "market": REGION,
                "source_url": final, "source_sha256": hashlib.sha256(body).hexdigest(),
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "document_revision": None, "evidence": {"sku": model, "document_title": page.title, "fields": fields},
                "availability": "unknown", "price": None, "datasheet_links": [],
                "manufacturer_recommended_replacements": [], "configuration_conflicts": conflicts,
                "engineering_status": "not_evaluated",
            })
    except (OSError, ValueError) as exc:
        reason = _fetch_failure(exc)
        skipped.append({"source_url": url, "reason": reason})
    return {
        "category": "drive", "publisher": "Rockwell Automation", "market": REGION,
        "pages_attempted": 1, "products": records, "skipped": skipped, "manufacturer_index": None,
        "limitations": [
            "Exact-model configurator lookup, not a Rockwell catalogue crawl.",
            "The cut sheet is not evidence of stock, lifecycle status, or price.",
            "The reported values are source fields, not a buyer-requirement assessment.",
        ],
    }


def discover(category: str, *, publisher: str | None = None, start_model: str | None = None,
             max_pages: int = 5, index_offset: int = 0, max_claim_age_hours: int = MAX_CLAIM_AGE_HOURS,
             fetch=_fetch):
    """Discover bounded public listings and qualify the age of their claims."""
    if type(max_claim_age_hours) is not int or not 1 <= max_claim_age_hours <= MAX_CLAIM_AGE_HOURS:
        raise ValueError(f"Claim age must be 1 to {MAX_CLAIM_AGE_HOURS} hours.")
    report = _discover(category, publisher=publisher, start_model=start_model, max_pages=max_pages,
                       index_offset=index_offset, fetch=fetch)
    return review_catalogue_freshness(report, max_claim_age_hours=max_claim_age_hours)


def _discover(category: str, *, publisher: str | None = None, start_model: str | None = None, max_pages: int = 5, index_offset: int = 0, fetch=_fetch):
    """Walk bounded manufacturer product links without sending private project text."""
    alias = " ".join(re.sub(r"[^a-z0-9]+", " ", category.lower()).split())
    category = ALIASES.get(alias)
    if category is None:
        raise ValueError("Supported discovery categories: " + ", ".join([*SEEDS, "generator", "trash pump"]) + ".")
    if not 1 <= max_pages <= MAX_PAGES:
        raise ValueError(f"max_pages must be in 1..{MAX_PAGES}.")
    if index_offset < 0:
        raise ValueError("Index offset cannot be negative.")
    publisher = publisher or {"generator": "generac", "trash pump": "multiquip"}.get(category, "schneider")
    if publisher == "multiquip":
        if category != "trash pump":
            raise ValueError("Multiquip lookup currently supports dewatering trash pumps only.")
        from .multiquip_catalog import discover as discover_trash_pumps
        return discover_trash_pumps(start_model, max_pages, index_offset, fetch)
    if publisher == "generac":
        if category != "generator":
            raise ValueError("Generac lookup currently supports stationary generators only.")
        from .generator_catalog import discover as discover_generators
        return discover_generators(start_model, max_pages, index_offset, fetch)
    if index_offset and (start_model or category not in INDEXES or publisher != "schneider"):
        raise ValueError("An index offset requires a public index and no start model.")
    if publisher == "rockwell":
        if category != "drive":
            raise ValueError("Rockwell lookup currently supports drives only.")
        return _rockwell_discover(start_model, fetch)
    if publisher != "schneider":
        raise ValueError("Unknown catalogue publisher.")
    if category not in SEEDS:
        raise ValueError("Schneider lookup does not support the requested category.")
    records, skipped = [], []
    index = None
    index_attempted = False
    initial = [_url(start_model)] if start_model else [_url(s) for s in SEEDS[category]]
    if not start_model and (index_url := INDEXES.get(category)):
        index_attempted = True
        try:
            final, body = fetch(index_url)
            if final != index_url or len(body) > MAX_BYTES:
                raise ValueError("Unexpected catalogue index response.")
            index_parser = _OrderableLinks()
            index_parser.feed(body.decode("utf-8", errors="replace"))
            index_parser.close()
            if not index_parser.models:
                raise ValueError("No exact orderable model links were found.")
            model_ids = list(index_parser.models)
            index = {
                "source_url": final, "source_sha256": hashlib.sha256(body).hexdigest(),
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "discovered_model_ids": model_ids,
                "ordered_roster_sha256": hashlib.sha256("\n".join(model_ids).encode("ascii")).hexdigest(),
            }
            initial = [_url(model) for model in model_ids[index_offset:index_offset + max_pages]]
            index["window"] = {"offset": index_offset, "limit": max_pages, "model_count": len(initial)}
        except (OSError, ValueError) as exc:
            reason = _fetch_failure(exc)
            skipped.append({"source_url": index_url, "reason": f"Catalogue index unavailable: {reason}"})
            if index_offset:
                initial = []
    queue = deque(initial)
    scheduled = {_model(u) for u in initial}
    attempts = 0
    while queue and attempts < max_pages:
        url = queue.popleft()
        attempts += 1
        try:
            final, body = fetch(url)
            if _model(final) != _model(url) or len(body) > MAX_BYTES:
                raise ValueError("Response did not match the requested model or size limit.")
            record, related = _parse(final, body, category, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        except (OSError, ValueError) as exc:
            reason = _fetch_failure(exc)
            skipped.append({"source_url": url, "reason": reason})
            continue
        if record is None:
            skipped.append({"source_url": url, "reason": "No unambiguous exact-SKU record in this category."})
            continue
        records.append(record)
        for model in related:
            if model not in scheduled and attempts + len(queue) < max_pages:
                scheduled.add(model)
                queue.append(_url(model))
    return {
        "category": category, "publisher": "Schneider Electric", "market": REGION,
        "pages_attempted": attempts + int(index_attempted), "products": records, "skipped": skipped,
        "manufacturer_index": index,
        "limitations": [
            "Bounded manufacturer catalogue discovery, not exhaustive market coverage.",
            "Listed availability and price are source claims, not confirmed stock or binding offers.",
            "Linked datasheets are not fetched, version-verified or assessed by this lookup.",
            "Only labeled manufacturer replacements are reported as such; they are not proof of equivalence.",
        ],
    }


def screen_listings(report: dict, buyer_spec: Path, datasheets: list[Path]) -> dict:
    """Check only locally supplied, exact-model datasheets against the buyer specification."""
    from .core import find_alternatives
    from .schemas import CaseInput, DocumentInput
    from .store import Store

    if len({path.name.casefold() for path in datasheets}) != len(datasheets):
        raise ValueError("Use unique datasheet filenames so citations cannot be confused.")
    documents = [DocumentInput(role="spec", path=str(buyer_spec.resolve()), name=buyer_spec.name)]
    documents.extend(DocumentInput(role="library", path=str(path.resolve()), name=path.name) for path in datasheets)
    from tempfile import TemporaryDirectory

    max_candidates = 10_000
    with TemporaryDirectory(prefix="pharos-catalogue-") as tmp:
        store = Store(str(Path(tmp) / "case.db"))
        assessed = find_alternatives(CaseInput(documents=documents), store, max_candidates=max_candidates)
    if len(assessed.candidates) >= max_candidates:
        raise ValueError("Too many local variants to rule out duplicate model records; narrow the library.")
    by_model: dict[str, list] = {}
    for assessment in assessed.candidates:
        if assessment.model:
            by_model.setdefault(assessment.model.strip().casefold(), []).append(assessment)
    products = []
    for product in report["products"]:
        model = product.get("model")
        candidates = by_model.get(model.strip().casefold(), []) if isinstance(model, str) else []
        product = dict(product)
        if len(candidates) == 1:
            candidate = candidates[0]
            product["engineering_status"] = candidate.verdict
            product["engineering_evidence"] = {
                "source_kind": "operator_supplied_model_datasheet",
                "assessment": candidate.model_dump(mode="json"),
                "qualification": "Not a supplier commitment, certified equivalence, or engineering sign-off.",
            }
        else:
            product["engineering_status"] = "needs_confirmation"
            product["engineering_reason"] = ("Multiple datasheet records match this model." if candidates
                                             else "No exact model in the supplied datasheets.")
        products.append(product)
    return {**report, "products": products}


def _archive_fetch(directory: Path, fetch=_fetch):
    """Save exact public responses as inert, content-addressed replay artifacts."""
    directory.mkdir(parents=True, exist_ok=True)

    def fetch_and_archive(url):
        final, body = fetch(url)
        if len(body) > MAX_BYTES:
            raise ValueError("Manufacturer page exceeds the byte limit.")
        name = hashlib.sha256(body).hexdigest() + ".source"
        target = directory / name
        try:
            with target.open("xb") as stream:
                stream.write(body)
        except FileExistsError:
            if target.is_symlink() or not target.is_file():
                raise ValueError("Existing source artifact is not a regular file.")
            with target.open("rb") as stream:
                if stream.read(MAX_BYTES + 1) != body:
                    raise ValueError("Existing source artifact does not match its content hash.")
        return final, body

    return fetch_and_archive


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("category", nargs="?")
    parser.add_argument("--review-report", type=Path, help="Re-check the age of a saved catalogue JSON without network access.")
    parser.add_argument("--max-claim-age-hours", type=int, default=MAX_CLAIM_AGE_HOURS,
                        help=f"Maximum age of a listing observation (1–{MAX_CLAIM_AGE_HOURS} hours).")
    parser.add_argument("--publisher", choices=("schneider", "rockwell", "generac", "multiquip"))
    parser.add_argument("--start-model", help="Optional exact SKU to start from instead of the public index or fallback seeds.")
    parser.add_argument("--max-pages", type=int, default=5)
    parser.add_argument("--index-offset", type=int, default=0, help="Skip this many entries in a public manufacturer index.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source-dir", type=Path, help="Keep exact public responses as inert files named by SHA-256.")
    parser.add_argument("--buyer-spec", type=Path, help="Evaluate listings against this local spec without uploading it.")
    parser.add_argument("--datasheet", type=Path, action="append", default=[], help="Local model datasheet; repeat as needed.")
    args = parser.parse_args(argv)
    if bool(args.buyer_spec) != bool(args.datasheet):
        parser.error("Provide both --buyer-spec and at least one --datasheet to evaluate local requirements.")
    if args.review_report and (args.category or args.publisher or args.start_model or args.source_dir
                               or args.index_offset or args.max_pages != 5 or args.buyer_spec or args.datasheet):
        parser.error("--review-report cannot be combined with discovery or engineering-screen options.")
    if not args.category and not args.review_report:
        parser.error("Provide a discovery category or --review-report.")
    try:
        if args.review_report:
            with args.review_report.open("rb") as stream:
                saved = stream.read(MAX_BYTES + 1)
            if len(saved) > MAX_BYTES:
                raise ValueError("The saved catalogue report exceeds the byte limit.")
            report = review_catalogue_freshness(json.loads(saved), max_claim_age_hours=args.max_claim_age_hours)
        else:
            fetch = _archive_fetch(args.source_dir) if args.source_dir else _fetch
            report = discover(args.category, publisher=args.publisher, start_model=args.start_model,
                              max_pages=args.max_pages, index_offset=args.index_offset,
                              max_claim_age_hours=args.max_claim_age_hours, fetch=fetch)
            if args.buyer_spec and report["products"]:
                report = screen_listings(report, args.buyer_spec, args.datasheet)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    payload = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
    return 0 if report["products"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
