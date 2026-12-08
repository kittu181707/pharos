"""Development-set regressions (v5): clean submittals resolve, true conflicts and deviations still hold.

Every input here is invented; none repeats a development case.
"""
from pharos import core
from pharos.ingest import parse_bytes
from pharos.schedule_sim import ScheduleSimulationRequest, simulate_schedule_risk
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def _run(fn, docs, **kw):
    return fn(CaseInput(documents=[DocumentInput(**d) for d in docs], **kw), Store(":memory:"))


def _check(spec, alt, **kw):
    res = _run(core.check_submittal, [{"role": "spec", "name": "spec", "text": spec},
                                      {"role": "alternate", "name": "sub", "text": alt}], **kw)
    return {r.field: r for r in res.requirements}


def _screen(alt, logistics="--- page 1 ---\nFreight elevator capacity: 2500 kg\nDoor opening: 2000 mm wide x 2400 mm high\n"
                           "Ceiling clearance: 3000 mm\nCooling capacity: 12 kW\n"):
    return _run(core.screen_consequences, [
        {"role": "spec", "name": "spec", "text": "--- page 1 ---\nTRANSFORMER\n1000 kVA dry-type. Impedance 5.75 percent.\n"},
        {"role": "original", "name": "orig", "text": "--- page 1 ---\nUnit A-1000\nWeight: 2100 kg\nImpedance: 5.75 %\n"},
        {"role": "alternate", "name": "alt", "text": alt},
        {"role": "logistics", "name": "log", "text": logistics}],
        project_facts={"elevator_capacity_kg": 2500, "door_width_mm": 2000, "door_height_mm": 2400,
                       "ceiling_clearance_mm": 3000, "cooling_capacity_kw": 12})


# ------------------------------------------------------------------ pages and citations
def test_page_markers_split_text_into_pages_and_citations_use_the_right_page():
    doc = parse_bytes("a.txt", b"--- page 1 ---\nAlpha line\n\n--- page 2 ---\nBeta line\n", "alternate")
    assert [(p.number, p.text.strip()) for p in doc.pages] == [(1, "Alpha line"), (2, "Beta line")]
    # markers that go backwards are not page numbers: the text stays one page
    odd = parse_bytes("a.txt", b"--- page 2 ---\nA\n--- page 1 ---\nB\n", "alternate")
    assert len(odd.pages) == 1


def test_each_row_cites_the_page_and_span_of_the_value_used():
    rows = _check("--- page 1 ---\nSECTION 26\nImpedance: 5.50 percent +/- 7.5 percent.\n\n--- page 2 ---\nSound level: 60 dB(A) maximum.\n",
                  "--- page 1 ---\nMAKER DATA SHEET MODEL Z-500\nParameter | Value\nPercent impedance | 5.60 %\n\n"
                  "--- page 2 ---\nAcoustic data\nSound level | 58 dB(A)\n")
    assert [e.page for e in rows["impedance_pct"].submittal_evidence] == [1]
    assert [e.page for e in rows["sound_level_dba"].submittal_evidence] == [2]
    assert "58 dB(A)" in rows["sound_level_dba"].submittal_evidence[0].quote


# ------------------------------------------------------------------ clean rows resolve
def test_clean_transformer_rows_resolve_without_review():
    spec = ("--- page 1 ---\n2.1 A. Rated capacity: 1000 kVA, 60 Hz.\nB. Basic impulse level (BIL): 95 kV minimum on the primary winding.\n"
            "C. Temperature rise: 115 degrees C maximum average winding rise, 220 degrees C insulation system.\n"
            "D. Taps: four 2.5 percent taps, two above and two below rated voltage, full capacity, de-energized.\n"
            "E. Efficiency: not less than 98.5 percent at 35 percent load.\nF. Sound level: 64 dB(A) maximum per NEMA ST 20.\n")
    alt = ("--- page 1 ---\nMaker data\nParameter | Value\nRating (AA) | 1000 kVA, 60 Hz\nBIL (primary) | 95 kV\n"
           "Average winding temperature rise | 115 C\nTaps | 2 x 2.5 % above and 2 x 2.5 % below nominal, de-energized\n"
           "Efficiency at 35 % load | 98.7 %\nSound level (NEMA ST 20) | 61 dB(A)\n")
    rows = _check(spec, alt)
    assert {r.verdict for r in rows.values()} == {"complies"}, {k: v.verdict for k, v in rows.items()}
    assert {"bil_kv", "tap_configuration", "temperature_rise_c", "efficiency_pct", "sound_level_dba"} <= set(rows)


