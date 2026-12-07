"""check_submittal: no rating line is silently dropped, system voltage classes and kW/kVA are evaluated,
one document's own revisions are resolved (or held), and transformer weight / DOE / seismic statements evaluate."""
from __future__ import annotations

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def check(spec: str, alternate: str):
    return core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text=spec),
        DocumentInput(role="alternate", text=alternate),
    ]), Store(":memory:"))


def row(result, field: str):
    return next(r for r in result.requirements if r.field == field)


def verdict(result, field: str) -> str:
    return row(result, field).verdict


def overall_complies(result) -> bool:
    return bool(result.requirements) and all(r.verdict == "complies" for r in result.requirements) and not result.needs_human


GEN_SPEC = """SECTION 26 32 13 - ENGINE GENERATORS
Standby rating: 1500 kW
Voltage: 480Y/277 V, 60 Hz
Maximum overall width: 2200 mm
Maximum sound level: 75 dBA at 7 m
"""


def gen_sheet(standby="1500 kW", voltage="480Y/277 V, 60 Hz", width="2150 mm"):
    return f"""GENERATOR SET DATA SHEET - Model XG-1500
Manufacturer: Northgate Power
Standby rating: {standby}
Voltage: {voltage}
Overall width: {width}
Sound level: 72 dBA at 7 m
"""


def test_judge_generator_probe_is_not_approved():
    result = check(GEN_SPEC, gen_sheet(standby="1350 kW", voltage="208Y/120 V, 60 Hz", width="2100 mm"))
    assert verdict(result, "standby_kw") == "deviates"
    assert verdict(result, "system_voltage") == "deviates"
    assert not overall_complies(result)
    assert any("Standby rating" in item and "deviates" in item for item in result.needs_human)
    assert any("System voltage" in item for item in result.needs_human)


def test_matching_generator_complies_on_every_stated_rating():
    result = check(GEN_SPEC, gen_sheet())
    assert {r.field for r in result.requirements} >= {"standby_kw", "system_voltage", "frequency_hz", "overall_width_mm", "sound_level_dba"}
    assert overall_complies(result)


@pytest.mark.parametrize("required,offered,expected", [
    ("480Y/277 V", "480Y/277 V", "complies"),
    ("480Y/277 V", "208Y/120 V", "deviates"),
    ("480Y/277 V", "480 V", "needs_review"),   # a four-wire wye service was required; only the line-to-line value is named
    ("480 V", "480Y/277 V", "complies"),
    ("480 V", "600 V", "deviates"),
    ("4160 V", "4160 V", "complies"),
    ("4160 V", "4800 V", "deviates"),
    ("13.8 kV", "13800 V", "complies"),
    ("13.8 kV", "12.47 kV", "deviates"),
])
def test_system_voltage_classes(required, offered, expected):
    result = check(f"GENERATOR SPECIFICATION\nSystem voltage: {required}\n", f"GENERATOR DATA SHEET\nSystem voltage: {offered}\n")
    # a plain value is the rated voltage; a wye class keeps its own row so the line-to-neutral value is compared too
    voltage_rows = [r for r in result.requirements if r.field in {"system_voltage", "rated_voltage_kv"}]
    assert len(voltage_rows) == 1 and voltage_rows[0].verdict == expected
    assert (expected == "complies") == overall_complies(result)


def test_kva_is_never_compared_with_kw():
    result = check("GENERATOR SPECIFICATION\nStandby rating: 1500 kW\n", "GENERATOR DATA SHEET\nStandby rating: 1875 kVA\n")
    assert verdict(result, "standby_kw") == "missing"
    assert not overall_complies(result)
    result = check("GENERATOR SPECIFICATION\nStandby rating: 1875 kVA\n", "GENERATOR DATA SHEET\nStandby rating: 1500 kW\n")
    assert verdict(result, "rated_kva") == "missing"


def test_standby_and_prime_ratings_are_separate_requirements():
    result = check("GENERATOR SPECIFICATION\nStandby rating: 1500 kW\n",
                   "GENERATOR DATA SHEET\nPrime rating: 1500 kW\nStandby rating: 1650 kW\n")
    assert verdict(result, "standby_kw") == "complies"
    result = check("GENERATOR SPECIFICATION\nStandby rating: 1500 kW\n", "GENERATOR DATA SHEET\nPrime rating: 1500 kW\n")
    assert verdict(result, "standby_kw") == "missing"


