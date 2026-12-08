"""Development-set regressions (v4): library tables and lines, screen readings, float and expiry holds.

Every input here is invented; none repeats a development case.
"""
import pytest

from pharos import core
from pharos.checks import WeekFact, ProductionRange, estimate_arrival
from pharos.quote_intake import ExpediteIntake, preview_expedite
from pharos.schedule import PurchaseOrderLine, ReadyDate, assess_delivery_risk
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def _run(fn, docs, **kw):
    return fn(CaseInput(documents=[DocumentInput(**d) for d in docs], **kw), Store(":memory:"))


def _alternatives(spec, library, **kw):
    return _run(core.find_alternatives, [{"role": "spec", "name": "spec.txt", "text": spec},
                                         {"role": "library", "name": "lib.txt", "text": library}], **kw)


SPEC = "26 12 19 TRANSFORMER: 750 kVA pad-mount, 13.2 kV delta - 208Y/120 V, BIL 95 kV, impedance 5.75% +/-7.5%, temperature rise 65 C."


# ------------------------------------------------------------------ find_alternatives
def test_library_table_with_several_models_gives_one_candidate_per_row():
    lib = ("--- page 1 ---\nMaker catalogue\n"
           "| Model | kVA | Primary | Secondary | BIL kV | Z % | Rise C |\n"
           "| QX-750A | 750 | 13200 | 208Y/120 | 75 | 5.70 | 65 |\n"
           "| QX-750B | 750 | 13200 | 208Y/120 | 95 | 5.80 | 65 |\n"
           "| QX-750C | 750 | 13200 | 208Y/120 | 95 | 7.10 | 65 |\n"
           "| QX-1000B | 1000 | 13200 | 208Y/120 | 95 | 5.75 | 65 |\n")
    res = _alternatives(SPEC, lib)
    by = {c.model: c for c in res.candidates}
    assert set(by) == {"QX-750A", "QX-750B", "QX-750C", "QX-1000B"}
    assert by["QX-750A"].verdict == "falls_short" and any("BIL" in s for s in by["QX-750A"].shortfalls)
    assert by["QX-750C"].verdict == "falls_short" and any("Impedance" in s for s in by["QX-750C"].shortfalls)
    assert by["QX-1000B"].verdict == "falls_short" and any("Rated power" in s for s in by["QX-1000B"].shortfalls)
    assert by["QX-750B"].verdict != "falls_short"
    row_cite = [e.quote for r in by["QX-750B"].requirements for e in r.submittal_evidence]
    assert row_cite and all("QX-750B" in q for q in row_cite)


def test_single_line_library_entries_become_candidates():
    spec = "26 12 13 TRANSFORMER: 2500 kVA, 12.47 kV delta - 480Y/277 V, BIL 95 kV, impedance 6.0% +/-7.5%."
    lib = ("--- page 1 ---\nNorthgate list\n"
           "Model NG-1500: 1500 kVA, 12.47 kV, BIL 95 kV, Z 5.9%.\n"
           "Model NG-2000: 2000 kVA, 12.47 kV, BIL 95 kV, Z 6.0%.\n")
    res = _alternatives(spec, lib)
    assert {c.model for c in res.candidates} == {"NG-1500", "NG-2000"}
    assert all(c.verdict == "falls_short" for c in res.candidates)
    assert res.none_supported


def test_deferred_value_becomes_cited_open_point_for_a_person():
    spec = "26 33 53 UPS 250 kVA: efficiency not less than 95%, autonomy 10 min, sound not more than 70 dBA."
    lib = ("--- page 1 ---\nVOLTEX UPS-250Z\nRating 250 kVA. Efficiency 96 %. Autonomy 12 min.\n"
           "Noise figures: available on request.\n")
    res = _alternatives(spec, lib, equipment_type=None)
    cand = res.candidates[0]
    assert cand.verdict == "needs_confirmation"
    sound = next(r for r in cand.requirements if r.field == "sound_level_dba")
    assert sound.submittal_evidence and "available on request" in sound.submittal_evidence[0].quote
    assert any("on request" in p and "p. 1" in p for p in cand.open_points)
    assert res.needs_human and res.model_dump()["review"]["required"]


def test_control_clean_single_model_library_still_supported():
    lib = ("--- page 1 ---\nModel: KT-750\nRated power: 750 kVA\nPrimary voltage: 13.2 kV delta\n"
           "Secondary voltage: 208Y/120 V\nBIL: 95 kV\nImpedance: 5.75 %\nTemperature rise: 65 C\n")
    res = _alternatives(SPEC, lib)
    assert len(res.candidates) == 1 and res.candidates[0].model == "KT-750"
    assert res.candidates[0].verdict in {"supported", "needs_confirmation"}
    assert not any(c.verdict == "falls_short" for c in res.candidates)


# ------------------------------------------------------------------ screen_consequences
def _screen(original, alternate, logistics):
    return _run(core.screen_consequences, [
        {"role": "original", "name": "o.txt", "text": original},
        {"role": "alternate", "name": "a.txt", "text": alternate},
        {"role": "logistics", "name": "l.txt", "text": logistics}], equipment_type="transformer")


