import json

import pytest

from pharos.generator_catalog import INDEX, approved_url
from pharos.public_catalog import discover


def product(url, sku):
    metadata = json.dumps({"@type": "Product", "@id": url, "name": "Stationary Generator 100 kW"})
    return (f'<script type="application/ld+json">{metadata}</script>'
            f'<span class="product-sku"><span>Model #:</span> {sku}</span>').encode()


def test_stationary_index_discovers_exact_product_codes_not_slug_guesses():
    a, b = INDEX + "industrial-a/", INDEX + "unit-b-with-different-slug/"
    idx = f'<a href="{a}">First</a><a href="{b}">Second</a><a href="https://elsewhere.example/">No</a>'.encode()
    fixtures = {INDEX: idx, a: product(a, "ORD-105"), b: product(b, "ORD-201")}
    report = discover("generator set", max_pages=2, fetch=lambda url: (url, fixtures[url]))
    assert report["publisher"] == "Generac"
    assert [row["model"] for row in report["products"]] == ["ORD-105", "ORD-201"]
    assert all(row["price"] is None and row["availability"] == "unknown" for row in report["products"])
    assert report["manufacturer_index"]["discovered_product_pages"] == [a, b]


def test_conflicting_visible_model_and_foreign_url_are_rejected():
    url = INDEX + "product/"
    index = f'<a href="{url}">Product</a>'.encode()
    wrong = product(url, "ONE") + b'<span class="product-sku">Model #: TWO</span>'
    report = discover("generator", fetch=lambda requested: (requested, index if requested == INDEX else wrong))
    assert not report["products"]
    assert not approved_url("https://generac.com.example/industrial-products/stationary-generators/product/")
    assert not approved_url(INDEX + "foo%2Fbar/")
    with pytest.raises(ValueError, match="Schneider"):
        discover("generator", publisher="schneider")