def test_numeric_spec_lines_are_never_silently_dropped():
    spec = GEN_SPEC + "Voltage regulation: +/- 0.5 %\nStarting battery: 24 V DC, 1000 CCA\nOperating weight: 9500 kg\n"
    result = check(spec, gen_sheet())
    assert not overall_complies(result)
    held = [r for r in result.requirements if r.field.startswith("unassessed")]
    quotes = " ".join(e.quote for r in held for e in r.requirement_evidence)
    assert "Voltage regulation" in quotes
    assert any(r.field == "total_weight_kg" and r.verdict == "missing" for r in result.requirements)
    assert len(result.needs_human) >= 3


def test_partly_evaluated_line_is_still_held_for_its_other_quantity():
    # 'Hz' is evaluated from this line, but the 480 V part must not ride along on it.
    result = check("EQUIPMENT SPECIFICATION\nOutput: 480Y/277 V, 60 Hz, 3 phase\n", "DATA SHEET\nFrequency: 60 Hz\n")
    assert verdict(result, "frequency_hz") == "complies"
    assert verdict(result, "system_voltage") == "missing"
    assert not overall_complies(result)


# ---------------------------------------------------------------- one document, two revisions
REV_SPEC = "TRANSFORMER SPECIFICATION\nMaximum overall width: 2200 mm\n"


def test_later_revision_note_in_the_same_document_is_used_and_cited():
    result = check(REV_SPEC, "SUBMITTAL DATA SHEET\nOverall width: 2150 mm (Rev A)\nRev B: overall width now 2250 mm\n")
    r = row(result, "overall_width_mm")
    assert r.verdict == "deviates" and r.submittal_value == 2250.0
    quotes = [e.quote for e in r.submittal_evidence]
    assert any("Rev B" in q for q in quotes) and any("Rev A" in q for q in quotes)
    assert any("later revision" in n for n in r.notes)


def test_later_revision_that_fixes_the_width_complies():
    result = check(REV_SPEC, "SUBMITTAL DATA SHEET\nOverall width: 2250 mm (Rev A)\nRevised (Rev B): overall width now 2150 mm\n")
    assert verdict(result, "overall_width_mm") == "complies"
    assert row(result, "overall_width_mm").submittal_value == 2150.0


def test_revision_words_without_tags_order_the_statements():
    result = check(REV_SPEC, "SUBMITTAL DATA SHEET\nOverall width: 2150 mm\nOverall width updated to 2250 mm\n")
    assert verdict(result, "overall_width_mm") == "deviates"


def test_unclear_supersession_stays_conflicting_with_both_quotes():
    result = check(REV_SPEC, "SUBMITTAL DATA SHEET\nOverall width: 2150 mm\nOverall width: 2250 mm\n")
    r = row(result, "overall_width_mm")
    assert r.verdict == "conflicting" and len(r.submittal_evidence) == 2
    assert not overall_complies(result)
    assert any("Overall width" in item for item in result.needs_human)


def test_revision_letters_alone_do_not_pick_a_winner():
    result = check(REV_SPEC, "SUBMITTAL DATA SHEET\nOverall width: 2150 mm (Rev A)\nOverall width: 2250 mm (Rev B)\n")
    assert verdict(result, "overall_width_mm") == "conflicting"


def test_revision_resolution_applies_to_ratings_too():
    result = check("GENERATOR SPECIFICATION\nStandby rating: 1500 kW\n",
                   "GENERATOR DATA SHEET\nStandby rating: 1500 kW (Rev A)\nRev B: standby rating now 1350 kW\n")
    assert verdict(result, "standby_kw") == "deviates"


# ---------------------------------------------------------------- transformer
XFMR_SPEC = """SECTION 26 12 19 - PAD-MOUNTED TRANSFORMER
Rated power: 2500 kVA
Primary voltage: 13.8 kV
Secondary voltage: 480Y/277 V
Maximum total weight: 6000 kg
The transformer shall comply with DOE 2016 efficiency requirements (10 CFR 431).
Seismic: IBC 2018 / ASCE 7-16, Sds = 1.0, Ip = 1.5
"""


def xfmr_sheet(weight="5400 kg", doe="Efficiency complies with DOE 2016 (10 CFR 431) at 99.2 %",
               seismic="Seismically qualified per IBC 2018 / ASCE 7-16, Sds = 1.0, Ip = 1.5"):
    return f"""TRANSFORMER SUBMITTAL
Manufacturer: Redfield Electric
Model: RF-2500-PM
Rated power: 2500 kVA
Primary voltage: 13.8 kV
Secondary voltage: 480Y/277 V
Total weight: {weight}
{doe}
{seismic}
"""


def test_clean_transformer_submittal_evaluates_weight_doe_and_seismic():
    result = check(XFMR_SPEC, xfmr_sheet())
    for field in ("total_weight_kg", "doe_efficiency_compliance", "seismic_qualification", "seismic_sds", "seismic_ip"):
        assert verdict(result, field) == "complies", field
    assert overall_complies(result)
    assert result.counts["needs_review"] == 0


