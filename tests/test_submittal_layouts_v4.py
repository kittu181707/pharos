import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def check(spec, offer, *, model=None, equipment_type="transformer"):
    result = core.check_submittal(CaseInput(
        equipment_type=equipment_type,
        offered_model=model,
        documents=[
            DocumentInput(role="spec", name="project.txt", text=f"Project equipment requirements\n{spec}"),
            DocumentInput(role="alternate", name="offer.txt", text=f"Submitted equipment data\n{offer}"),
        ],
    ), Store(":memory:"))
    return result, {row.field: row for row in result.requirements}


@pytest.mark.parametrize("offer", [
    "| Property | Guaranteed |\n| Basic impulse level (BIL), primary winding | 126 kV |\n| Z (%) | 7.15 |",
    "Property                     Guaranteed\nPrimary impulse withstand   126 kV\nImpedance (%Z)               7.15",
    "Primary basic impulse level: 126 kV\nZ: 7.15 percent",
    "| Primary impulse withstand | 126 kV |\n| Impedance at 90 C | 7.15 % |",
    "| Parameter | Units | Published value |\n| Primary BIL | kV | 126 |\n| Z | % | 7.15 |",
])
def test_property_layouts_preserve_ratings_and_native_citations(offer):
    result, rows = check("Primary BIL: 140 kV. Impedance: 7 percent, plus or minus 5 percent.", offer)
    assert rows["bil_kv"].verdict == "deviates"
    assert rows["bil_kv"].submittal_value == 126
    assert rows["impedance_pct"].verdict == "complies"
    assert rows["impedance_pct"].submittal_value == pytest.approx(7.15)
    assert all(row.submittal_evidence and all(e.verified for e in row.submittal_evidence)
               for row in (rows["bil_kv"], rows["impedance_pct"]))
    assert result.needs_human


def test_unit_in_selected_column_heading_and_table_note_are_tied_to_the_row():
    spec = "Primary impulse withstand: 110 kV."
    table = "| Item | Offered (kV) |\n| Primary BIL | 125 |"
    result, rows = check(spec, table + "\nFootnote 5: Production test procedure is available.")
    assert not result.needs_human
    assert rows["bil_kv"].submittal_value == 125
    _, rows = check(spec, table.replace("125", "125 [5]") + "\nFootnote 5: Value applies only to the optional winding.")
    row = rows["bil_kv"]
    assert row.verdict == "needs_review"
    assert any("only to the optional winding" in e.quote and e.verified for e in row.submittal_evidence)


def test_supplier_prose_marker_can_only_bind_to_a_supplier_note():
    spec = "Primary BIL: 110 kV.\nNote 4: Buyer drawing index."
    offer = "Primary BIL: 125 kV [4]."
    _, rows = check(spec, offer)
    assert rows["bil_kv"].verdict == "complies"
    _, rows = check(spec, offer + "\nNote 4: Available only with an optional bushing.")
    assert rows["bil_kv"].verdict == "needs_review"


def test_labelled_catalog_columns_select_only_the_offered_model():
    spec = "BIL: 110 kV. Impedance: 7% +/- 5%. Sound level: maximum 71 dB."
    offer = (
        "| Offered model | BIL kV | Z % | Sound dB | Finish |\n"
        "| MX-3 | 88 | 6.0 | 75 | Blue |\n"
        "\f"
        "| BIL (kV) | Offered model | Z (%) | Sound (dB) |\n"
        "| 110 | MX-9 | 7.15 | 69 |\n"
        "| 170 | MX-8 | 8.3 | 81 |\n"
        "Note: MX-8 sound level is 81 dB at the standard setting."
    )
    result, rows = check(spec, offer, model="MX-9")
    assert not result.needs_human
    for name, expected in {"bil_kv": 110, "impedance_pct": 7.15, "sound_level_dba": 69}.items():
        assert rows[name].submittal_value == expected
        evidence, = rows[name].submittal_evidence
        assert evidence.page == 2 and evidence.verified and "110 | MX-9 | 7.15 | 69" in evidence.quote
        assert "| 170 | MX-8 |" not in evidence.quote
    result, rows = check(spec, offer, model="MX-0")
    assert result.needs_human and rows["bil_kv"].submittal_value is None


def test_aligned_catalog_preserves_unrecognized_column_position():
    offer = "Model    Finish    BIL (kV)    Z (%)\nAX-20    Red       140         7.1\nAX-50    Grey      80          5.0"
    result, rows = check("BIL: 110 kV. Impedance: 7% +/- 5%.", offer, model="AX-20")
    assert not result.needs_human
    assert rows["bil_kv"].submittal_value == 140
    assert rows["impedance_pct"].submittal_value == 7.1