def test_selection_table_sound_column_with_dba_unit_is_read():
    rows = _check("--- page 1 ---\nSound: 60 dB(A) maximum.\nImpedance: 5.75 % +/- 7.5 %.\n",
                  "--- page 1 ---\nModel | kVA | Z % | Sound dB(A)\nQ-500A | 500 | 5.70 | 58\nQ-500B | 500 | 5.80 | 63\n",
                  offered_model="Q-500B")
    assert rows["sound_level_dba"].submittal_value == 63.0 and rows["sound_level_dba"].verdict == "deviates"


def test_switchgear_assembly_lines_resolve_and_phase_counts_are_not_a_list():
    spec = ("--- page 1 ---\nRatings: Main bus 1600 A minimum, 480Y/277 V, 3-phase 4-wire.\n"
            "Main breaker: 1200 A, drawout, 100 percent rated.\nShort-circuit withstand rating: 50 kA minimum.\n")
    alt = ("--- page 1 ---\nParameter | Offered\nRated voltage | 480Y/277 V\nMain bus | 2000 A\n"
           "Main breaker | 1200 A drawout, 100 % rated\nShort-circuit rating | 65 kA at 480 V\n")
    rows = _check(spec, alt)
    assert {r.verdict for r in rows.values()} == {"complies"}, {k: v.verdict for k, v in rows.items()}
    assert rows["main_bus_a"].submittal_value == 2000.0


def test_ups_and_generator_lines_resolve():
    spec = ("--- page 1 ---\n2.1 Output: 250 kW, 480 V, 3-phase, 60 Hz.\n2.2 Audible noise: 70 dBA maximum at 1 m (3 ft).\n"
            "2.3 Fuel tank: 12 hours minimum at full load.\n2.4 Transient: voltage dip not exceeding 15 percent on step load.\n")
    alt = ("--- page 1 ---\nInput / output | 480 V / 480 V, 3-ph, 60 Hz\nRating | 250 kW\nAudible noise at 1 m | 66 dBA\n"
           "Fuel tank: 14 hours at 100 % load\nVoltage dip, full-load step: 11 %\n")
    rows = _check(spec, alt)
    assert rows["sound_level_dba"].verdict == "complies"
    assert rows["autonomy_min"].verdict == "complies" and rows["autonomy_min"].submittal_value == 840.0
    assert rows["voltage_dip_pct"].verdict == "complies"
    assert all(r.verdict != "missing" for r in rows.values())


# ------------------------------------------------------------------ controls: holds stay holds
def test_short_circuit_in_kaic_below_the_minimum_deviates():
    rows = _check("--- page 1 ---\nShort-circuit current rating: 42 kA minimum.\nEnclosure: NEMA 1.\n",
                  "--- page 1 ---\nShort-circuit rating: 30 kAIC at 480 V\nEnclosure: NEMA 1\n")
    assert rows["short_circuit_ka"].verdict == "deviates" and rows["short_circuit_ka"].submittal_value == 30.0


def test_same_document_short_circuit_conflict_is_conflicting_not_deviation():
    rows = _check("--- page 1 ---\nShort-circuit current rating: 50 kA minimum.\n",
                  "--- page 1 ---\nSwitchboard SB-9\nShort-circuit current rating: 50 kA\n\n"
                  "--- page 3 ---\nAssembly short-circuit rating: 35 kA at 480 V\n")
    row = rows["short_circuit_ka"]
    assert row.verdict == "conflicting"
    assert {e.page for e in row.submittal_evidence} == {1, 3}


