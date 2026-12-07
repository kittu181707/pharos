import hashlib
import json
from urllib.error import URLError

import pytest

from pharos.public_catalog import _model, _Redirects, _url, discover


def page(model, name, *, offers=None, links=(), extra=()):
    records = [{"@type": "Product", "sku": model, "name": name, "brand": {"name": "Fixture Brand"}, "offers": offers}, *extra]
    return ('<script type="application/ld+json">' + json.dumps(records) + "</script>"
            + "".join(f'<a href="{href}">related</a>' for href in links)).encode()


def offer(model, status, **fields):
    return {"@type": "Offer", "url": _url(model), "availability": "https://schema.org/" + status, **fields}


def test_discovers_unseen_exact_model_and_only_reports_source_claims():
    first = page("TRANS-1", "Dry type transformer", offers=offer("TRANS-1", "Discontinued"),
                 links=("/us/en/product/TRANS-2/current-model/", "https://other.example/us/en/product/FAKE/",
                        "/us/en/product/download-pdf/TRANS-1?filename=data.pdf"))
    second = page("TRANS-2", "Dry type transformer", offers=offer("TRANS-2", "InStock", price="12.34", priceCurrency="USD"))
    fixtures = {"TRANS-1": first, "TRANS-2": second}
    seen = []

    def fetch(url):
        seen.append(_model(url))
        return url, fixtures[_model(url)]

    report = discover("dry-type transformer", start_model="TRANS-1", fetch=fetch)
    assert seen == ["TRANS-1", "TRANS-2"]
    a, b = report["products"]
    assert a["availability"] == "listed_discontinued"
    assert a["price"] is None
    assert a["source_sha256"] == hashlib.sha256(first).hexdigest()
    assert a["retrieved_at"].endswith("+00:00")
    assert a["engineering_status"] == "not_evaluated" and a["document_revision"] is None
    assert a["datasheet_links"][0].endswith("/TRANS-1?filename=data.pdf")
    assert b["price"] == {"amount": "12.34", "currency": "USD", "kind": "manufacturer_listed_price"}


@pytest.mark.parametrize("record", [
    page("WRONG", "Distribution transformer"),
    page("TRANS-1", "Travel accessories"),
    page("TRANS-1", "Dry transformer", extra=({"@type": "Product", "sku": "TRANS-1", "name": "Conflict"},)),
])
def test_rejects_unsupported_or_ambiguous_records(record):
    report = discover("transformer", start_model="TRANS-1", fetch=lambda url: (url, record))
    assert not report["products"] and len(report["skipped"]) == 1


def test_unverified_offer_and_availability_are_unknown():
    body = page("TRANS-1", "Distribution transformer", offers=offer("TRANS-2", "InStock", price=10, priceCurrency="USD"))
    report = discover("transformer", start_model="TRANS-1", fetch=lambda url: (url, body))
    result = report["products"][0]
    assert result["availability"] == "unknown" and result["price"] is None


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-0.01", "1e99999999"])
def test_noncommercial_numbers_are_not_prices(price):
    data = page("TRANS-1", "Transformer", offers=offer("TRANS-1", "InStock", price=price, priceCurrency="USD"))
    assert discover("transformers", start_model="TRANS-1", fetch=lambda url: (url, data))["products"][0]["price"] is None


def test_repeated_links_are_deduplicated_and_attempts_bounded():
    data = page("TRANS-1", "Transformer", links=tuple(_url(f"TRANS-{n}") for n in [1, 2, 2, 3, 4]))
    record = discover("transformer", start_model="TRANS-1", max_pages=2,
                      fetch=lambda url: (url, data if _model(url) == "TRANS-1" else page("TRANS-2", "Transformer")))
    assert record["pages_attempted"] == 2 and len(record["products"]) == 2


def test_redirects_are_rejected_before_contact_and_failures_stay_visible():
    handler = _Redirects()
    from urllib.request import Request

    for target in (_url("WRONG"), "https://other.example/a", "http://www.se.com/us/en/product/TRANS-1/"):
        with pytest.raises(URLError):
            handler.redirect_request(Request(_url("TRANS-1")), None, 302, "", {}, target)

    def unreachable(_):
        raise TimeoutError

    report = discover("transformer", start_model="TRANS-1", fetch=unreachable)
    assert not report["products"]
    assert report["skipped"] == [{"source_url": _url("TRANS-1"), "reason": "TimeoutError"}]


