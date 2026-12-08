"""General submittal/consequence classes: headings are not requirements, pipe-table model rows, illegible digits,
voltage basis, and spec + original citations for a baseline."""
import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def check(spec, offered, model=None, **extra):
    inp = CaseInput(documents=[
        DocumentInput(role="spec", name="spec.txt", text="Section 26 12 00 - Transformer schedule" + chr(10) + spec),
        DocumentInput(role="alternate", name="offer.txt", text="Vendor transformer data sheet" + chr(10) + offered),
    ], **({"offered_model": model} if model else {}), **extra)
    return {row.field: row for row in core.check_submittal(inp, Store(":memory:")).requirements}


# 1. headings are not specification evidence; positions and rise are assessed against the clause
def test_heading_with_topic_word_is_not_evidence_and_missing_taps_deviate():
    rows = check(
        "FOR BID | Pad Mount Taps Schedule\nPrimary taps: two 2.5% above and two 2.5% below nominal (4160 V).",
        "Vendor Q | Nameplate\nPrimary taps: +5%, +2.5%, 0%, -2.5%. No -5% position.",
    )
    row = rows["tap_configuration"]
    assert row.verdict == "deviates"
    assert [e.quote for e in row.requirement_evidence] == ["Primary taps: two 2.5% above and two 2.5% below nominal (4160 V)."]
    assert any("No -5% position" in e.quote for e in row.submittal_evidence)
    assert not any(f.startswith("unassessed:") for f in rows)


def test_complete_tap_list_complies():
    rows = check(
        "FOR BID | Pad Mount Taps Schedule\nPrimary taps: two 2.5% above and two 2.5% below nominal (4160 V).",
        "Vendor Q | Nameplate\nPrimary taps: +5%, +2.5%, 0%, -2.5%, -5%.",
    )
    assert rows["tap_configuration"].verdict == "complies"


def test_unsigned_tap_positions_are_not_guessed():
    rows = check("Taps: two 2.5% above and two 2.5% below nominal.", "Taps: 5%, 2.5%, 0%, 2.5%.")
    assert rows["tap_configuration"].verdict != "complies"


@pytest.mark.parametrize("offered,verdict", [("Winding temperature rise: 130 C.", "deviates"),
                                            ("Winding temperature rise: 65 C.", "complies")])
def test_temperature_rise_heading_ignored(offered, verdict):
    rows = check("Dry Type Temperature Rise Requirements\nWinding temperature rise: maximum 80 C.",
                 "Approval sheet\n" + offered)
    row = rows["temperature_rise_c"]
    assert (row.requirement, row.verdict) == (80, verdict)
    assert [e.quote for e in row.requirement_evidence] == ["Winding temperature rise: maximum 80 C."]


# 2. several models in a pipe table: the offered model's row only
TABLE = ("Catalog | Models\n| Model | Rating (kVA) | Primary voltage (V) |\n| --- | --- | --- |\n"
         "| ZX-75 | 750 | 4160 |\n| ZX-50 | 500 | 4160 |\n")


def test_pipe_table_binds_offered_model_row():
    rows = check("Transformer rating: minimum 750 kVA.", TABLE, model="ZX-50")
    row = rows["rated_kva"]
    assert (row.submittal_value, row.verdict) == (500, "deviates")
    assert any("ZX-50 | 500" in e.quote and e.verified for e in row.submittal_evidence)


def test_pipe_table_other_model_complies_and_unknown_model_withheld():
    assert check("Transformer rating: minimum 750 kVA.", TABLE, model="ZX-75")["rated_kva"].verdict == "complies"
    rows = check("Transformer rating: minimum 750 kVA.", TABLE, model="ZX-99")
    assert rows["rated_kva"].verdict != "complies" and rows["rated_kva"].submittal_value is None


# 3. illegible digits are unreadable, not a conflict and not a value
@pytest.mark.parametrize("figure", ["1?5 kV", "?50 kV", "15? kV"])
def test_uncertain_digit_is_unreadable(figure):
    rows = check("Primary BIL: minimum 150 kV.", f"Primary BIL: {figure} [fax smudged].")
    assert rows["bil_kv"].verdict == "unreadable" and rows["bil_kv"].submittal_value is None


def test_clear_digits_control():
    assert check("Primary BIL: minimum 150 kV.", "Primary BIL: 150 kV.")["bil_kv"].verdict == "complies"
    assert check("Primary BIL: minimum 150 kV.", "Primary BIL: 125 kV.")["bil_kv"].verdict == "deviates"


# 4. voltage basis
SPEC_LL = "Primary voltage: 12.47 kV line-to-line."


def test_line_to_neutral_on_stated_wye_converts():
    row = check(SPEC_LL, "Primary voltage: 7200 V line-to-neutral, grounded wye.")["primary_voltage_v"]
    assert row.verdict == "complies"
    assert row.submittal_value == pytest.approx(12470.6, abs=1)


def test_line_to_neutral_wrong_class_deviates():
    row = check(SPEC_LL, "Primary voltage: 7620 V line-to-neutral, grounded wye.")["primary_voltage_v"]
    assert row.verdict == "deviates" and row.submittal_value == pytest.approx(13198.2, abs=1)


@pytest.mark.parametrize("offered", ["Primary voltage: 7200 V line-to-neutral.", "Primary voltage: 7200 V."])
def test_basis_not_stated_stays_open(offered):
    row = check(SPEC_LL, offered)["primary_voltage_v"]
    assert row.verdict in {"needs_review", "deviates"}
    if "line-to-neutral" in offered:
        assert row.verdict == "needs_review"


def test_line_to_line_both_sides_unchanged():
    assert check(SPEC_LL, "Primary voltage: 12470 V line-to-line.")["primary_voltage_v"].verdict == "complies"
    assert check(SPEC_LL, "Primary voltage: 13200 V line-to-line.")["primary_voltage_v"].verdict == "deviates"


# 5. screen_consequences cites the buyer specification as well as the original equipment
def test_screen_cites_spec_and_original_baseline():
    inp = CaseInput(documents=[
        DocumentInput(role="spec", name="spec.txt", text="Section 26 12 00 - Transformer schedule" + chr(10) + "Transformer impedance: 5.75%."),
        DocumentInput(role="original", name="orig.txt", text="Installed transformer record" + chr(10) + "Impedance: 5.75%."),
        DocumentInput(role="alternate", name="alt.txt", text="Alternate transformer offer" + chr(10) + "Impedance: 4.00%."),
    ])
    finding = next(f for f in core.screen_consequences(inp, Store(":memory:")).findings if f.key == "electrical:impedance")
    assert finding.label == "needs_engineer"
    assert {e.document for e in finding.requirement_evidence} == {"spec.txt", "orig.txt"}
    assert [e.document for e in finding.supplier_evidence] == ["alt.txt"]


def test_screen_without_spec_cites_original_only():
    inp = CaseInput(documents=[
        DocumentInput(role="original", name="orig.txt", text="Installed transformer record" + chr(10) + "Impedance: 5.75%."),
        DocumentInput(role="alternate", name="alt.txt", text="Alternate transformer offer" + chr(10) + "Impedance: 4.00%."),
    ])
    finding = next(f for f in core.screen_consequences(inp, Store(":memory:")).findings if f.key == "electrical:impedance")
    assert {e.document for e in finding.requirement_evidence} == {"orig.txt"}
