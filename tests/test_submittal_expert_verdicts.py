"""Expert-verdict classes for check_submittal: per-side BIL, impedance tolerance bands, supplier tables, temperature rise
qualifiers, cooling-class base ratings and clear clauses that merely mention another figure. Each class has affirmative
controls and true-ambiguity controls that must keep going to a person."""
import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def check(spec, offered, model=None):
    inp = CaseInput(documents=[
        DocumentInput(role="spec", name="spec.txt", text="Section 26 12 00 - Transformer schedule\n" + spec),
        DocumentInput(role="alternate", name="offer.txt", text="Vendor transformer data sheet\n" + offered),
    ], **({"offered_model": model} if model else {}))
    return {row.field: row for row in core.check_submittal(inp, Store(":memory:")).requirements}


def verdict(spec, offered, field):
    rows = check(spec, offered)
    assert not [f for f in rows if f.startswith("unassessed")], rows.keys()
    return rows[field].verdict


# 1. primary and secondary BIL are separate requirements
@pytest.mark.parametrize("spec", [
    "BIL: 95 kV primary, 30 kV secondary.",
    "Primary BIL: 95 kV\nSecondary BIL: 30 kV",
    "BIL: HV 95 kV, LV 30 kV.",
    "BIL (HV/LV): 95/30 kV.",
])
@pytest.mark.parametrize("offered,expected", [
    ("Primary BIL: 95 kV\nSecondary BIL: 30 kV", "complies"),
    ("HV BIL: 110 kV\nLV BIL: 45 kV", "complies"),
    ("BIL: 95 kV HV, 30 kV LV", "complies"),
    ("Primary BIL: 95 kV\nSecondary BIL: 20 kV", "deviates"),
    ("Primary BIL: 75 kV\nSecondary BIL: 30 kV", "deviates"),
])
def test_primary_and_secondary_bil_are_judged_per_side(spec, offered, expected):
    rows = check(spec, offered)
    row = rows["bil_kv"]
    assert row.verdict == expected
    assert row.requirement == {"primary": 95.0, "secondary": 30.0}
    assert any(e.verified for e in row.requirement_evidence) and any(e.verified for e in row.submittal_evidence)


def test_line_and_neutral_bil_are_separate_sides():
    spec = "BIL: 550 kV line, 110 kV neutral."
    assert verdict(spec, "Line BIL: 550 kV\nNeutral BIL: 110 kV", "bil_kv") == "complies"
    assert verdict(spec, "Line BIL: 550 kV\nNeutral BIL: 95 kV", "bil_kv") == "deviates"


def test_one_bad_side_is_a_deviation_even_when_the_other_side_is_unbound():
    assert verdict("BIL: 95 kV primary, 30 kV secondary.", "Primary BIL: 75 kV", "bil_kv") == "deviates"


@pytest.mark.parametrize("offered", [
    "BIL: 110 kV",                                        # a single unsided figure cannot be bound to either side
    "Primary BIL: 95 kV",                                 # the secondary side is not stated
    "Primary BIL: 95 kV\nPrimary BIL: 110 kV\nSecondary BIL: 30 kV",  # one side stated twice with different figures
    "BIL: 95 kV, 30 kV",
])
def test_bil_sides_that_cannot_be_bound_still_go_to_a_person(offered):
    assert verdict("BIL: 95 kV primary, 30 kV secondary.", offered, "bil_kv") in {"needs_review", "conflicting", "missing"}


def test_unsided_single_bil_control_is_unchanged():
    assert verdict("BIL: 95 kV minimum.", "BIL: 110 kV", "bil_kv") == "complies"
    assert verdict("BIL: 95 kV minimum.", "BIL: 75 kV", "bil_kv") == "deviates"


# 2. impedance with a tolerance
@pytest.mark.parametrize("offered,expected", [
    ("Impedance: 5.9%", "complies"),      # 5.75 +/- 7.5 % of the value = 5.32 to 6.18
    ("Impedance: 6.18%", "complies"),
    ("Impedance: 5.3%", "deviates"),
    ("Impedance: 6.5%", "deviates"),
])
def test_impedance_tolerance_is_a_share_of_the_value(offered, expected):
    rows = check("Percent impedance: 5.75% ±7.5%.", offered)
    row = rows["impedance_pct"]
    assert row.verdict == expected
    assert "5.32" in row.basis and "6.18" in row.basis
    assert row.requirement_evidence and row.submittal_evidence


