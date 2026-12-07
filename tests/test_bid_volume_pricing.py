from copy import deepcopy
from decimal import Decimal

import pytest
from pydantic import ValidationError

from pharos.bids import BidLevelRequest, level_bids

POLICY = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}

def ev(text):
    return {"document": "synthetic Q-42", "page": 3, "quote": text}

def term(text):
    return {"basis": POLICY, "basis_evidence": ev("Base scope is freight included, tax excluded; duties not applicable"),
            "pricing": "firm", "pricing_evidence": ev(text)}

def example():
    item = {"id": "motors", "item": "drives", "quantity": "10", "unit": "each", "evidence": ev("10 drives")}
    first = {"id": "motors", "status": "included", "quantity": "10", "unit": "ea",
             "unit_price": "100.00", "extended_price": "950.00",
             "fixed_charge": {"amount": "50.00", "evidence": ev("One fixed commissioning charge of 50")},
             "volume_discount": {"basis": "all_units_in_this_line", "unit": "each", "evidence": ev("Discount applies to all drives in this line"),
                                 "thresholds": [{"minimum_quantity": "5", "unit_price": "95", "evidence": ev("5+: 95 per unit")},
                                                {"minimum_quantity": "10", "percentage_discount": "10",
                                                 "evidence": ev("10+: reduce variable price by 10%")}]},
             "evidence": ev("10 drives, base 100 each; quoted extended total 950")}
    second = {"id": "motors", "status": "included", "quantity": "10", "unit": "each",
              "extended_price": "925.00", "evidence": ev("10 drives; quoted lump sum 925")}
    def quote(vendor, subtotal, line):
        return {"vendor": vendor, "currency": "USD", "quoted_subtotal": subtotal,
                "subtotal_evidence": ev(f"Subtotal {subtotal}"),
                "valid_through": "2026-12-31", "validity_evidence": ev("Valid through Dec 31"),
                "terms": term(f"Firm {subtotal} total"), "lines": [line]}
    return {"requirements": [item], "currency": "USD", "decision_as_of": "2026-12-07", "required_basis": POLICY,
            "bids": [quote("Volume", "950.00", first), quote("Lump", "925.00", second)]}

def evaluate(raw):
    return level_bids(BidLevelRequest.model_validate(raw))

def test_exact_boundary_uses_highest_eligible_all_units_tier_and_does_not_discount_fixed_fee():
    result = evaluate(example())
    row = result.reviews[0].rows["motors"]
    audit = row.pricing_audit
    assert audit and audit.status == "reconciled"
    assert audit.fixed_charge == 50
    assert audit.volume_savings == 100
    assert audit.computed_extended_price == 950
    assert audit.selected_threshold.minimum_quantity == 10
    assert any("variable price by 10%" in evidence.quote for evidence in audit.evidence)
    assert result.comparable_vendors_by_price == ["Lump", "Volume"]

def test_lower_quantity_uses_sourced_replacement_unit_price():
    raw = example()
    raw["requirements"][0]["quantity"] = "8"
    volume, lump = raw["bids"]
    volume["lines"][0].update(quantity="8", extended_price="810")
    volume["quoted_subtotal"] = "810"
    lump["lines"][0]["quantity"] = "8"
    audit = evaluate(raw).reviews[0].rows["motors"].pricing_audit
    assert audit.status == "reconciled"
    assert audit.selected_threshold.unit_price == 95
    assert audit.computed_extended_price == 810

@pytest.mark.parametrize("mode", ["different_unit", "different_quantity", "ambiguous_basis", "missing_extension",
                                 "subtotal_match_but_wrong_discount", "surcharge", "conditional"])
def test_uncertain_or_mismatched_structures_never_enter_award(mode):
    raw = example()
    volume = raw["bids"][0]
    line = volume["lines"][0]
    if mode == "different_unit":
        line["volume_discount"]["unit"] = "ft"
    elif mode == "different_quantity":
        line["quantity"] = "12"
    elif mode == "ambiguous_basis":
        raw.pop("required_basis")
    elif mode == "missing_extension":
        line.pop("extended_price")
    elif mode == "subtotal_match_but_wrong_discount":
        line["extended_price"] = volume["quoted_subtotal"] = "900"
    elif mode == "surcharge":
        line["volume_discount"]["thresholds"] = [{"minimum_quantity": "1", "unit_price": "102", "evidence": ev("rate 102")}]
    else:
        volume["terms"]["pricing"] = "conditional"
    result = evaluate(raw)
    assert "Volume" not in result.comparable_vendors_by_price
    assert result.reviews[0].comparable_subtotal is None
    audit = result.reviews[0].rows["motors"].pricing_audit
    if mode in {"different_unit", "different_quantity", "missing_extension", "surcharge"}:
        assert audit.status == "needs_data" and audit.computed_extended_price is None
    if mode == "subtotal_match_but_wrong_discount":
        assert audit.status == "mismatch" and audit.computed_extended_price == 950

def test_duplicate_unsorted_or_ambiguous_tiers_are_invalid():
    raw = example()
    tiers = raw["bids"][0]["lines"][0]["volume_discount"]["thresholds"]
    variants = [
        list(reversed(tiers)),
        [tiers[0], {**tiers[1], "minimum_quantity": "5"}],
        [{**tiers[0], "percentage_discount": "20"}],
    ]
    for variant in variants:
        candidate = deepcopy(raw)
        candidate["bids"][0]["lines"][0]["volume_discount"]["thresholds"] = variant
        with pytest.raises(ValidationError):
            evaluate(candidate)

def test_fractional_quantity_cent_trace_reconciles_even_at_half_cent():
    raw = example()
    item = raw["requirements"][0]
    volume, lump = raw["bids"]
    item["quantity"] = lump["lines"][0]["quantity"] = "0.5"
    line = volume["lines"][0]
    line.update(quantity="0.5", unit_price="0.09", extended_price="50.04")
    volume["quoted_subtotal"] = "50.04"
    line["volume_discount"]["thresholds"] = [
        {"minimum_quantity": "0.25", "percentage_discount": "20", "evidence": ev("20% discount on all units")}
    ]
    audit = evaluate(raw).reviews[0].rows["motors"].pricing_audit
    assert audit.status == "reconciled"
    assert audit.computed_extended_price == Decimal("50.04")
    assert audit.gross_variable_price + audit.fixed_charge - audit.volume_savings == audit.computed_extended_price