def test_model_columns_in_property_matrix_choose_only_the_named_column():
    spec = "BIL: 110 kV. Impedance: 7% +/- 5%."
    offer = "| Model | AX-20 | AX-50 |\n| BIL (kV) | 87 | 140 |\n| Impedance (%) | 5.0 | 7.1 |"
    result, rows = check(spec, offer, model="AX-50")
    assert not result.needs_human
    assert rows["bil_kv"].submittal_value == 140
    assert rows["impedance_pct"].submittal_value == 7.1
    result, rows = check(spec, offer)
    assert result.needs_human and rows["bil_kv"].submittal_value is None


@pytest.mark.parametrize("figures", ["125 percent insulation level", "insulation level: 125%"])
def test_insulation_level_is_a_separate_requirement_from_voltage_and_bil(figures):
    _, rows = check(f"Shielded MV cable. 20 kV class, {figures}, XLPE.",
                    "| Insulation level (%) | 115 |\n| Impulse withstand | 175 kV |",
                    equipment_type=None)
    row = rows["insulation_level_pct"]
    assert (row.requirement, row.submittal_value, row.verdict) == (125, 115, "deviates")
    assert row.requirement_evidence[0].verified and row.submittal_evidence[0].verified


def test_qualifiers_and_load_percentages_stay_in_their_own_clauses():
    result, rows = check(
        "Battery autonomy: 14 minutes at rated load. Input THDi not more than 6%.\n"
        "Efficiency: not less than 94.5% at 40 to 90% load.",
        "Autonomy ..... 17 min at rated load\nInput THDi ... 4 %\nEfficiency ... 95.5% (40-90% load)",
        equipment_type=None,
    )
    assert not result.needs_human
    assert (rows["autonomy_min"].requirement, rows["autonomy_min"].submittal_value) == (14, 17)
    assert rows["efficiency_pct"].requirement == 94.5
    assert rows["efficiency_pct"].submittal_value == 95.5


def test_sound_uses_equivalent_printed_distance_and_preserves_weighting():
    spec = "Sound pressure level: maximum 67 dBA at 16.4 ft (5 m)."
    offer = "Sound pressure level at 5 m: 73 dB(A)."
    _, rows = check(spec, offer)
    assert rows["sound_level_dba"].verdict == "deviates"
    _, rows = check(spec, offer.replace("5 m", "8 m"))
    assert rows["sound_level_dba"].verdict == "needs_review"
    _, rows = check(spec, offer.replace("73 dB(A)", "66 dB"))
    assert rows["sound_level_dba"].verdict == "needs_review"


@pytest.mark.parametrize(("spec", "offer"), [
    ("Taps: three 1.25 percent FCAN and one 1.25 percent FCBN.",
     "| Taps | 3 x 1.25% FCAN, 1 x 1.25% FCBN |"),
    ("3.1 Taps: three 1.25% above and one 1.25% below rated voltage, de-energized.",
     "| Off-circuit taps | +3 / -1 steps of 1.25% |"),
    ("Taps: three above and one below at 1.25%.",
     "Taps: 3 above, 1 below, 1.25% each."),
])
def test_tap_counts_directions_and_steps_bind(spec, offer):
    result, rows = check(spec, offer)
    assert not result.needs_human
    assert rows["tap_configuration"].submittal_value == {
        "above": 3, "above_step_pct": 1.25, "below": 1, "below_step_pct": 1.25,
    }


def test_required_de_energized_tap_mode_cannot_be_inferred():
    _, rows = check("Off-load taps: three 1.25% above and one 1.25% below.", "Taps: +3 / -1 steps of 1.25%.")
    assert rows["tap_configuration"].verdict == "needs_review"


def test_dual_unit_winding_rise_keeps_temperature_difference():
    result, rows = check("Average winding rise: 70 C (126 F).", "| Temp rise (avg winding) | 117 F |")
    assert not result.needs_human
    assert rows["temperature_rise_c"].submittal_value == pytest.approx(65)
    _, rows = check("Average winding rise: 70 C (126 F).", "Winding rise: 70 C (105 F).")
    assert rows["temperature_rise_c"].verdict != "complies"


