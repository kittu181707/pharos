from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

from pharos.bids import BidLevelRequest, level_bids


SAMPLE = Path(__file__).resolve().parents[1] / "samples/buyer/commercial-bids.json"
BASIS = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}
EVIDENCE = {"document": "test quote", "page": 2, "quote": "Price firm; freight included."}
TERMS = {"basis": BASIS, "basis_evidence": EVIDENCE, "pricing": "firm", "pricing_evidence": EVIDENCE}


def sample():
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


def check(raw):
    return level_bids(BidLevelRequest.model_validate(raw))


def test_bid_commercial_holds_never_rank_conditional_or_mismatched_terms():
    raw = sample()
    raw["required_basis"] = BASIS
    for bid in raw["bids"]:
        bid["terms"] = deepcopy(TERMS)
    raw["bids"][1]["terms"]["pricing"] = "conditional"
    raw["bids"][2]["terms"]["basis"]["tax"] = "included"
    assert raw["required_basis"] == BASIS
    result = check(raw)
    assert not result.comparable_vendors_by_price
    assert result.reviews[0].planning_total is None
    assert any("unconditional" in hold for hold in result.reviews[1].holds)
    assert any("does not match" in hold for hold in result.reviews[2].holds)


def test_fx_is_dated_planning_only_and_conflicts_abstain():
    raw = sample()
    bid = raw["bids"][1]
    bid["currency"] = "EUR"
    bid["subtotal_evidence"]["quote"] = bid["subtotal_evidence"]["quote"].replace("USD", "EUR")
    for row in bid["lines"]:
        row["evidence"]["quote"] = row["evidence"]["quote"].replace("USD", "EUR")
    when = raw["decision_as_of"]
    fx = {"from_currency": "EUR", "to_currency": "USD", "observed_on": when,
          "units_per_source_unit": "1.1", "source": "Published daily rate, row 3"}
    raw["fx_observations"] = [
        fx, {**fx, "observed_on": "1970-01-01", "units_per_source_unit": "1.8"},
    ]
    review = check(raw).reviews[1]
    assert review.converted_planning_subtotal.amount == Decimal(bid["quoted_subtotal"]) * Decimal("1.1")
    assert review.comparable_subtotal is None and any("currency basis" in hold for hold in review.holds)
    raw["fx_observations"].append({**fx, "units_per_source_unit": "1.2"})
    review = check(raw).reviews[1]
    assert review.converted_planning_subtotal is None and "conflict" in review.commercial_notes[0]


def test_dated_cash_flow_uses_exact_cents_and_does_not_invent_short_payment():
    raw = sample()
    raw["required_basis"] = BASIS
    bid = raw["bids"][1]
    bid["terms"] = deepcopy(TERMS)
    bid["terms"]["payments"] = [
        {"due_date": date, "percent": percent, "evidence": EVIDENCE}
        for date, percent in [("2027-01-01", "66.3333"), ("2026-12-20", "33.6667")]
    ]
    review = check(raw).reviews[1]
    assert sum(p.subtotal_share for p in review.payment_cash_flow) == Decimal(bid["quoted_subtotal"])
    assert str(review.payment_cash_flow[0].due_date) == "2026-12-20"
    bid["terms"]["payments"][0]["percent"] = "60"
    review = check(raw).reviews[1]
    assert review.payment_cash_flow == [] and any("100%" in note for note in review.commercial_notes)


def test_unit_price_reconciliation_and_large_bids():
    raw = sample()
    baseline = raw["bids"][1]
    baseline["lines"][0]["unit_price"] = "0.01"
    raw["bids"] = [{**deepcopy(baseline), "vendor": f"Sourced Bid {i:02d}"} for i in range(40)]
    result = check(raw)
    assert len(result.reviews) == 40 and not result.comparable_vendors_by_price
    assert all(any("unit price" in hold for hold in review.holds) for review in result.reviews)


def test_lifecycle_requires_common_usage_and_all_sourced_categories():
    raw = sample()
    raw.update(required_basis=BASIS, lifecycle_years=5, lifecycle_usage_basis="2,000 operating hours / year")
    bid = raw["bids"][1]
    bid["terms"] = deepcopy(TERMS)
    bid["terms"]["lifecycle"] = {
        "usage_basis": "2,000 operating hours / year",
        **{category: {"amount": amount, "evidence": EVIDENCE} for category, amount in [
            ("annual_energy", "12.50"), ("annual_maintenance", "15.10"),
            ("annual_other_operation", "1.90"), ("end_of_life", "60.00"),
        ]},
    }
    report = check(raw)
    review = report.reviews[1]
    assert review.lifecycle_planning_total.cost == Decimal(bid["quoted_subtotal"]) + Decimal("207.50")
    assert report.reviews[2].lifecycle_planning_total is None
    rank = report.comparable_vendors_by_price
    bid["terms"]["lifecycle"]["usage_basis"] = "8,000 operating hours / year"
    report = check(raw)
    assert report.reviews[1].lifecycle_planning_total is None
    assert report.comparable_vendors_by_price == rank
