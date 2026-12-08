"""Driver-based lead-time prediction: sourced drivers, ranges, thin-input hand-off, backtest harness."""
import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

from pharos.forecasting import (
    DeliveryRecord, ForecastQuery, LeadTimePredictionRequest, forecast_lead_time, load_reference, predict_lead_time,
)

ROOT = Path(__file__).resolve().parent.parent


def _backtest_module():
    spec = importlib.util.spec_from_file_location("lead_time_backtest", ROOT / "eval" / "lead_time_backtest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _history(n, category="power_transformer", ratio=1.3):
    return [DeliveryRecord(record_id=f"r{i}", supplier_id="acme", quoted_weeks=40 + i % 5,
                           actual_weeks=(40 + i % 5) * (ratio + (i % 7 - 3) * 0.02), order_week=i * 3, category=category)
            for i in range(n)]


def test_reference_rows_all_sourced_and_versioned():
    ref = load_reference()
    assert ref["version"] and len(ref["rows"]) >= 20
    for row in ref["rows"]:
        assert row["source_url"].startswith("https://")
        assert row["access_date"] == "2026-12-08"
        assert row["source_name"]


def test_reference_range_is_ordered_and_not_a_point():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30))
    assert p.method == "reference_table"
    assert p.p10_weeks < p.p50_weeks < p.p90_weeks
    assert p.on_site_week_range is None and p.on_site_week_likely is None
    assert p.schedule_handoff.missing_dependencies == ["transit", "drawing_approval"]
    assert p.confidence_level == "low" and p.confidence_basis
    assert p.reference_rows_used and all(r["source_url"] and r["access_date"] for r in p.reference_rows_used)


def test_deterministic():
    req = LeadTimePredictionRequest(category="distribution_transformer", rating_kva=500)
    assert predict_lead_time(req).model_dump(exclude={"meta"}) == predict_lead_time(req).model_dump(exclude={"meta"})


def test_size_class_changes_the_range():
    small = predict_lead_time(LeadTimePredictionRequest(category="distribution_transformer", rating_kva=300))
    big = predict_lead_time(LeadTimePredictionRequest(category="gsu_transformer", rating_mva=100))
    assert big.p50_weeks > small.p50_weeks * 2


def test_market_backlog_driver_is_current_minus_pre_pandemic_with_sources():
    p = predict_lead_time(LeadTimePredictionRequest(category="distribution_transformer", rating_kva=500))
    backlog = next(d for d in p.drivers if d.name == "market_backlog")
    assert backlog.status == "quantified" and backlog.effect_weeks > 0 and backlog.sources
    assert all(s.startswith("https://") for s in backlog.sources)


def test_unsupported_drivers_are_not_quantified_not_invented():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, cooling="dry",
                                                     custom_design=True, manufacturer="X", region="EU",
                                                     transit_mode="sea", transit_distance_km=9000))
    for name in ("custom_vs_standard", "liquid_vs_dry", "manufacturer", "region", "transit", "drawing_approval_cycles"):
        driver = next(d for d in p.drivers if d.name == name)
        assert driver.status == "not_quantified" and driver.effect_weeks is None
        assert name in p.not_quantified
    assert any("custom" in n.lower() for n in p.needs_human)


def test_transit_and_drawing_cycles_shift_on_site_range_from_supplied_values():
    base = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, order_week=4))
    full = predict_lead_time(LeadTimePredictionRequest(
        category="power_transformer", rating_mva=30, order_week=4, transit_weeks=6, transit_weeks_source="forwarder quote 12", base_duration_basis="po_to_factory_gate", drawings_in_base=False,
        drawing_approval_cycles=2, drawing_cycle_weeks=3, drawing_cycle_source="contract cl. 5"))
    assert full.added_weeks_p50 == 12
    assert base.on_site_week_range is None
    assert full.on_site_week_range[1] == pytest.approx(base.p90_weeks + 4 + 12, abs=0.2)
    assert full.schedule_handoff.on_site_week_range == full.on_site_week_range
    assert full.schedule_handoff.transit.source == "forwarder quote 12"
    assert full.schedule_handoff.drawing_approval.duration_weeks == 6
    assert full.on_site_excludes == [] and "transit" in full.on_site_includes
    assert "transit" in base.on_site_excludes


def test_audited_custom_transformer_with_unsourced_transit_cannot_publish_arrival():
    p = predict_lead_time(LeadTimePredictionRequest(
        category="power_transformer", rating_mva=60, voltage_kv=138, custom_design=True, order_week=10,
        transit_weeks=3, quote_date="2025-09-01", as_of="2026-12-08", quoted_production_weeks=12,
    ))
    assert p.method == "reference_table" and p.p50_weeks is not None
    assert p.delivered_p50_weeks is None and p.on_site_week_range is None and p.on_site_week_likely is None
    assert not p.actionable and not p.schedule_handoff.actionable
    assert p.schedule_handoff.unsourced_dependencies == ["transit"]
    assert p.schedule_handoff.missing_dependencies == ["drawing_approval"]
    assert p.schedule_handoff.transit.duration_weeks == 3 and p.schedule_handoff.transit.source is None
    assert any("days old" in reason for reason in p.schedule_handoff.needs_human)


