import hashlib

import pytest

from pharos.multiquip_catalog import INDEX, approved_url
from pharos.public_catalog import _Redirects, discover
from urllib.request import Request

BASE = "https://www.multiquip.com/multiquip/"


def _product(model, *, title="Engine-driven trash pump", heading=None, meta_model=None, extra=""):
    # Trimmed template replay: model labels, legacy OG URL and teaser mirror
    # the public page shape; wording, product selection and errors are fixtures.
    return f'''
    <meta property="og:title" content="{meta_model or model}">
    <meta property="og:type" content="Product">
    <meta property="og:url" content="http://www.multiquip.com/multiquip/{model}.htm">
    <nav><a href="/multiquip/usedequipment.htm">Discontinued and Used Equipment</a></nav>
    <h1>{heading or model}</h1><div id="teaser">{title}</div>
    <a href="/multiquip/pdfs/{model}_Data_Sheet.pdf">{model} Data Sheet</a>
    <a href="https://example.invalid/{model}_Data_Sheet.pdf">{model} Data Sheet</a>
    {extra}'''.encode()


def test_index_discovers_unseeded_sku_preserves_source_and_withholds_mismatched_label():
    index = b'''
    <a href="/multiquip/ZZ900.htm"><strong>ZZ900</strong></a>
    <a href="/multiquip/ZZ900.htm"><strong>ZZ900</strong></a>
    <a href="/multiquip/ZZ901.htm"><strong>ZZ901</strong></a>
    <a href="/multiquip/NEW123.htm"><strong>OLD123</strong></a>
    <a href="https://evil.example/multiquip/ABC123.htm">ABC123</a>'''
    calls = []

    def fetch(url):
        calls.append(url)
        return url, index if url == INDEX else _product("ZZ901")

    report = discover("trash pumps", index_offset=1, max_pages=1, fetch=fetch)
    assert calls == [INDEX, BASE + "ZZ901.htm"] and report["pages_attempted"] == 2
    assert report["manufacturer_index"]["discovered_model_ids"] == ["ZZ900", "ZZ901"]
    assert report["manufacturer_index"]["unverified_index_conflicts"] == [{
        "label": "OLD123", "linked_model_hint": "NEW123", "source_url": BASE + "NEW123.htm",
    }]
    assert report["manufacturer_index"]["source_sha256"] == hashlib.sha256(index).hexdigest()
    product, = report["products"]
    assert product["model"] == "ZZ901" and product["lifecycle"] == "unknown"
    assert product["price"] is None and product["availability"] == "unknown"
    assert product["datasheet_links"] == [BASE + "pdfs/ZZ901_Data_Sheet.pdf"]
    assert product["source_sha256"] == hashlib.sha256(_product("ZZ901")).hexdigest()


@pytest.mark.parametrize("body", [
    _product("ZZ901", heading="ZZ902"),
    _product("ZZ901", meta_model="ZZ902"),
    _product("ZZ901", title="Clear-water centrifugal pump"),
    _product("ZZ901", extra='<meta property="og:url" content="https://www.multiquip.com/multiquip/ZZ902.htm">'),
    _product("ZZ901", extra="<h1>ZZ902</h1>"),
])
def test_does_not_turn_mismatched_or_unrelated_pages_into_products(body):
    report = discover("trash pump", start_model="zz901", fetch=lambda url: (url, body))
    assert report["pages_attempted"] == 1
    assert report["products"] == [] and len(report["skipped"]) == 1


def test_only_model_local_explicit_discontinuation_is_used():
    def run(title):
        body = _product("ZZ901", title=title)
        return discover("trash pump", start_model="ZZ901", fetch=lambda url: (url, body))["products"][0]

    assert run("Trash pump; model ZZ901 discontinued.")["lifecycle"] == "manufacturer_listed_discontinued"
    assert run("Trash pump; model ZZ902 discontinued.")["lifecycle"] == "unknown"
    assert run("Trash pump; model ZZ901 is not discontinued.")["lifecycle"] == "unknown"


def test_multiquip_fetch_allowlist_rejects_wrong_model_and_cross_origin_redirect():
    url = BASE + "ZZ901.htm"
    assert approved_url(url) and approved_url(INDEX)
    for rejected in (BASE + "ZZ902.htm", url + "?x=1", url.replace("https:", "http:"),
                     url.replace("www.multiquip.com", "www.multiquip.com@another.invalid"),
                     BASE + "../multiquip/ZZ901.htm"):
        assert not approved_url(rejected) or rejected == BASE + "ZZ902.htm"
        with pytest.raises(OSError):
            _Redirects().redirect_request(Request(url), None, 302, "", {}, rejected)

    assert discover("trash pump", start_model="ZZ901", fetch=lambda _: (
        BASE + "ZZ902.htm", _product("ZZ902"),
    ))["products"] == []
    with pytest.raises(ValueError):
        discover("trash pump", start_model="../ZZ901")
    with pytest.raises(ValueError):
        discover("trash pump", start_model="ZZ901", index_offset=1)


def test_an_entirely_conflicted_index_remains_visible_without_followups():
    def fetch(url):
        assert url == INDEX
        return url, b'<a href="/multiquip/NEW123.htm"><strong>OLD123</strong></a>'

    result = discover("trash pump", fetch=fetch)
    assert result["products"] == []
    assert result["pages_attempted"] == 1
    assert result["manufacturer_index"]["unverified_index_conflicts"][0]["label"] == "OLD123"
    assert result["skipped"][0]["reason"] == "Index model labels and links disagree."
