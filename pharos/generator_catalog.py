"""Generac stationary-generator catalogue adapter. Skus come from product pages, not URL slugs."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from urllib.parse import urljoin, urlsplit

HOST = "www.generac.com"
PATH = "/industrial-products/stationary-generators/"
INDEX = f"https://{HOST}{PATH}"
_PATH = re.compile(re.escape(PATH) + r"[a-z0-9][a-z0-9-]{1,169}/?")
_MODEL = re.compile(r"[A-Z0-9][A-Z0-9_-]{2,47}", re.I)


def approved_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return ((parts.scheme, parts.netloc, parts.query, parts.fragment) == ("https", HOST, "", "")
            and (parts.path == PATH or bool(_PATH.fullmatch(parts.path))))


def _same_page(left: str, right: str) -> bool:
    return approved_url(left) and approved_url(right) and left.rstrip("/") == right.rstrip("/")


def discover(start_model, max_pages, index_offset, fetch):
    # Import lazily: public_catalog provides shared bounded HTML fetching and generic JSON-LD parsing.
    from .public_catalog import MAX_BYTES, _ProductPage, _fetch_failure

    class _GeneratorPage(_ProductPage):
        def __init__(self):
            super().__init__()
            self.skus: set[str] = set()
            self._sku_parts: list[str] | None = None
            self._sku_depth = 0

        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag == "span":
                if self._sku_depth:
                    self._sku_depth += 1
                elif "product-sku" in (dict(attrs).get("class") or "").split():
                    self._sku_parts, self._sku_depth = [], 1

        def handle_data(self, data):
            super().handle_data(data)
            if self._sku_parts is not None:
                self._sku_parts.append(data)

        def handle_endtag(self, tag):
            super().handle_endtag(tag)
            if tag == "span" and self._sku_depth:
                self._sku_depth -= 1
                if not self._sku_depth:
                    label = " ".join("".join(self._sku_parts or []).split())
                    self._sku_parts = None
                    if label.casefold().startswith("model #:"):
                        code = label[8:].strip()
                        if _MODEL.fullmatch(code):
                            self.skus.add(code.upper())

    if start_model and (not _MODEL.fullmatch(start_model) or index_offset):
        raise ValueError("An exact Generac model and an index offset cannot be combined, and the model must be a SKU.")
    products, skipped = [], []
    catalogue = None
    attempts = 1
    try:
        final, body = fetch(INDEX)
        if not _same_page(final, INDEX) or len(body) > MAX_BYTES:
            raise ValueError("Unexpected public catalogue response.")
        index = _ProductPage()
        index.feed(body.decode("utf-8", errors="replace"))
        index.close()
        ordered: dict[str, None] = {}
        for href in index.links:
            try:
                linked = urljoin(INDEX, href)
            except ValueError:
                continue
            if approved_url(linked) and not _same_page(linked, INDEX):
                ordered[linked.rstrip("/") + "/"] = None
        urls = list(ordered)
        if not urls:
            raise ValueError("No stationary generator pages found in the public index.")
        catalogue = {
            "source_url": final, "source_sha256": hashlib.sha256(body).hexdigest(),
            "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "discovered_product_pages": urls,
            "ordered_roster_sha256": hashlib.sha256("\n".join(urls).encode("ascii")).hexdigest(),
        }
    except (OSError, ValueError) as exc:
        skipped.append({"source_url": INDEX, "reason": f"Catalogue index unavailable: {_fetch_failure(exc)}"})
        urls = []

    if start_model:
        # A hint for request ordering only. Never assign a model based on the URL.
        hint = re.compile(rf"(?<![a-z0-9]){re.escape(start_model)}(?![a-z0-9])", re.I)
        urls = sorted(urls, key=lambda url: not bool(hint.search(urlsplit(url).path)))
    window = urls[index_offset:index_offset + max_pages]
    if catalogue:
        catalogue["window"] = {"offset": index_offset, "limit": max_pages, "page_count": len(window)}
    for url in window:
        attempts += 1
        try:
            final, body = fetch(url)
            if not _same_page(url, final) or len(body) > MAX_BYTES:
                raise ValueError("Unexpected public product response.")
            page = _GeneratorPage()
            page.feed(body.decode("utf-8", errors="replace"))
            page.close()
            matching = [
                p for p in page.records if p.get("@type") == "Product"
                and isinstance(p.get("@id"), str) and _same_page(final, p["@id"])
                and isinstance(p.get("name"), str)
                and re.search(r"\bgenerator\b", p["name"], re.I)
            ]
            if len(matching) != 1 or len(page.skus) != 1:
                skipped.append({"source_url": url, "reason": "No unambiguous named product and visible model label."})
                continue
            sku = next(iter(page.skus))
            if start_model and sku.casefold() != start_model.casefold():
                skipped.append({"source_url": url, "reason": "Confirmed model is not the requested SKU."})
                continue
            p = matching[0]
            products.append({
                "model": sku, "brand": "Generac", "title": p["name"], "market": "US",
                "source_url": final, "source_sha256": hashlib.sha256(body).hexdigest(),
                "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "document_revision": None,
                "evidence": {"model_label": f"Model #: {sku}", "name": p["name"]},
                "availability": "unknown", "price": None, "datasheet_links": [],
                "manufacturer_recommended_replacements": [], "engineering_status": "not_evaluated",
            })
            if start_model:
                break
        except (OSError, ValueError) as exc:
            skipped.append({"source_url": url, "reason": _fetch_failure(exc)})
    return {
        "category": "generator", "publisher": "Generac", "market": "US",
        "pages_attempted": attempts, "products": products, "skipped": skipped,
        "manufacturer_index": catalogue,
        "limitations": [
            "Bounded stationary-generator catalogue index, not total market coverage.",
            "Product page names and model labels do not establish an orderable configuration, price or availability.",
        ],
    }