def test_public_catalogue_index_finds_models_not_present_in_any_seed():
    from pharos.public_catalog import INDEXES

    index = INDEXES["transformer"]
    index_html = (
        f'<a href="{_url("BRAND-123").rstrip("/")}">BRAND-123</a>'
        f'<a href="{_url("BRAND-456")}"><b>BRAND-456</b></a>'
        f'<a href="{_url("DESC-1")}">Accessories</a>'
        '<a href="https://other.example/us/en/product/WRONG-9/">WRONG-9</a>'
    ).encode()
    pages = {index: index_html, _url("BRAND-123"): page("BRAND-123", "Transformer")}

    report = discover("transformer", max_pages=1, fetch=lambda url: (url, pages[url]))
    assert report["pages_attempted"] == 2
    assert report["manufacturer_index"]["discovered_model_ids"] == ["BRAND-123", "BRAND-456"]
    assert [p["model"] for p in report["products"]] == ["BRAND-123"]


def test_index_failure_uses_reported_fallback():
    from pharos.public_catalog import INDEXES, SEEDS

    def fetch(url):
        if url == INDEXES["transformer"]:
            raise TimeoutError
        return url, page(_model(url), "Transformer")

    report = discover("transformer", max_pages=1, fetch=fetch)
    assert report["manufacturer_index"] is None
    assert report["products"][0]["model"] == SEEDS["transformer"][0]
    assert "TimeoutError" in report["skipped"][0]["reason"]


def test_second_manufacturer_verifies_exact_configurator_identity_and_abstains_on_stock():
    model = "AB-D014"
    body = f"""
    <title>Cut Sheet {model}</title>
    <a href="https://configurator.rockwellautomation.com/#/configurator/{model}/summary">{model}</a>
    <table>
    <tr><td>Bulletin Number</td><td>Fixture AC Drive</td></tr>
    <tr><td>Voltage Class</td><td>480 V</td></tr>
    <tr><td>Output Current</td><td>16 A</td></tr>
    <tr><td>Output Current</td><td>24 A</td></tr>
    </table>""".encode()
    report = discover("vfd", publisher="rockwell", start_model=model, fetch=lambda url: (url, body))
    assert report["publisher"] == "Rockwell Automation"
    item, = report["products"]
    assert item["evidence"]["fields"] == {"Voltage Class": "480 V"}
    assert item["availability"] == "unknown" and item["price"] is None
    mismatch = discover("vfd", publisher="rockwell", start_model="DIFFERENT", fetch=lambda url: (url, body))
    assert not mismatch["products"] and len(mismatch["skipped"]) == 1


def test_index_windows_report_chosen_model_slice_and_never_fall_back_with_offset():
    from pharos.public_catalog import INDEXES

    index = INDEXES["transformer"]
    index_data = "".join(f'<a href="{_url(s)}">{s}</a>' for s in ("FIRST", "SECOND")).encode()
    sources = {index: index_data, _url("SECOND"): page("SECOND", "Transformer")}
    r = discover("transformer", max_pages=1, index_offset=1, fetch=lambda url: (url, sources[url]))
    assert [p["model"] for p in r["products"]] == ["SECOND"]
    assert r["manufacturer_index"]["window"] == {"offset": 1, "limit": 1, "model_count": 1}

    def down(_):
        raise TimeoutError

    r = discover("transformer", max_pages=1, index_offset=1, fetch=down)
    assert r["pages_attempted"] == 1 and not r["products"]


@pytest.mark.parametrize(("category", "title"), [
    ("uninterruptible power supply", "Fixture Smart-UPS"),
    ("motor starters", "Fixture Manual Starter and Protector"),
])
def test_live_category_adapters_filter_product_names(category, title):
    model = "FIX-001"
    target = f"https://www.se.com/us/en/product/{model}/safe-slug%2Bok/"
    r = discover(category, start_model=model, fetch=lambda _: (target, page(model, title)))
    assert r["products"][0]["model"] == model
    assert _model(target.replace("%2B", "%2F")) is None