def test_component_interrupting_rating_does_not_conflict_with_assembly_rating():
    rows = _check("--- page 1 ---\nShort-circuit current rating: 35 kA minimum.\n",
                  "--- page 1 ---\nBreaker items: main breaker 65 kA interrupting\n\n"
                  "--- page 2 ---\nAssembly short-circuit rating: 42 kA at 480 V\n")
    assert rows["short_circuit_ka"].verdict == "complies"


def test_standard_cited_by_the_buyer_without_the_supplier_still_needs_review():
    rows = _check("--- page 1 ---\nSound level: 64 dB(A) maximum per NEMA ST 20.\n",
                  "--- page 1 ---\nMAKER DATA SHEET MODEL Z-500\nParameter | Value\nSound level | 61 dB(A)\n")
    assert rows["sound_level_dba"].verdict == "needs_review"


def test_missing_value_stays_missing_and_deviation_stays_deviation():
    rows = _check("--- page 1 ---\nSound level: 60 dB(A) maximum.\nEfficiency: not less than 99.0 percent at 35 percent load.\n"
                  "BIL: 95 kV minimum.\n",
                  "--- page 1 ---\nEfficiency at 35 % load | 98.2 %\nBIL | 95 kV\n")
    assert rows["sound_level_dba"].verdict == "missing"
    assert rows["efficiency_pct"].verdict == "deviates"
    assert rows["bil_kv"].verdict == "complies"


def test_true_temperature_rise_conflict_is_not_hidden_by_the_insulation_class_rule():
    rows = _check("--- page 1 ---\nTemperature rise: 80 C maximum.\n",
                  "--- page 1 ---\nAverage winding rise: 80 C\nTemperature rise: 115 C\n")
    assert rows["temperature_rise_c"].verdict in {"conflicting", "needs_review", "deviates"}


# ------------------------------------------------------------------ screen_consequences
def test_unit_weight_above_the_elevator_limit_is_conclusive_with_excess():
    res = _screen("--- page 1 ---\nALTERNATE - Oakmont OT-1000\nWeight: 3100 kg\nDimensions (W x D x H): 1500 x 1200 x 2000 mm\n"
                  "Impedance: 5.75 %\nTotal losses at full load: 9 kW\n")
    assert res.disposition == "not_clear"
    heavy = next(f for f in res.findings if f.key == "weight:elevator")
    assert heavy.label == "conclusive" and heavy.computed["excess_kg"] == 600.0


def test_total_weight_that_may_ship_in_sections_is_not_called_conclusive():
    res = _screen("--- page 1 ---\nALTERNATE - Oakmont OT-1000\nWeight: 3100 kg\nThe unit is supplied in two modular sections.\n"
                  "Dimensions (W x D x H): 1500 x 1200 x 2000 mm\nImpedance: 5.75 %\nTotal losses at full load: 9 kW\n")
    heavy = next(f for f in res.findings if f.key == "weight:elevator")
    assert heavy.label == "not_stated" and res.disposition != "clear"


def test_clearly_fitting_single_piece_unit_clears_without_review():
    res = _screen("--- page 1 ---\nALTERNATE - Oakmont OT-1000\nWeight: 2200 kg\nDimensions (W x D x H): 1500 x 1200 x 2000 mm\n"
                  "Impedance: 5.75 %\nTotal losses at full load: 9 kW\n")
    assert res.disposition == "clear"


def test_unit_close_to_the_elevator_limit_does_not_clear():
    res = _screen("--- page 1 ---\nALTERNATE - Oakmont OT-1000\nWeight: 2480 kg\nDimensions (W x D x H): 1500 x 1200 x 2000 mm\n"
                  "Impedance: 5.75 %\nTotal losses at full load: 9 kW\n")
    assert res.disposition == "needs_review"


