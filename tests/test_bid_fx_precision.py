from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
import json
from pathlib import Path

from pydantic import ValidationError
import pytest

from pharos.bids import BidLevelRequest, level_bids


_SAMPLE = Path("samples/buyer/commercial-bids.json")


def request(subtotal, rate):
    raw = json.loads(_SAMPLE.read_text(encoding="utf-8"))
    raw["bids"][1].update(currency="EUR", quoted_subtotal=subtotal)
    raw["bids"][1]["subtotal_evidence"]["quote"] = f"Quoted subtotal: {Decimal(subtotal):f} EUR"
    for row in raw["bids"][1]["lines"]:
        row["evidence"]["quote"] = row["evidence"]["quote"].replace("USD", "EUR")
    raw["fx_observations"] = [
        {"from_currency": "EUR", "to_currency": "USD", "units_per_source_unit": rate,
         "observed_on": raw["decision_as_of"], "source": "Synthetic cents regression fixture"},
    ]
    return raw


def test_large_valid_decimal_rate_does_not_preround_a_near_tie():
    subtotal = "99999999999999.99"
    rate = "9876543210.5000000001"
    exact_cents = Fraction(subtotal) * Fraction(rate) * 100
    floor = exact_cents.numerator // exact_cents.denominator
    assert exact_cents - floor == Fraction(4_999_999_999, 10_000_000_000) and floor % 2 == 1

    result = level_bids(BidLevelRequest.model_validate(request(subtotal, rate)))
    bid = result.reviews[1]
    assert bid.converted_planning_subtotal.amount == Decimal("987654321049999901244567.89")
    assert bid.converted_planning_subtotal.observation.units_per_source_unit == Decimal(rate)
    assert bid.comparable_subtotal is None
    assert bid.bid.vendor not in result.comparable_vendors_by_price


@pytest.mark.parametrize(("rate", "expected"), [("1.005", "1.00"), ("1.015", "1.02"), ("1.25", "1.25")])
def test_half_even_and_ordinary_rates_keep_expected_planning_results(rate, expected):
    result = level_bids(BidLevelRequest.model_validate(request("1.00", rate)))
    assert result.reviews[1].converted_planning_subtotal.amount == Decimal(expected)


def test_zero_stays_zero_with_an_admitted_large_scale_representation():
    raw = request("0E+100", "1.25")
    review = level_bids(BidLevelRequest.model_validate(raw)).reviews[1]
    assert review.converted_planning_subtotal.amount == Decimal("0.00")


def test_exact_conversion_does_not_use_process_decimal_traps():
    parsed = BidLevelRequest.model_validate(request("99999999999999.99", "9876543210.5000000001"))
    with localcontext() as context:
        # High enough for ordinary component sums, but marks any rounded arithmetic.
        context.prec = 28
        context.traps[Inexact] = True
        result = level_bids(parsed)
    assert result.reviews[1].converted_planning_subtotal.amount == Decimal("987654321049999901244567.89")


@pytest.mark.parametrize(("subtotal", "rate"), [
    ("100000000000000.00", "1"), ("1000.00", "10000000000"), ("NaN", "1"), ("1000.00", "Infinity"), ("1000.00", "0"),
])
def test_out_of_range_or_nonfinite_terms_fail_request_validation(subtotal, rate):
    with pytest.raises(ValidationError):
        BidLevelRequest.model_validate(request(subtotal, rate))


def test_missing_correct_direction_and_latest_conflict_never_convert():
    raw = request("100.00", "1.25")
    observation = raw["fx_observations"][0]
    reverse = {**observation, "from_currency": "USD", "to_currency": "EUR", "units_per_source_unit": "0.8"}
    raw["fx_observations"] = [reverse, {**observation, "observed_on": "1970-01-01"}]
    review = level_bids(BidLevelRequest.model_validate(raw)).reviews[1]
    assert review.converted_planning_subtotal is None
    assert any("No current sourced conversion" in note for note in review.commercial_notes)
    raw["fx_observations"] = [observation, {**observation, "units_per_source_unit": "1.24", "source": "Conflicting fixture"}]
    review = level_bids(BidLevelRequest.model_validate(raw)).reviews[1]
    assert review.converted_planning_subtotal is None
    assert any("latest date conflict" in note for note in review.commercial_notes)