@pytest.mark.parametrize("drawing_source", [None, "   "])
def test_unsourced_drawing_duration_blocks_arrival_even_with_sourced_transit(drawing_source):
    p = predict_lead_time(LeadTimePredictionRequest(
        category="power_transformer", rating_mva=30, transit_weeks=0, transit_weeks_source="Local pickup",
        drawing_approval_cycles=2, drawing_cycle_weeks=3, drawing_cycle_source=drawing_source,
    ))
    assert p.schedule_handoff.transit.status == "sourced"
    assert p.schedule_handoff.unsourced_dependencies == ["drawing_approval"]
    assert p.delivered_p90_weeks is None and p.schedule_handoff.on_site_week_range is None


def test_ranked_drivers_by_absolute_effect_with_unquantified_last():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, transit_weeks=6,
                                                     transit_weeks_source="quote"))
    effects = [abs(d.effect_weeks) for d in p.drivers if d.effect_weeks is not None]
    assert effects == sorted(effects, reverse=True)
    first_none = next(i for i, d in enumerate(p.drivers) if d.effect_weeks is None)
    assert all(d.effect_weeks is None for d in p.drivers[first_none:])


def test_thin_inputs_hand_off_with_no_range():
    p = predict_lead_time(LeadTimePredictionRequest(category="hv_circuit_breaker"))
    assert p.method == "none" and p.p50_weeks is None and p.on_site_week_range is None
    assert p.confidence_level == "insufficient" and not p.actionable and p.needs_human


def test_wide_range_and_out_of_range_quote_need_human():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, quoted_production_weeks=8))
    assert not p.actionable
    assert any("too wide" in n for n in p.needs_human)
    assert any("Stated slot" in n for n in p.needs_human)


def test_stale_quote_flagged():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30,
                                                     quote_date=date(2026, 1, 1), as_of=date(2026, 12, 1)))
    assert any("days old" in n for n in p.needs_human)


def test_history_path_uses_supplied_records_and_gives_p10_p50_p90():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", quoted_production_weeks=42,
                                                     history=_history(40), manufacturer="acme"))
    assert p.method == "history_conformal"
    assert p.p10_weeks <= p.p50_weeks <= p.p90_weeks
    assert p.p50_weeks > 42  # the supplier history slips beyond its stated slot
    assert p.confidence_level == "medium"
    slip = next(d for d in p.drivers if d.name.startswith("stated_production_slot"))
    assert slip.effect_weeks > 0 and slip.sources


def test_history_below_minimum_falls_back_to_reference():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, quoted_production_weeks=52,
                                                     history=_history(3)))
    assert p.method == "reference_table"
    assert any("not used" in text for text in p.limitations)


def test_forecast_lead_time_backward_compatible_with_new_p10():
    f = forecast_lead_time(_history(20), ForecastQuery(supplier_id="acme", quoted_weeks=42, current_week=100))
    assert f.p10_weeks is not None and f.p10_weeks <= f.p50_weeks <= f.p90_weeks
    assert f.lower_weeks <= f.upper_weeks and f.point_forecast_weeks > 0


def test_reference_backtest_reports_coverage_and_error():
    report = _backtest_module().reference_group_leave_out()
    overall = report["overall"]
    assert overall["n"] >= 10 and 0.0 <= overall["p10_p90_coverage"] <= 1.0
    assert overall["p50_mae_weeks"] > 0 and overall["nominal_coverage"] == 0.8
    assert all(r["source_url"] for r in report["rows"])


def test_walk_forward_harness_never_uses_unavailable_outcomes():
    module = _backtest_module()
    records = _history(60)
    available = {r.record_id: r.order_week + int(r.actual_weeks) for r in records}
    report = module.backtest_records(records, available, holdout_from_week=90)
    assert report["scored"] > 5 and 0.0 <= report["p10_p90_coverage"] <= 1.0
    late = {k: 10_000 for k in available}
    assert module.backtest_records(records, late, holdout_from_week=90)["scored"] == 0


def test_backtest_refuses_to_overwrite_and_writes_new_file(tmp_path):
    module = _backtest_module()
    out = tmp_path / "new.json"
    module.main(["--out", str(out)])
    assert json.loads(out.read_text())["scms"]["status"] == "not_run"
    with pytest.raises(SystemExit):
        module.main(["--out", str(out)])