def test_clear_screen_does_not_hide_a_door_that_is_too_small():
    res = _screen("--- page 1 ---\nALTERNATE - Oakmont OT-1000\nWeight: 2200 kg\nDimensions (W x D x H): 2300 x 1200 x 2700 mm\n"
                  "Impedance: 5.75 %\nTotal losses at full load: 9 kW\n")
    assert res.disposition == "not_clear"


# ------------------------------------------------------------------ find_alternatives
def test_catalogue_sheet_with_unitless_winding_pair_and_no_frequency_is_supported():
    spec = ("--- page 1 ---\nDry-type, 750 kVA minimum, three-phase 60 Hz, 13.2 kV delta primary, 208Y/120 V secondary.\n"
            "Primary BIL: 95 kV minimum.\nImpedance: 5.75 % +/- 7.5 %.\nTemperature rise: 80 C maximum.\n")
    lib = ("--- page 1 ---\nKESTREL DRY-TYPE - MODEL KD-750\nRating 750 kVA, 13200 delta - 208Y/120\nBIL 95 kV\n"
           "Impedance 5.7 %\nTemperature rise 80 C\n")
    res = _run(core.find_alternatives, [{"role": "spec", "name": "spec", "text": spec},
                                        {"role": "library", "name": "cat", "text": lib}])
    assert [c.verdict for c in res.candidates] == ["supported"]
    assert any("frequency" in n for n in res.candidates[0].notes)


def test_catalogue_sheet_missing_a_measured_rating_is_not_supported():
    spec = ("--- page 1 ---\nDry-type, 750 kVA minimum, three-phase 60 Hz, 13.2 kV delta primary, 208Y/120 V secondary.\n"
            "Primary BIL: 95 kV minimum.\nImpedance: 5.75 % +/- 7.5 %.\nTemperature rise: 80 C maximum.\nSound level: 60 dB(A) maximum.\n")
    lib = ("--- page 1 ---\nKESTREL DRY-TYPE - MODEL KD-750\nRating 750 kVA, 13200 delta - 208Y/120\nBIL 95 kV\n"
           "Impedance 5.7 %\nTemperature rise 80 C\n")
    res = _run(core.find_alternatives, [{"role": "spec", "name": "spec", "text": spec},
                                        {"role": "library", "name": "cat", "text": lib}])
    assert res.candidates[0].verdict == "needs_confirmation"


# ------------------------------------------------------------------ simulate_schedule_risk
def _sim(deadline, quotes=True):
    tasks = [
        {"task_id": "A1", "name": "Make", "duration_weeks": 20, "source": "Quotes, page 2"},
        {"task_id": "A2", "name": "Ship", "duration_weeks": 5, "source": "Quotes, page 2", "predecessors": ["A1"]},
        {"task_id": "B1", "name": "Other", "duration_weeks": 12, "source": "Quotes, page 2"},
        {"task_id": "M", "name": "Ready", "duration_weeks": 0, "source": "Quotes, page 2", "predecessors": ["A2", "B1"], "is_milestone": True},
    ]
    if quotes:
        tasks[0]["source_quote"] = "A1 Make: 20 weeks"
    return simulate_schedule_risk(ScheduleSimulationRequest(
        tasks=tasks, n_simulations=50, seed=3, target_milestone_ids=["M"], deadline_week=deadline,
        deadline_source="Quotes, page 3", deadline_source_quote="Ready by week %s" % deadline if quotes else None))


def test_schedule_result_carries_supplied_quotes_and_float():
    res = _sim(31)
    assert res.float_weeks == 6.0 and res.prob_on_time == 1.0
    by = {e.subject: e for e in res.evidence}
    assert by["task A1"].quote == "A1 Make: 20 weeks" and (by["task A1"].document, by["task A1"].page) == ("Quotes", 2)
    assert by["deadline"].page == 3 and "week 31" in by["deadline"].quote


def test_late_schedule_has_negative_float_and_no_invented_quotes():
    res = _sim(20, quotes=False)
    assert res.float_weeks == -5.0 and res.prob_on_time == 0.0
    assert res.evidence == []
