"""Provider-level replay against synthetic USAspending responses (no network)."""
import pytest

from pharos.vendor_us import find_us_award_leads
from test_vendors_us import APRIL, MAY, award, response


def _search(rows, state=None, limit=25):
    return find_us_award_leads("5950", APRIL, MAY, limit, state, fetch=lambda _: response(rows))


@pytest.mark.parametrize("state", [None, "WA", "CT"])
@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_locations_are_withheld_before_filtering(state, reverse):
    domestic, disputed = award("DUP", state="WA"), award("DUP", state="CT")
    rows = [disputed, domestic] if reverse else [domestic, disputed]
    report = _search(rows + [award("OTHER", state=state or "CA")], state)
    assert [lead["evidence"]["award_id"] for lead in report["leads"]] == ["OTHER"]
    assert report["withheld_count"] == 2
    assert report["withheld_performance_location_count"] == 0
    assert any("conflicting publisher rows" in detail for detail in report["limitations"])


@pytest.mark.parametrize("change", [
    {"Recipient Name": "Another firm"},
    {"Recipient UEI": "123456789ABC"},
    {"Award ID": "DIFFERENT"},
    {"Place of Performance Country Code": "AUS"},
    {"PSC": {"code": "5940", "description": "Different PSC"}},
    {"Start Date": "2026-03-19"},
    {"Start Date": "20260417"},
    {"Start Date": None},
])
def test_other_row_cannot_conflict_with_eligible_row_even_when_it_would_be_skipped(change):
    first = award("DUP")
    assert _search([first, {**first, **change}])["leads"] == []


@pytest.mark.parametrize("started", ["20260417", "2026-W16-5", "2026-04-17T00:00:00Z", "2026-02-30"])
def test_noncanonical_or_impossible_start_date_is_not_a_historical_effective_date(started):
    report = _search([award("DATE", started=started)])
    assert report["leads"] == [] and report["withheld_count"] == 1


def test_equivalent_repeats_emit_one_historical_lead_and_other_ids_remain_separate():
    original = award("DUP")
    copy = {**original, "PSC": {"description": "COILS AND TRANSFORMERS", "code": "5950"}, "unused": True}
    report = _search([original, copy, award("OTHER")])
    assert len(report["leads"]) == 2 and report["withheld_count"] == 1
    assert all(row["source_status"] == "publisher_reported_historical_prime_contract"
               and row["supplier_location_verified"] is False
               and row["availability"] == row["current_capacity"] == "unknown"
               for row in report["leads"])


def test_over_limit_rows_can_dispute_but_cannot_create_a_lead():
    first = award("DUP")
    report = _search([first, award("EXTRA"), {**first, "Recipient Name": "Another firm"}], limit=1)
    assert report["leads"] == [] and report["returned_count"] == report["withheld_count"] == 1
    assert report["more_pages"] is True


def test_vendor_discovery_preserves_conflict_explanation_without_creating_supplier(monkeypatch):
    from pharos.vendors import VendorDiscoveryRequest, discover_vendors

    original = award("DUP", state="WA")
    disputed = {**original, "Place of Performance State Code": "CT"}
    monkeypatch.setattr("pharos.vendor_us._fetch", lambda _: response([original, disputed]))
    result = discover_vendors(VendorDiscoveryRequest(
        category="transformers",
        public_us_awards={"from_date": APRIL, "to_date": MAY, "psc_code": "5950", "performance_state": "WA"},
    ))
    assert result.candidates == []
    report = result.public_us_award_search
    assert report.source_status == "queried" and report.leads == []
    assert report.withheld_count == 2 and report.withheld_performance_location_count == 0
    assert any("conflicting publisher rows" in detail for detail in report.limitations)