def test_screen_reads_inch_pound_documents_and_flags_overweight():
    res = _screen("ORIGINAL - Dry transformer 500 kVA. Shipping weight 4,000 lb.",
                  "ALTERNATE - Model ZR-500. Shipping weight 9,900 lb. Overall 60 in L x 40 in W x 70 in H.",
                  "SITE: Service elevator rated capacity 4,000 kg. Door 1,800 mm x 2,200 mm. Slab limit 2,500 kg/m2. Ceiling clearance 2,800 mm.")
    assert res.disposition == "not_clear"
    lift = next(f for f in res.findings if f.key == "weight:elevator")
    assert lift.label == "conclusive" and lift.computed["excess_kg"] == pytest.approx(9900 * 0.45359237 - 4000, abs=0.5)
    assert lift.supplier_evidence and lift.requirement_evidence


def test_screen_clears_light_unit_with_metric_free_text():
    res = _screen("ORIGINAL - Transformer 500 kVA. Weight 1,900 kg.",
                  "ALTERNATE - Model ZR-500. Weight 1,500 kg. Overall 1.20 m x 1.00 m x 1.80 m.",
                  "SITE: Lift capacity 3,000 kg. Door 1,500 mm x 2,100 mm. Slab limit 2,000 kg/m2. Ceiling clearance 2,600 mm.")
    assert res.disposition == "clear", [(f.key, f.label) for f in res.findings]
    assert {f.key for f in res.findings} >= {"weight:elevator", "weight:slab", "dims:door", "dims:ceiling"}


def test_screen_still_flags_real_door_violation():
    res = _screen("ORIGINAL - Transformer 500 kVA. Weight 1,900 kg.",
                  "ALTERNATE - Model ZR-500. Weight 1,500 kg. Overall 1.60 m L x 1.40 m W x 2.40 m H.",
                  "SITE: Lift capacity 3,000 kg. Door 1,100 mm x 2,100 mm. Slab limit 2,000 kg/m2. Ceiling clearance 2,600 mm.")
    assert res.disposition == "not_clear"
    assert next(f for f in res.findings if f.key == "dims:door").label == "conclusive"


def test_screen_heavy_but_split_is_not_cleared_without_headroom():
    res = _screen("ORIGINAL - Transformer 500 kVA. Weight 1,900 kg.",
                  "ALTERNATE - Model ZR-500. Weight 2,900 kg. Overall 1.20 m x 1.00 m x 1.80 m.",
                  "SITE: Lift capacity 3,000 kg. Door 1,500 mm x 2,100 mm. Slab limit 2,000 kg/m2. Ceiling clearance 2,600 mm.")
    assert res.disposition != "clear"
    assert next(f for f in res.findings if f.key == "weight:elevator").label == "not_stated"


# ------------------------------------------------------------------ delivery risk
def _risk(ready, required):
    line = PurchaseOrderLine(line_id="L1", baseline=ReadyDate(week=ready, source="plan p.1"))
    return assess_delivery_risk([line], WeekFact(value=0, source="plan p.1"), required_handoff_week=WeekFact(value=required, source="plan p.2"))


@pytest.mark.parametrize("ready,required", [(40, 40), (45, 40)])
def test_zero_or_negative_float_needs_human(ready, required):
    out = _risk(ready, required)
    assert out.needs_human and out.model_dump()["review"]["required"]
    assert "plan p.1" in out.needs_human[0] and "plan p.2" in out.needs_human[0]


def test_positive_float_stays_clean():
    out = _risk(30, 40)
    assert not out.needs_human and not out.model_dump()["review"]["required"]


def test_latest_release_week_is_cited_and_late_arrival_is_held():
    est = estimate_arrival(ProductionRange(minimum=20, maximum=24, source="quote 1"), WeekFact(value=3, source="carrier 2"),
                           order_week=WeekFact(value=10, source="plan"), start="order", need_week=WeekFact(value=45, source="plan 3"))
    assert est.latest_release_week == 45 - 24 - 3
    assert "quote 1" in est.latest_release_basis and "carrier 2" in est.latest_release_basis and "plan 3" in est.latest_release_basis
    assert est.onsite_week_range == (33, 37)
    assert not est.needs_human
    late = estimate_arrival(ProductionRange(minimum=20, maximum=24, source="quote 1"), WeekFact(value=3, source="carrier 2"),
                            order_week=WeekFact(value=20, source="plan"), start="order", need_week=WeekFact(value=45, source="plan 3"))
    assert late.latest_release_week == 18
    assert late.needs_human and late.model_dump()["review"]["required"]


# ------------------------------------------------------------------ expedite expiry
QUOTE = ("RELAY EXPEDITE OFFER\nOn-site readiness: Weeks 50-52\nExpedite premium: USD 9,000.00\n"
         "Valid through: 2027-01-15\nConditions: None\n")


def test_expired_quote_holds_with_expiry_cited():
    pv = preview_expedite(ExpediteIntake(text=QUOTE, source="q.txt", line_id="LINE1", decision_as_of="2027-02-01"))
    assert pv.status == "needs_data" and pv.option is None and pv.expired_days == 17
    assert "2027-01-15" in pv.issues["validity"] and pv.model_dump()["review"]["required"]
    assert pv.citations["validity"].quote.strip() == "Valid through: 2027-01-15"


@pytest.mark.parametrize("as_of", [None, "2027-01-10", "2027-01-15"])
def test_unexpired_or_undated_quote_is_unchanged(as_of):
    pv = preview_expedite(ExpediteIntake(text=QUOTE, source="q.txt", line_id="LINE1", decision_as_of=as_of))
    assert pv.status == "ready_for_review" and pv.option is not None and pv.expired_days is None
