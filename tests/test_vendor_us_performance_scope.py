import pytest

from pharos.vendor_us import find_us_award_leads
from pharos.vendors import VendorDiscoveryRequest, discover_vendors
from test_vendors_us import APRIL, MAY, award, response

COUNTRY = "Place of Performance Country Code"


def _search(rows, state=None):
    return find_us_award_leads("5950", APRIL, MAY, 25, state, fetch=lambda _: response(rows))


def test_domestic_filter_requires_compatible_country_and_publisher_state_codes():
    rows = [
        {**award("FOREIGN", state="WA"), COUNTRY: "AUS"},
        {**award("UNKNOWN", state="WA"), COUNTRY: None},
        {**award("INVALID", state="WA"), COUNTRY: "United States"},
        award("US", state="WA"),
    ]
    report = _search(rows, "WA")
    assert [row["evidence"]["award_id"] for row in report["leads"]] == ["US"]
    assert report["withheld_count"] == 3


def test_unfiltered_awards_stay_historical_when_domestic_geography_is_unresolved():
    rows = [
        {**award("FOREIGN", state="WA"), COUNTRY: "AUS"},
        {**award("UNKNOWN", state="CT"), COUNTRY: None},
        award("UNRECOGNIZED", state="ZZ"),
    ]
    report = _search(rows)
    by_award = {row["evidence"]["award_id"]: row for row in report["leads"]}
    assert set(by_award) == {"FOREIGN", "UNKNOWN", "UNRECOGNIZED"}
    assert by_award["FOREIGN"]["reported_performance_country"] == "AUS"
    assert all(row["reported_performance_state"] is None for row in by_award.values())
    assert all(row["availability"] == "unknown" and row["current_capacity"] == "unknown" for row in by_award.values())


@pytest.mark.parametrize("state", ["ZZ", "AA", "AE", "AP", "ON"])
def test_invalid_and_military_mail_only_codes_are_not_performance_filters(state):
    def not_called(_):
        raise AssertionError("No publisher request should be made for an invalid filter.")

    with pytest.raises(ValueError, match="state|territory"):
        find_us_award_leads("5950", APRIL, MAY, 5, state, fetch=not_called)


def test_supported_territory_codes_require_corresponding_reported_country():
    rows = [
        {**award("RIGHT", state="PR"), COUNTRY: "PRI"},
        {**award("WRONG", state="PR"), COUNTRY: "GUM"},
    ]
    assert [row["evidence"]["award_id"] for row in _search(rows, "PR")["leads"]] == ["RIGHT"]


def test_discovery_wrap_does_not_promote_performance_jurisdiction_to_supplier_headquarters(monkeypatch):
    monkeypatch.setattr("pharos.vendor_us._fetch", lambda _: response([
        {**award("FOREIGN", state="WA"), COUNTRY: "AUS"},
        award("US", state="WA"),
    ]))
    result = discover_vendors(VendorDiscoveryRequest(
        category="transformers",
        public_us_awards={"from_date": APRIL, "to_date": MAY, "psc_code": "5950", "performance_state": "WA"},
    ))
    report = result.public_us_award_search
    assert result.candidates == []
    assert [row.evidence.award_id for row in report.leads] == ["US"]
    lead = report.leads[0]
    assert lead.source_status == "publisher_reported_historical_prime_contract"
    assert lead.reported_performance_state == "WA"
    assert lead.performance_location_status == "publisher_country_and_subdivision_agree"
    assert lead.supplier_location_verified is False
    assert lead.evidence.publisher_performance_subdivision_code == "WA"
    assert report.withheld_performance_location_count == 1
    assert lead.availability == lead.current_capacity == "unknown"


def test_provider_keeps_reported_geography_codes_separate_from_location_result():
    report = _search([{**award("FOREIGN", state="WA"), COUNTRY: "AUS"}])
    only, = report["leads"]
    assert only["performance_location_status"] == "us_subdivision_unestablished"
    assert only["supplier_location_verified"] is False
    assert only["evidence"]["publisher_performance_country_code"] == "AUS"
    assert only["evidence"]["publisher_performance_subdivision_code"] == "WA"
    assert _search([{**award("FOREIGN", state="WA"), COUNTRY: "AUS"}], "WA")[
        "withheld_performance_location_count"
    ] == 1