def test_insufficient_evidence_stays_missing_when_other_ratings_match():
    result, rows = check("Frequency: 50 Hz. Secondary voltage: 415 V. BIL: 140 kV.",
                         "| BIL | 140 kV |\n| HV | 11000 V |")
    assert rows["bil_kv"].verdict == "complies"
    assert rows["frequency_hz"].verdict == rows["secondary_voltage_v"].verdict == "missing"
    assert result.needs_human


def test_grounded_wye_nameplate_pairs_use_line_to_line_values_and_printed_units():
    spec = "Transformer rating 630 kVA, 13.8GrdY/7.97 kV - 415Y/240 V."
    offer = "| kVA | 630 |\n| Voltage | 13800GrdY/7970 - 415Y/240 |"
    result, rows = check(spec, offer)
    assert not result.needs_human
    assert rows["primary_voltage_v"].submittal_value == 13800
    assert rows["secondary_voltage_v"].submittal_value == 415


def test_explicit_standard_reference_still_holds_a_matching_winding_rise():
    _, rows = check(
        "Temperature rise per UL 1561 (80 C above ambient).",
        "| Temperature rise | 80 C max |",
    )
    row = rows["temperature_rise_c"]
    assert (row.requirement, row.submittal_value, row.verdict) == (80, 80, "needs_review")
    assert "UL 1561" in row.basis


def test_ocr_page_cannot_supply_values_and_does_not_discredit_clean_pages():
    result, rows = check(
        "BIL: 140 kV, impedance 7%, temperature rise 70 C.",
        "| BIL | 140 kV |\f[OCR confidence: 24%]\nImpedance: 7%. Temperature rise: 70 C.",
    )
    assert result.needs_human and rows["bil_kv"].verdict == "complies"
    for field in ("impedance_pct", "temperature_rise_c"):
        assert rows[field].verdict == "unreadable"
        assert rows[field].searched["unreadable_pages"] == [2]


def test_placeholder_and_true_same_document_disagreement_have_distinct_verdicts():
    _, rows = check("BIL: 140 kV. Impedance: 7%.", "Primary BIL: 14# kV.\nImpedance: 7%.\nZ: 5%.")
    assert rows["bil_kv"].verdict == "unreadable"
    assert rows["impedance_pct"].verdict == "conflicting"
    assert len(rows["impedance_pct"].submittal_evidence) == 2


def test_spaced_dotted_leader_is_not_a_sentence_delimiter():
    result, rows = check("Impedance: 7.2%.", "Z% @ 95C . . . . 7.20")
    assert not result.needs_human
    assert rows["impedance_pct"].submittal_value == 7.2


def test_explicit_alternative_values_hold_on_the_same_clause():
    _, rows = check("Primary BIL: 140 kV. Winding rise: 70 C.",
                    "Primary BIL: 140 kV or 110 kV. Winding rise: 70 C or 90 C.")
    assert rows["bil_kv"].verdict == rows["temperature_rise_c"].verdict == "conflicting"


@pytest.mark.parametrize(("test_side", "test_voltage", "verdict"), [
    ("HV", 110, "conflicting"), ("HV", 140, "complies"), ("LV", 110, "complies"),
])
def test_same_winding_impulse_test_disagreement_cites_both_pages(test_side, test_voltage, verdict):
    _, rows = check(
        "Primary impulse withstand: 140 kV.",
        f"HV BIL: 140 kV.\fRoutine test results\nLightning impulse test, {test_side}: full wave {test_voltage} kV crest, passed.",
    )
    row = rows["bil_kv"]
    assert row.verdict == verdict
    if verdict == "conflicting":
        assert [(e.page, e.verified) for e in row.submittal_evidence] == [(1, True), (2, True)]


def test_test_voltage_alone_does_not_establish_nameplate_bil():
    result, rows = check("Primary BIL: 140 kV.",
                         "Test report\nLightning impulse test, HV: full wave 140 kV crest, passed.")
    assert result.needs_human and rows["bil_kv"].verdict == "needs_review"
    assert rows["bil_kv"].submittal_value is None


def test_different_rms_assembly_rating_is_deviation_and_equal_floor_complies():
    spec = "Short-circuit rating: not less than 85 kA RMS symmetrical."
    _, rows = check(spec, "| Short-circuit rating | 85 kA RMS |", equipment_type="switchgear")
    assert rows["short_circuit_ka"].verdict == "complies"
    _, rows = check(
        spec, "| Short-time withstand | 95 kA for 30 cycles |\nAssembly SCCR: 76 kA RMS.",
        equipment_type="switchgear",
    )
    assert rows["short_circuit_ka"].verdict == "deviates"
