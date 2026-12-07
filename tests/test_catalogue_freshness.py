from datetime import datetime, timedelta, timezone
import hashlib
import json
import subprocess
import sys

import pytest

from pharos.catalogue_freshness import review_catalogue_freshness
from pharos.public_catalog import _url, discover
from test_public_catalog import offer, page

NOW = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)
PRICE = {"amount": "12.34", "currency": "USD", "kind": "manufacturer_listed_price"}


def _report(retrieved_at=(NOW - timedelta(hours=1)).isoformat(), **offer_validity):
    return {
        "category": "transformer",
        "products": [{
            "model": "A33", "retrieved_at": retrieved_at, "source_sha256": "1" * 64,
            "availability": "listed_in_stock", "price": PRICE, "evidence": {"offer_validity": offer_validity},
        }],
    }


def _product(report, now=NOW, **options):
    return review_catalogue_freshness(report, as_of=now, **options)["products"][0]


def test_cutoff_is_exclusive_and_retains_historical_listing():
    retrieval = datetime(2026, 12, 6, 7, 30, tzinfo=timezone(timedelta(hours=-4, minutes=-30)))
    report = _report(retrieval.isoformat())
    fresh = _product(report, NOW - timedelta(microseconds=1))
    assert fresh["availability"] == "listed_in_stock" and fresh["price"] == PRICE
    stale = _product(report)
    assert stale["availability"] == "unknown" and stale["price"] is None
    assert stale["claim_freshness"]["retrieval_window_expires_at"] == NOW.isoformat()
    assert stale["claim_freshness"]["age_seconds"] == 86400
    assert stale["manufacturer_observation"]["availability"] == "listed_in_stock"
    assert stale["manufacturer_observation"]["price"] == PRICE
    assert stale["source_sha256"] == report["products"][0]["source_sha256"]


@pytest.mark.parametrize(("retrieval", "status"), [
    ("2026-12-07", "invalid_retrieval_timestamp"),
    ("2026-12-07T11:00:00", "invalid_retrieval_timestamp"),
    ("2026-12-07T11:00:00+02:60", "invalid_retrieval_timestamp"),
    (None, "invalid_retrieval_timestamp"),
    ("2026-12-07T12:00:01Z", "retrieved_after_review_time"),
])
def test_future_or_ambiguous_retrieval_never_establishes_a_present_claim(retrieval, status):
    observed = _product(_report(retrieval))
    assert observed["availability"] == "unknown" and observed["price"] is None
    assert observed["claim_freshness"]["retrieval_status"] == status
    assert observed["claim_freshness"]["warehouse_stock_verification"] == "not_verified"
    assert observed["claim_freshness"]["executable_offer_verification"] == "not_verified"


def test_shorter_explicit_price_cutoff_does_not_clear_availability():
    row = _product(_report(priceValidUntil="2026-12-07T07:00:00-05:00", validThrough="2026-12-07T12:01:00Z"))
    assert row["claim_freshness"]["price_status"] == "advertised_validity_expired"
    assert row["availability"] == "listed_in_stock" and row["price"] is None
    assert row["manufacturer_observation"]["offer_validity"]["priceValidUntil"].endswith("-05:00")


@pytest.mark.parametrize(("advertised", "status"), [
    ("2026-12-07", "advertised_validity_expired"),
    ("invalid", "invalid_advertised_validity"),
    (None, "invalid_advertised_validity"),
])
def test_explicit_offer_deadline_suppresses_availability_price_and_offer_derived_lifecycle(advertised, status):
    report = _report(validThrough=advertised)
    report["products"][0]["availability"] = "listed_discontinued"
    row = _product(report)
    assert row["claim_freshness"]["availability_status"] == status
    assert row["claim_freshness"]["price_status"] == status
    assert row["claim_freshness"]["lifecycle_status"] == status
    assert row["lifecycle"] == "unknown" and row["manufacturer_observation"]["lifecycle"].endswith("discontinued")


def test_re_review_never_renews_source_clock_or_widens_previous_window():
    source = _report()
    review = review_catalogue_freshness(source, max_claim_age_hours=1, as_of=NOW - timedelta(minutes=1))
    assert review["products"][0]["price"] == PRICE
    refreshed = review_catalogue_freshness(review, as_of=NOW)
    assert refreshed["claim_review"]["max_claim_age_hours"] == 1
    assert refreshed["products"][0]["price"] is None
    assert refreshed["products"][0]["retrieved_at"] == source["products"][0]["retrieved_at"]


def test_discovery_uses_exact_advertised_expiry_without_altering_archivable_bytes():
    body = page("A33", "Distribution transformer", offers=offer(
        "A33", "InStock", price="12.34", priceCurrency="USD", validThrough="2025-01-01",
    ))
    report = discover("transformer", start_model="A33", fetch=lambda url: (_url("A33"), body))
    row, = report["products"]
    assert row["availability"] == "unknown" and row["price"] is None
    assert row["manufacturer_observation"]["availability"] == "listed_in_stock"
    assert row["manufacturer_observation"]["price"] == PRICE
    assert row["source_sha256"] == hashlib.sha256(body).hexdigest()


def test_offline_cli_review_preserves_stale_claims_for_audit(tmp_path):
    report = _report("2020-01-01T00:00:00Z")
    source = tmp_path / "snapshot.json"
    source.write_text(json.dumps(report), encoding="utf-8")
    process = subprocess.run(
        [sys.executable, "-m", "pharos.public_catalog", "--review-report", str(source), "--max-claim-age-hours", "6"],
        check=True, capture_output=True, text=True,
    )
    result = json.loads(process.stdout)
    assert result["claim_review"]["max_claim_age_hours"] == 6
    item, = result["products"]
    assert item["availability"] == "unknown" and item["price"] is None
    assert item["manufacturer_observation"]["price"] == PRICE
    assert json.loads(source.read_text(encoding="utf-8")) == report