def test_only_labeled_manufacturer_replacement_section_provides_successor_lead():
    source = page("OLD-1", "Transformer", offers=offer("OLD-1", "Discontinued"), links=(_url("RELATED"),))
    source += b"""
    <section class="substitutions"><h2>Recommended <span>replacement(s)</span></h2>
    <section><a href="/us/en/product/NEW-1/replacement/">NEW-1</a></section>
    </section>
    <section class="substitutions"><h2>Accessories</h2><a href="/us/en/product/ACC-1/">ACC-1</a></section>
    """
    r = discover("transformer", start_model="OLD-1", max_pages=1, fetch=lambda url: (url, source))
    assert r["products"][0]["manufacturer_recommended_replacements"] == [
        {"model": "NEW-1", "source_url": "https://www.se.com/us/en/product/NEW-1/replacement/"}
    ]


def test_source_archive_preserves_exact_bytes_and_detects_corruption(tmp_path):
    from pharos.public_catalog import _archive_fetch

    data = page("TEST-1", "Transformer")
    fetch = _archive_fetch(tmp_path, lambda url: (url, data))
    u = _url("TEST-1")
    before = discover("transformer", start_model="TEST-1", fetch=fetch)
    sha = before["products"][0]["source_sha256"]
    stored = tmp_path / f"{sha}.source"
    assert stored.read_bytes() == data
    assert discover("transformer", start_model="TEST-1", fetch=fetch)["products"]
    stored.write_bytes(b"modified")
    after = discover("transformer", start_model="TEST-1", fetch=fetch)
    assert after["products"] == [] and len(after["skipped"]) == 1
    assert stored.read_bytes() == b"modified"


def test_local_screening_preserves_source_claims_and_requires_exact_model(tmp_path):
    from pharos.public_catalog import screen_listings

    spec = tmp_path / "spec.txt"
    spec.write_text("Transformer\nRated power: 75 kVA (exact)\n", encoding="utf-8")
    sheet = tmp_path / "sheet.txt"
    sheet.write_text("Transformer\nModel: TR-75\nRated power: 75 kVA\n", encoding="utf-8")
    report = {"products": [
        {"model": "TR-75", "availability": "unknown", "engineering_status": "not_evaluated"},
        {"model": "TR75", "availability": "listed_in_stock", "engineering_status": "not_evaluated"},
    ]}
    a, b = screen_listings(report, spec, [sheet])["products"]
    assert a["engineering_status"] == "supported"
    assert a["engineering_evidence"]["source_kind"] == "operator_supplied_model_datasheet"
    assert a["availability"] == "unknown"
    assert b["engineering_status"] == "needs_confirmation"
    assert "exact model" in b["engineering_reason"]


def test_local_screening_does_not_choose_between_duplicate_exact_models(tmp_path):
    from pharos.public_catalog import screen_listings

    spec = tmp_path / "spec.txt"
    spec.write_text("Transformer\nRated power: 75 kVA (exact)\n", encoding="utf-8")
    sheets = [tmp_path / "one.txt", tmp_path / "two.txt"]
    for p, value in zip(sheets, (75, 50)):
        p.write_text(f"Transformer\nModel: TR-75\nRated power: {value} kVA\n", encoding="utf-8")
    product, = screen_listings({"products": [{"model": "TR-75"}]}, spec, sheets)["products"]
    assert product["engineering_status"] == "needs_confirmation"
    assert "Multiple" in product["engineering_reason"]


def test_catalogue_roster_hash_stays_stable_when_raw_page_metadata_changes():
    from pharos.public_catalog import INDEXES

    index = INDEXES["transformer"]
    link = f'<a href="{_url("TR-75")}">TR-75</a>'.encode()
    def report(extra):
        def fetch(url):
            if url == index:
                return url, extra + link
            return url, page("TR-75", "Transformer")
        return discover("transformer", max_pages=1, fetch=fetch)["manufacturer_index"]

    x, y = report(b"<!-- date A -->"), report(b"<!-- date B -->")
    assert x["source_sha256"] != y["source_sha256"]
    assert x["ordered_roster_sha256"] == y["ordered_roster_sha256"]


def test_index_entry_redirecting_to_generic_catalogue_is_not_verified():
    from pharos.public_catalog import _CatalogueRedirectError

    def fetch(_):
        raise _CatalogueRedirectError("redirected")

    r = discover("transformer", start_model="TR-75", fetch=fetch)
    assert not r["products"]
    assert "redirected away" in r["skipped"][0]["reason"]