@pytest.mark.parametrize("offered,expected", [
    ("Impedance: 6.1%", "complies"),      # 5.75 +/- 0.5 points = 5.25 to 6.25
    ("Impedance: 5.3%", "complies"),
    ("Impedance: 6.4%", "deviates"),
    ("Impedance: 5.1%", "deviates"),
])
def test_impedance_tolerance_in_percentage_points(offered, expected):
    row = check("Impedance: 5.75% ±0.5 percentage points.", offered)["impedance_pct"]
    assert row.verdict == expected and "percentage points" in row.basis


def test_impedance_without_a_tolerance_stays_exact_and_missing_offer_is_not_approved():
    assert verdict("Impedance: 5.75%", "Impedance: 5.9%", "impedance_pct") == "deviates"
    assert verdict("Percent impedance: 5.75% ±7.5%.", "Vendor transformer, 1500 kVA", "impedance_pct") == "missing"


# 3. values offered only inside a supplier table
SPEC_TABLE = "BIL: 95 kV minimum\nTemperature rise: 65 C maximum\nPercent impedance: 5.75%\nRating: 1500 kVA"


@pytest.mark.parametrize("table", [
    "| Parameter | Value |\n|---|---|\n| BIL | 110 kV |\n| Temperature rise | 55 C |\n| Impedance | 5.75 % |\n| Rating | 1500 kVA |",
    "| Parameter | Value |\n|---|---|\n| BIL (kV) | 110 |\n| Temperature rise (°C) | 55 |\n| Impedance (%) | 5.75 |\n| Rating (kVA) | 1500 |",
    "Parameter            Value\nBIL                  110 kV\nTemperature rise     55 C\nImpedance            5.75 %\nRating               1500 kVA",
    "| Item | Required | Offered |\n|---|---|---|\n| BIL (kV) | 95 | 110 |\n| Temperature rise (C) | 65 | 55 |\n"
    "| Impedance (%) | 5.75 | 5.75 |\n| kVA | 1500 | 1500 |",
])
def test_values_in_a_supplier_table_are_bound_and_judged(table):
    rows = check(SPEC_TABLE, table)
    assert {f: rows[f].verdict for f in ("bil_kv", "temperature_rise_c", "impedance_pct", "rated_kva")} == {
        "bil_kv": "complies", "temperature_rise_c": "complies", "impedance_pct": "complies", "rated_kva": "complies"}
    assert rows["bil_kv"].submittal_value == 110
    assert all(e.verified for e in rows["bil_kv"].submittal_evidence)


def test_supplier_table_deviation_is_reported():
    table = "| Parameter | Value |\n|---|---|\n| BIL | 75 kV |\n| Temperature rise | 80 C |"
    rows = check("BIL: 95 kV minimum\nTemperature rise: 65 C maximum", table)
    assert rows["bil_kv"].verdict == "deviates" and rows["temperature_rise_c"].verdict == "deviates"


def test_header_banded_table_binds_each_side():
    table = "| | Winding side | |\n| Parameter | HV | LV |\n|---|---|---|\n| BIL (kV) | 95 | 30 |"
    spec = "BIL: 95 kV primary, 30 kV secondary."
    assert verdict(spec, table, "bil_kv") == "complies"
    assert verdict(spec, table.replace("| 30 |", "| 20 |"), "bil_kv") == "deviates"


@pytest.mark.parametrize("table", [
    # two value columns and neither says which is the supplier's
    "| Parameter | Standard | Typical |\n|---|---|---|\n| BIL (kV) | 110 | 125 |",
    # the offered cell is blank
    "| Parameter | Value |\n|---|---|\n| BIL (kV) | |",
])
def test_supplier_table_without_a_bindable_value_is_not_approved(table):
    assert verdict("BIL: 95 kV minimum", table, "bil_kv") in {"missing", "needs_review", "conflicting"}


# 4. temperature rise qualifiers
@pytest.mark.parametrize("spec", [
    "Average winding rise 65 C.",
    "Average winding temperature rise: 65 C.",
    "Temperature rise: 65 C rise over 30 C ambient.",
    "Winding rise of 65 °C over a 30 °C ambient.",
])
@pytest.mark.parametrize("offered,expected", [
    ("Average winding rise: 55 C", "complies"),
    ("Temperature rise: 65 C", "complies"),
    ("Temperature rise: 55/65 C", "complies"),
    ("Temperature rise: 80 C", "deviates"),
])
def test_temperature_rise_qualifiers_compare_on_the_matching_basis(spec, offered, expected):
    row = check(spec, offered)["temperature_rise_c"]
    assert (row.requirement, row.verdict) == (65, expected)


def test_dual_rating_is_read_at_its_base_rise():
    assert verdict("Temperature rise: 55/65 C rise.", "Temperature rise: 55 C", "temperature_rise_c") == "complies"
    assert verdict("Temperature rise: 55/65 C rise.", "Temperature rise: 65 C", "temperature_rise_c") == "deviates"


