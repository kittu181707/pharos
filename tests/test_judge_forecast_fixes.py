"""Judge defects: chronology, unit equivalence, duration basis, as-of history filter, deadline scope, leakage-free baseline."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest

from pharos.forecasting import DeliveryRecord, LeadTimePredictionRequest, predict_lead_time
from pharos.schedule_sim import SimTask, run_monte_carlo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))


def _hist(n=10, start_week=300, actual=20.0):
    return [DeliveryRecord(record_id=f"h{i}", supplier_id="s", quoted_weeks=16, actual_weeks=actual + i % 3,
                           order_week=start_week + 3 * i, category="power_transformer") for i in range(n)]


# ---- 1. chronology and units
def test_future_dated_quote_is_excluded_not_negative_age():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=40, quote_date="2027-01-18",
                                                    as_of="2026-12-02", quoted_production_weeks=60))
    assert not p.actionable
    assert any("after as_of" in n for n in p.needs_human)
    assert not any("days old" in d.basis for d in p.drivers)
    assert any("future evidence" in c for c in p.chronology_notes)
    slot = next(d for d in p.drivers if d.name == "stated_production_slot")
    assert slot.status != "quantified" and slot.basis.startswith("Stated slot excluded")


def test_past_quote_positive_control_reports_age():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=40, quote_date="2026-10-02",
                                                    as_of="2026-12-02"))
    q = next(d for d in p.drivers if d.name == "quote_age")
    assert "61 days old" in q.basis


def test_kva_mva_conflict_is_flagged_and_not_size_matched():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_kva=750, rating_mva=9))
    assert any(n.startswith("Conflicting ratings") for n in p.needs_human)
    assert not p.actionable


def test_kva_mva_equivalent_is_normalized_positive_control():
    a = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_kva=30000))
    b = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30))
    c = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_kva=30000, rating_mva=30))
    assert a.p50_weeks == b.p50_weeks == c.p50_weeks
    assert not any(n.startswith("Conflicting") for n in c.needs_human)


def test_size_class_mismatch_is_stated():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_kva=500))
    assert any(n.startswith("Size class") for n in p.needs_human)


# ---- 2. duration basis
def _big(**kw):
    return predict_lead_time(LeadTimePredictionRequest(
        category="power_transformer", rating_mva=55, transit_weeks=2, transit_weeks_source="forwarder",
        drawing_approval_cycles=1, drawing_cycle_weeks=1, drawing_cycle_source="contract", **kw))


def test_unknown_basis_gives_conditional_range_not_schedule_date():
    p = _big()
    assert p.on_site_week_range is None and p.on_site_week_likely is None
    assert p.conditional_on_site_week_range is not None
    assert p.schedule_handoff.review_required and not p.schedule_handoff.actionable and not p.actionable
    assert set(p.schedule_handoff.unknown_basis) == {"transit", "drawing_approval"}
    assert p.conditional_on_site_week_range[1] == pytest.approx(p.p90_weeks + 3, abs=0.2)


def test_base_includes_delivery_adds_nothing():
    p = _big(base_duration_basis="po_to_site", drawings_in_base=True)
    assert p.on_site_week_likely == pytest.approx(p.p50_weeks, abs=0.1)
    assert p.added_weeks_p50 == 0


def test_factory_gate_base_adds_transit_and_drawings_positive_control():
    p = _big(base_duration_basis="po_to_factory_gate", drawings_in_base=False)
    assert p.on_site_week_likely == pytest.approx(p.p50_weeks + 3, abs=0.2)
    assert p.added_weeks_p50 == 3


# ---- 3. as-of history filter
def test_history_after_cutoff_is_excluded_and_abstains():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=40, quoted_production_weeks=16,
                                                    as_of="2023-05-01", history=_hist(start_week=300)))
    assert p.method != "history_conformal"
    assert p.excluded_after_cutoff["history_records"] == 10
    assert p.evidence_cutoff == date(2023, 5, 1)
    assert any("excluded" in c for c in p.chronology_notes)


def test_history_before_cutoff_is_used_positive_control():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=40, quoted_production_weeks=16,
                                                    as_of="2026-12-01", history=_hist(start_week=150)))
    assert p.method == "history_conformal" and p.excluded_after_cutoff["history_records"] == 0


def test_reference_rows_after_cutoff_excluded_and_thin_abstains():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", as_of="2023-05-01"))
    assert p.excluded_after_cutoff["reference_rows"] > 0
    assert p.method == "none" and p.p50_weeks is None and p.needs_human
    q = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", as_of="2026-12-08"))
    assert q.method == "reference_table" and q.excluded_after_cutoff["reference_rows"] == 0


# ---- 4. deadline scope
def _proj():
    return [SimTask(task_id="A", duration_weeks=7.0),
            SimTask(task_id="ENERGIZE", predecessors=["A"], duration_weeks=0.0, is_milestone=True),
            SimTask(task_id="TRAIN", duration_weeks=9.0),
            SimTask(task_id="CLOSE", predecessors=["ENERGIZE", "TRAIN"], duration_weeks=2.0),
            SimTask(task_id="CLOSEOUT", predecessors=["CLOSE"], duration_weeks=0.0, is_milestone=True)]


def test_deadline_milestone_scope_is_separate_from_project_finish():
    mc = run_monte_carlo(_proj(), n_simulations=50, seed=1, target_milestone_ids=["ENERGIZE"], deadline_week=8.0)
    assert mc.prob_on_time == 1.0 and mc.deadline_scope == "milestones:ENERGIZE"
    assert mc.milestone_criticality["ENERGIZE"].get("TRAIN", 0) == 0
    assert mc.milestone_criticality["ENERGIZE"]["A"] == 1.0
    assert mc.criticality_scope == "project_finish"


def test_unscoped_deadline_is_labelled_and_per_milestone_results_given():
    mc = run_monte_carlo(_proj(), n_simulations=50, seed=1, deadline_week=8.0)
    assert mc.deadline_scope == "project_finish" and mc.prob_on_time == 0.0
    assert mc.milestone_prob_on_time == {"CLOSEOUT": 0.0, "ENERGIZE": 1.0}
    assert any("No target milestone" in x for x in mc.limitations)
    assert mc.criticality_index["TRAIN"] > 0


# ---- 5. baseline leakage
def test_baseline_is_chronological_training_only():
    from lead_time_backtest import _chronological_baseline

    def mk(i, d, w):
        return {"id": i, "categories": ["c"], "observed_on": d, "source_name": i, "low_weeks": w, "high_weeks": w}

    rows = [mk("a", "2024-01-01", 10), mk("b", "2024-06-01", 20), mk("c", "2025-01-01", 100)]
    scored = [{"id": "b", "actual": 20, "p50": 20}, {"id": "a", "actual": 10, "p50": 10}]
    r = _chronological_baseline(rows, scored)
    assert r["n_compared"] == 1 and r["n_no_earlier_training_rows"] == 1 and r["baseline_mae_weeks"] == 10.0
