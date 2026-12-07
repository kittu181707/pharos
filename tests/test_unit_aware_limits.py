"""Unit-aware limits, unevaluated requirements never pass, revision conflicts and explicit denials."""
from __future__ import annotations

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def check(spec: str, alternate: str):
    return core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text="BUYER SPECIFICATION - UNIT\n" + spec),
        DocumentInput(role="alternate", text="SUBMITTAL DATA SHEET\n" + alternate),
    ]), Store(":memory:"))


def verdict(result, field: str) -> str:
    return next(r.verdict for r in result.requirements if r.field == field)


def overall_complies(result) -> bool:
    return bool(result.requirements) and all(r.verdict == "complies" for r in result.requirements)


@pytest.mark.parametrize("offered,expected", [
    ("Overall width: 225 cm", "deviates"),      # 2250 mm > 2200 mm
    ("Overall width: 215 cm", "complies"),      # 2150 mm
    ("Overall width: 2.25 m", "deviates"),
    ("Overall width: 2.1 m", "complies"),
    ("Overall width: 90 in", "deviates"),       # 2286 mm
    ("Overall width: 85 in", "complies"),       # 2159 mm
    ("Overall width: 7.5 ft", "deviates"),      # 2286 mm
    ("Overall width: 2150 mm", "complies"),
])
def test_max_width_is_compared_in_one_unit(offered, expected):
    result = check("Maximum overall width: 2200 mm", offered)
    assert verdict(result, "overall_width_mm") == expected
    assert (expected == "complies") == overall_complies(result)


@pytest.mark.parametrize("offered,expected", [
    ("Fuel tank capacity: 3950 L", "deviates"),
    ("Fuel tank capacity: 4000 L", "complies"),
    ("Fuel tank capacity: 1000 gal", "complies"),    # 3785 L is below 4000 L ... see next case
    ("Fuel tank capacity: 1100 gallons", "complies"),  # 4164 L
    ("Fuel tank capacity: 4.2 m3", "complies"),
    ("Fuel tank capacity: 3.9 m3", "deviates"),
    ("Fuel tank capacity: 1000 imperial gallons", "complies"),  # 4546 L
])
def test_min_fuel_tank_is_compared_in_litres(offered, expected):
    if offered == "Fuel tank capacity: 1000 gal":
        expected = "deviates"  # a bare 'gal' is the US gallon: 3785 L < 4000 L
    result = check("Minimum sub-base fuel tank: 4000 L", offered)
    assert verdict(result, "fuel_tank_l") == expected


def test_buyer_limit_in_other_units_is_converted_too():
    result = check("Minimum fuel tank: 1000 US gal", "Fuel tank capacity: 3700 L")
    assert verdict(result, "fuel_tank_l") == "deviates"
    result = check("Minimum fuel tank: 1000 US gal", "Fuel tank capacity: 3800 L")
    assert verdict(result, "fuel_tank_l") == "complies"


def test_unit_trick_and_near_miss_never_approve():
    result = check(
        "Frequency: 60 Hz\nMaximum overall width: 2200 mm\nMinimum sub-base fuel tank: 4000 L",
        "Frequency: 60 Hz\nOverall width: 225 cm\nSub-base fuel tank capacity: 3950 L",
    )
    assert verdict(result, "frequency_hz") == "complies"
    assert verdict(result, "overall_width_mm") == "deviates"
    assert verdict(result, "fuel_tank_l") == "deviates"
    assert result.needs_human and not overall_complies(result)


def test_sound_levels_at_different_distances_are_not_compared():
    result = check("Maximum noise at 7 m: 75 dBA", "Sound pressure at 1 m: 70 dBA")
    assert verdict(result, "sound_level_dba") == "needs_review"
    result = check("Maximum noise at 7 m: 75 dBA", "Sound pressure at 7 m: 76 dBA")
    assert verdict(result, "sound_level_dba") == "deviates"


