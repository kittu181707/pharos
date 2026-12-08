"""Bounded Multiquip US trash-pump catalogue discovery."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit

HOST = "www.multiquip.com"
INDEX = f"https://{HOST}/multiquip/trash-pumps.htm"
SKU = re.compile(r"(?=[A-Z0-9-]*[0-9])[A-Z][A-Z0-9-]{2,29}", re.I | re.ASCII)
_PATH = re.compile(r"/multiquip/([^/]+)\.htm")
_CATEGORY = re.compile(r"\btrash pumps?\b", re.I)


def _url_model(url: str, *, metadata=False) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    schemes = {"https", "http"} if metadata else {"https"}
    if parts.scheme not in schemes or (parts.netloc, parts.query, parts.fragment) != (HOST, "", ""):
        return None
    match = _PATH.fullmatch(parts.path)
    return match[1].upper() if match and SKU.fullmatch(match[1]) else None


def approved_url(url: str) -> bool:
    return url == INDEX or _url_model(url) is not None


def same_page(left: str, right: str) -> bool:
    if left == INDEX:
        return right == INDEX
    model = _url_model(left)
    return bool(model and model == _url_model(right))


def _text(parts: list[str]) -> str:
    return " ".join("".join(parts).split())


class _Page(HTMLParser):
    def __init__(self, body: bytes):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, set[str]] = defaultdict(set)
        self.h1: set[str] = set()
        self.teasers: set[str] = set()
        self.anchors: list[tuple[str, str]] = []
        self._anchor: tuple[str, list[str]] | None = None
        self._heading: list[str] | None = None
        self._teaser: list[str] = []
        self._teaser_depth = 0
        self.feed(body.decode("utf-8", errors="replace"))
        self.close()

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if tag == "meta" and attr.get("property") in {"og:title", "og:type", "og:url"} and attr.get("content"):
            self.meta[attr["property"]].add(attr["content"].strip())
        elif tag == "a":
            self._anchor = (attr["href"], []) if attr.get("href") else None
        elif tag == "h1":
            self._heading = []
        elif tag == "div":
            if self._teaser_depth:
                self._teaser_depth += 1
            elif attr.get("id") == "teaser":
                self._teaser_depth = 1
                self._teaser = []

    def handle_endtag(self, tag):
        if tag == "a" and self._anchor is not None:
            self.anchors.append((self._anchor[0], _text(self._anchor[1])))
            self._anchor = None
        elif tag == "h1" and self._heading is not None:
            self.h1.add(_text(self._heading))
            self._heading = None
        elif tag == "div" and self._teaser_depth:
            self._teaser_depth -= 1
            if not self._teaser_depth:
                self.teasers.add(_text(self._teaser))

    def handle_data(self, data):
        if self._anchor is not None:
            self._anchor[1].append(data)
        if self._heading is not None:
            self._heading.append(data)
        if self._teaser_depth:
            self._teaser.append(data)


def _when() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _checksum(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _source_page(final: str, body: bytes, model: str) -> dict | None:
    page = _Page(body)
    if ({mark.upper() for mark in page.h1} != {model}
            or {mark.upper() for mark in page.meta["og:title"]} != {model}
            or {mark.casefold() for mark in page.meta["og:type"]} != {"product"}
            or {_url_model(url, metadata=True) for url in page.meta["og:url"]} != {model}
            or len(page.teasers) != 1):
        return None
    title = next(iter(page.teasers))
    if not _CATEGORY.search(title) or len(title) > 500:
        return None
    documents = set()
    for href, label in page.anchors:
        if label.casefold() != f"{model} Data Sheet".casefold():
            continue
        try:
            link = urljoin(final, href)
            parts = urlsplit(link)
        except ValueError:
            continue
        if ((parts.scheme, parts.netloc, parts.query, parts.fragment) == ("https", HOST, "", "")
                and parts.path.casefold() == f"/multiquip/pdfs/{model}_data_sheet.pdf".casefold()):
            documents.add(link)
    # The site-wide navigation links to discontinued equipment even on current
    # pages. Never infer lifecycle from navigation, an index listing or an error.
    lifecycle_quote = None
    for clause in re.split(r"\s*[;|]\s*", title):
        if re.fullmatch(rf"(?:model )?{re.escape(model)} (?:is |has been )?discontinued[.]?", clause, re.I):
            lifecycle_quote = clause
    return {
        "model": model, "brand": "Multiquip", "title": title, "market": "US",
        "source_url": final, "source_sha256": _checksum(body), "retrieved_at": _when(),
        "document_revision": None,
        "evidence": {"model_label": next(iter(sorted(page.h1))), "name": title,
                     "lifecycle_statement": lifecycle_quote},
        "lifecycle": "manufacturer_listed_discontinued" if lifecycle_quote else "unknown",
        "availability": "unknown", "price": None, "datasheet_links": sorted(documents),
        "manufacturer_recommended_replacements": [], "engineering_status": "not_evaluated",
    }


def discover(start_model: str | None, max_pages: int, index_offset: int, fetch) -> dict:
    from .public_catalog import MAX_BYTES, _fetch_failure

    products, skipped = [], []
    attempts = 0
    catalogue = None
    if start_model is not None:
        if index_offset or not SKU.fullmatch(start_model):
            raise ValueError("Use an exact Multiquip model with no index offset.")
        urls = {start_model.upper(): f"https://{HOST}/multiquip/{start_model.upper()}.htm"}
    else:
        attempts += 1
        urls = {}
        try:
            final, body = fetch(INDEX)
            if final != INDEX or len(body) > MAX_BYTES:
                raise ValueError("Unexpected Multiquip index response.")
            index = _Page(body)
            # Some live catalogue anchors name an older model than the route
            # they point at. Preserve those conflicts without following them.
            conflicts: dict[tuple[str, str], dict] = {}
            for href, label in index.anchors:
                if not SKU.fullmatch(label):
                    continue
                try:
                    link = urljoin(INDEX, href)
                except ValueError:
                    continue
                intended = _url_model(link)
                if intended == label.upper():
                    urls.setdefault(intended, link)
                elif intended:
                    conflicts[(label, link)] = {"label": label, "linked_model_hint": intended, "source_url": link}
            if not urls and not conflicts:
                raise ValueError("No matching model labels and URLs on the Multiquip index.")
            model_ids = list(urls)
            catalogue = {
                "source_url": final, "source_sha256": _checksum(body), "retrieved_at": _when(),
                "discovered_model_ids": model_ids,
                "ordered_roster_sha256": _checksum("\n".join(model_ids).encode("ascii")),
                "unverified_index_conflicts": list(conflicts.values()),
            }
            if not urls:
                skipped.append({"source_url": INDEX, "reason": "Index model labels and links disagree."})
        except (OSError, ValueError) as exc:
            skipped.append({"source_url": INDEX, "reason": f"Catalogue index unavailable: {_fetch_failure(exc)}"})

    window = list(urls.items())[index_offset:index_offset + max_pages]
    if catalogue is not None:
        catalogue["window"] = {"offset": index_offset, "limit": max_pages, "model_count": len(window)}
    for model, url in window:
        attempts += 1
        try:
            final, body = fetch(url)
            if not same_page(url, final) or len(body) > MAX_BYTES:
                raise ValueError("Unexpected Multiquip model response.")
            product = _source_page(final, body, model)
            if product is None:
                skipped.append({"source_url": url, "reason": "No exact named product matching the trash-pump category."})
            else:
                products.append(product)
        except (OSError, ValueError) as exc:
            skipped.append({"source_url": url, "reason": _fetch_failure(exc)})
    return {
        "category": "trash pump", "publisher": "Multiquip", "market": "US",
        "pages_attempted": attempts, "products": products, "skipped": skipped,
        "manufacturer_index": catalogue,
        "limitations": [
            "One manufacturer category and exact public model pages, not a market survey.",
            "Listed model identity does not confirm orderability, pump performance at an operating point, or stock.",
            "Linked datasheets were not fetched, revision-checked, or used for an engineering evaluation.",
        ],
    }