def test_rise_over_a_different_ambient_and_other_bases_are_not_compared():
    assert verdict("Temperature rise: 65 C rise over 30 C ambient.", "Temperature rise: 65 C rise over 40 C ambient.",
                   "temperature_rise_c") == "needs_review"
    # a hot-spot rise is another quantity: it neither complies with nor deviates from an average winding limit
    assert verdict("Average winding rise: 65 C.", "Hot-spot winding temperature rise: 80 C",
                   "temperature_rise_c") in {"missing", "conflicting", "needs_review"}
    assert verdict("Average winding rise: 65 C.", "Temperature rise: 55 C or 65 C depending on fans",
                   "temperature_rise_c") != "complies"


def test_average_rise_is_used_when_the_supplier_also_states_a_hot_spot_rise():
    assert verdict("Average winding rise: 65 C.", "Average winding rise: 60 C\nHot-spot winding temperature rise: 80 C",
                   "temperature_rise_c") == "complies"


# 5. cooling classes: the base (self-cooled) rating is compared
@pytest.mark.parametrize("spec", [
    "Rating: 1500 kVA ONAN / 2000 kVA ONAF.",
    "Rating: 1500/2000 kVA ONAN/ONAF.",
    "Rating: 2000 kVA ONAF / 1500 kVA ONAN.",
    "Rating: 1500 kVA OA / 2000 kVA FA.",
    "Rating: 1500 kVA KNAN / 2000 kVA KNAF.",
    "Rating: 1500 kVA AA / 2000 kVA FA.",
])
@pytest.mark.parametrize("offered,expected", [
    ("Rating: 1500 kVA ONAN / 2000 kVA ONAF", "complies"),
    ("Rating: 2000 kVA ONAF / 1500 kVA ONAN", "complies"),
    ("Rating: 1500/2000 kVA ONAN/ONAF", "complies"),
    ("Rating: 1500 kVA OA / 2000 kVA FA", "complies"),
    ("Rating: 1500 kVA KNAN / 2000 kVA KNAF", "complies"),
    ("Rating: 1500 kVA AA / 2000 kVA FA", "complies"),
    ("Rating: 1250 kVA ONAN / 2000 kVA ONAF", "deviates"),
    ("Rating: 1000 kVA OA / 2000 kVA FA", "deviates"),
])
def test_base_rating_is_compared_not_the_forced_rating(spec, offered, expected):
    row = check(spec, offered)["rated_kva"]
    assert row.requirement == 1500 and row.verdict == expected


def test_forced_only_offer_is_never_approved_against_a_base_rating():
    row = check("Rating: 1500 kVA ONAN / 2000 kVA ONAF.", "Rating: 2000 kVA ONAF only")["rated_kva"]
    assert row.verdict != "complies" and row.submittal_value is None


# 6. a clear labelled clause is not ambiguous because it also mentions another figure
@pytest.mark.parametrize("spec", [
    "BIL: 95 kV for 13.8 kV system voltage.",
    "BIL: 95 kV (13.8 kV class).",
    "Basic impulse level shall be 95 kV on the 13.8 kV winding.",
    "BIL: 95 kV at 1.2/50 us impulse.",
    "BIL: 95 kV minimum, tested per 13.8 kV system.",
])
def test_bil_clause_with_a_system_voltage_is_still_judged(spec):
    assert verdict(spec, "BIL: 110 kV (13.8 kV class)", "bil_kv") == "complies"
    assert verdict(spec, "BIL: 75 kV", "bil_kv") == "deviates"


def test_rise_and_impedance_clauses_naming_a_base_or_class_are_judged():
    assert verdict("Temperature rise: 65 C at rated 1500 kVA.", "Temperature rise: 55 C at 1500 kVA", "temperature_rise_c") == "complies"
    assert verdict("Temperature rise: 65 C average winding rise, 13.8 kV unit.", "Temperature rise: 80 C",
                   "temperature_rise_c") == "deviates"
    assert verdict("Impedance: 5.75% at 1500 kVA and 13.8 kV.", "Impedance: 5.75% on 1500 kVA base", "impedance_pct") == "complies"


def test_genuinely_conflicting_figures_in_one_clause_still_conflict():
    rows = check("BIL: 95 kV, 110 kV.", "BIL: 110 kV")
    assert rows["bil_kv"].verdict == "conflicting"
    rows = check("Temperature rise: 65 C or 80 C.", "Temperature rise: 55 C")
    assert rows["temperature_rise_c"].verdict == "conflicting"