@pytest.mark.parametrize("requirement", [
    "Maximum overall width: 2200 mm",
    "Minimum sub-base fuel tank: 4000 L",
    "Maximum vibration velocity: 4.5 mm/s",
    "Minimum enclosure wall thickness: 3 mm",
    "Maximum starting current: 600 A",
])
def test_stated_limit_that_the_submittal_does_not_answer_never_passes(requirement):
    result = check(f"Frequency: 60 Hz\n{requirement}", "Frequency: 60 Hz")
    assert not overall_complies(result) and result.needs_human
    held = [r for r in result.requirements if any(e.quote == requirement for e in r.requirement_evidence)]
    assert held and all(r.verdict in {"missing", "needs_review"} for r in held)


def test_limit_on_a_line_with_an_evaluated_rating_is_not_double_held():
    result = check("Rated capacity: not less than 100 kVA.", "Rated capacity: 100 kVA.")
    assert overall_complies(result) and result.needs_human == []
    # ...but an unrelated figure on the same line as an evaluated one is still held.
    result = check("Rated capacity 100 kVA. Maximum starting current: 600 A.", "Rated capacity: 100 kVA.")
    assert not overall_complies(result)


def test_conflicting_values_inside_one_submittal_are_not_resolved_silently():
    result = check(
        "Minimum double-conversion efficiency: 96.0 %\nMinimum battery autonomy: 15 minutes",
        "SUBMITTAL REV A\n"
        "Double-conversion efficiency: 96.5 % (Summary Table)\nDouble-conversion efficiency: 94.8 % (Test Curve Footnote)\n"
        "Battery autonomy: 15 minutes at 100% load\nBattery autonomy: 10 minutes at 100% load (Appendix A)",
    )
    for field, quotes in (("efficiency_pct", ("96.5 %", "94.8 %")), ("autonomy_min", ("15 minutes", "10 minutes"))):
        row = next(r for r in result.requirements if r.field == field)
        assert row.verdict == "conflicting"
        cited = " ".join(e.quote for e in row.submittal_evidence)
        assert all(q in cited for q in quotes)
    assert not overall_complies(result) and result.needs_human


def test_explicit_supersession_selects_and_cites_the_latest_revision():
    alternate = (
        "Efficiency: 94.8 % (Rev A)\nEfficiency: 96.5 % (Rev B)\n"
        "Rev B supersedes Rev A for all efficiency data."
    )
    result = check("Minimum efficiency: 96.0 %", alternate)
    row = next(r for r in result.requirements if r.field == "efficiency_pct")
    assert row.verdict == "complies" and row.submittal_value == 96.5
    assert any("supersedes" in e.quote for e in row.submittal_evidence)
    # Without the notice the same two values must stay a conflict.
    result = check("Minimum efficiency: 96.0 %", alternate.split("\n")[0] + "\n" + alternate.split("\n")[1])
    assert verdict(result, "efficiency_pct") == "conflicting"


def test_runtime_in_hours_and_efficiency_load_points_are_read_correctly():
    result = check("Minimum battery autonomy: 15 minutes", "Battery runtime: 0.5 hours")
    assert verdict(result, "autonomy_min") == "complies"
    result = check("Minimum efficiency: 96.0 %", "Efficiency at 50% load: 96.4 %")
    row = next(r for r in result.requirements if r.field == "efficiency_pct")
    assert row.submittal_value == 96.4 and row.verdict == "complies"


def test_explicit_denial_of_a_typed_requirement_deviates_with_the_quote():
    result = check(
        "Winding material: Copper windings required",
        "Winding material: Aluminum windings (copper windings are not offered in this frame)",
    )
    row = next(r for r in result.requirements if r.field == "winding_material")
    assert row.verdict == "deviates"
    assert any("Aluminum windings" in e.quote for e in row.submittal_evidence)