@pytest.mark.parametrize("weight,expected", [("5400 kg", "complies"), ("11,900 lb", "complies"), ("14,000 lb", "deviates"), ("6,500 kg", "deviates")])
def test_transformer_weight_is_compared_in_kilograms(weight, expected):
    assert verdict(check(XFMR_SPEC, xfmr_sheet(weight=weight)), "total_weight_kg") == expected


def test_doe_statement_deviations():
    assert verdict(check(XFMR_SPEC, xfmr_sheet(doe="Efficiency does not comply with DOE 2016")), "doe_efficiency_compliance") == "deviates"
    assert verdict(check(XFMR_SPEC, xfmr_sheet(doe="Efficiency complies with DOE 2010 (10 CFR 431)")), "doe_efficiency_compliance") == "deviates"
    # no rule year: a person must confirm which DOE rule is meant
    assert verdict(check(XFMR_SPEC, xfmr_sheet(doe="Efficiency complies with DOE 10 CFR 431")), "doe_efficiency_compliance") == "needs_review"
    result = check(XFMR_SPEC, xfmr_sheet(doe="Impedance: 5.75 %"))
    assert verdict(result, "doe_efficiency_compliance") == "missing"
    assert not overall_complies(result)


def test_seismic_deviations():
    low = check(XFMR_SPEC, xfmr_sheet(seismic="Seismically qualified per IBC 2018 / ASCE 7-16, Sds = 0.6, Ip = 1.5"))
    assert verdict(low, "seismic_sds") == "deviates"
    ip = check(XFMR_SPEC, xfmr_sheet(seismic="Seismically qualified per IBC 2018 / ASCE 7-16, Sds = 1.0, Ip = 1.0"))
    assert verdict(ip, "seismic_ip") == "deviates"
    none = check(XFMR_SPEC, xfmr_sheet(seismic="Not seismically qualified"))
    assert verdict(none, "seismic_qualification") == "deviates"
    absent = check(XFMR_SPEC, xfmr_sheet(seismic="Enclosure: NEMA 3R"))
    assert verdict(absent, "seismic_qualification") == "missing"
    assert not overall_complies(absent)


def test_transformer_secondary_wye_voltage_still_deviates_when_offered_voltage_differs():
    result = check(XFMR_SPEC, xfmr_sheet().replace("Secondary voltage: 480Y/277 V", "Secondary voltage: 208Y/120 V"))
    assert verdict(result, "secondary_voltage_v") == "deviates"


# ---------------------------------------------------------------- switchgear
SWGR_SPEC = """METAL-CLAD MEDIUM-VOLTAGE SWITCHGEAR SPECIFICATION
Rated maximum voltage: 4.76 kV
Continuous current: not less than 3000 A
Main bus: not less than 3000 A
Short-circuit rating: not less than 63 kA
BIL: not less than 60 kV
Frequency: 60 Hz
Enclosure: NEMA 1
Maximum overall width: 2400 mm
Maximum total weight: 9000 kg
"""


def swgr_sheet(width="2300 mm", kv="4.76 kV"):
    return f"""SWITCHGEAR SUBMITTAL - Model MC-5000
Manufacturer: Halden Switchgear
Rated maximum voltage: {kv}
Continuous current: 3000 A
Main bus: 3000 A
Short-circuit rating: 63 kA
BIL: 60 kV
Frequency: 60 Hz
Enclosure: NEMA 1
Overall width: {width}
Total weight: 8200 kg
"""


def test_switchgear_width_limit_is_evaluated_not_dropped():
    ok = check(SWGR_SPEC, swgr_sheet())
    assert verdict(ok, "overall_width_mm") == "complies"
    assert overall_complies(ok)
    bad = check(SWGR_SPEC, swgr_sheet(width="2500 mm"))
    assert verdict(bad, "overall_width_mm") == "deviates"
    assert not overall_complies(bad)


def test_switchgear_voltage_difference_deviates():
    result = check(SWGR_SPEC, swgr_sheet(kv="15 kV"))
    assert not overall_complies(result)


def test_voltage_ratio_line_is_not_read_as_one_system_voltage():
    spec = "Rated capacity: 2,500 kVA\nVoltage ratio: 13,800 V - 480Y/277 V\nTotal losses: maximum 14.0 kW\n"
    result = check(spec, "Manufacturer: Alpha\nModel: AF-2500\nRated capacity: 2,500 kVA\nPrimary voltage: 13,800 V\nSecondary voltage: 480 V\nTotal losses: 12.5 kW\n")
    assert "system_voltage" not in {r.field for r in result.requirements}
    assert verdict(result, "primary_voltage_v") == "complies"
