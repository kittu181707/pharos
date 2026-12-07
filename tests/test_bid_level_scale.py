"""The scale check runs the real leveler and verifies its oracle catches corruption."""
from eval.bid_level_scale import benchmark, compare, fixture
from pharos.bids import BidLevelRequest, level_bids


def test_mixed_quote_workload_reports_no_invariant_failures():
    report = benchmark(48, 36, 2)
    assert report["rows_per_matrix"] == 1728
    assert report["eligible_bids"] == 12 and report["held_bids"] == 36
    assert report["violations"] == [] and set(report["scenario_counts"].values()) == {4}


def test_order_does_not_change_the_comparable_set_and_oracle_catches_corruption():
    fixture_data, expected = fixture(36, 12)
    normal = level_bids(BidLevelRequest.model_validate(fixture_data))
    fixture_data["bids"].reverse()
    for bid in fixture_data["bids"]:
        bid["lines"].reverse()
    reordered = level_bids(BidLevelRequest.model_validate(fixture_data))
    assert compare(reordered, expected) == []
    assert reordered.comparable_vendors_by_price == normal.comparable_vendors_by_price
    reordered.comparable_vendors_by_price.append("Test Vendor 01")  # Foreign currency must stay held.
    assert any("Comparable subset" in failure for failure in compare(reordered, expected))