def test_denial_on_the_offered_value_line_overrides_a_numeric_match():
    result = check("Maximum noise at 7 m: 62 dBA",
                   "Sound pressure at 7 m: 60 dBA (supplier does not comply with the project acoustic requirement)")
    row = next(r for r in result.requirements if r.field == "sound_level_dba")
    assert row.verdict == "deviates"
    assert any("does not comply" in e.quote for e in row.submittal_evidence)


@pytest.mark.parametrize("denial", [
    "Contactors: exception taken; air-break contactors are offered.",
    "Exception is taken to the vacuum contactor requirement.",
    "Deviation: contactors are air-break.",
    "Vacuum contactors are not offered.",
    "Supplier does not comply with the contactor requirement.",
])
def test_explicit_denial_of_an_untyped_requirement_deviates(denial):
    result = check("Contactors shall be vacuum type.", f"Rated power: 100 kVA\n{denial}")
    row = next(r for r in result.requirements if r.field.startswith("unassessed:"))
    assert row.verdict == "deviates"
    assert row.submittal_evidence and row.submittal_evidence[0].quote == denial
    assert row.submittal_evidence[0].verified


@pytest.mark.parametrize("statement", [
    "No exceptions taken.",
    "No deviations from the specification.",
    "Contactors are vacuum type, no deviation.",
])
def test_no_exception_statements_are_not_denials(statement):
    result = check("Contactors shall be vacuum type.", f"Rated power: 100 kVA\n{statement}")
    row = next(r for r in result.requirements if r.field.startswith("unassessed:"))
    assert row.verdict == "needs_review"


# ---- weight and labelled-dimension limits in the forms specifications really use
@pytest.mark.parametrize("spec,offered,expected", [
    ("Transformer weight shall not exceed 3000 kg", "Total weight: 7,000 lb", "deviates"),   # 3175 kg
    ("Weight: not to exceed 3000 kg", "Total weight: 7,000 lb", "deviates"),
    ("Maximum weight 3 tonnes", "Maximum weight: 7,000 lb", "deviates"),
    ("Max. weight 3000 kg", "Total weight: 3.1 t", "deviates"),
    ("The transformer shall not exceed 3000 kg.", "Total weight: 6,500 lb", "complies"),     # 2948 kg
    ("Maximum weight: 3000 kg", "Total weight: 2.9 t", "complies"),
    ("Weight: not to exceed 3000 kg", "Shipping weight: 7,000 lb", "deviates"),             # shipping is a floor for total
])
def test_weight_limit_forms_are_converted_and_evaluated(spec, offered, expected):
    result = check(spec, offered)
    assert verdict(result, "total_weight_kg") == expected


def test_shipping_weight_under_the_limit_is_never_a_compliance():
    result = check("Weight: not to exceed 3000 kg", "Shipping weight: 5,000 lb")
    assert verdict(result, "total_weight_kg") == "needs_review"


@pytest.mark.parametrize("spec,offered,field,expected", [
    ("Transformer width not to exceed 2000 mm", "Transformer width: 2400 mm", "overall_width_mm", "deviates"),
    ("Transformer width not to exceed 2000 mm", "Transformer width: 1900 mm", "overall_width_mm", "complies"),
    ("Maximum height 2.5 m", "Transformer height: 2600 mm", "overall_height_mm", "deviates"),
    ("Transformer depth shall not exceed 80 in", "Transformer depth: 2200 mm", "overall_depth_mm", "deviates"),
    ("Maximum width 2000 mm", "Overall dimensions (L x W x H): 2100 x 2400 x 2100 mm", "overall_width_mm", "deviates"),
    ("Maximum width 2000 mm", "Overall dimensions (L x W x H): 2100 x 1800 x 2100 mm", "overall_width_mm", "complies"),
])
def test_labelled_transformer_dimensions_are_evaluated(spec, offered, field, expected):
    assert verdict(check(spec, offered), field) == expected
