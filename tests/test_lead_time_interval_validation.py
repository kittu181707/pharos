from datetime import date, timedelta

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.lead_time_forecast import Order, Request, forecast

AS_OF = date(2026, 12, 7)


def _order(days_ago, *, supplier="small", duration=1, observed=None, region="US"):
    started = AS_OF - timedelta(days=days_ago)
    delivered = started + timedelta(days=duration)
    return Order(id=f"{supplier}-{days_ago}", family="transformer", region=region, supplier=supplier,
                 ordered=started, delivered=delivered, observed_at=observed or delivered,
                 source=f"Buyer PO source row {supplier}-{days_ago}")


def _case(history, **kwargs):
    return Request(family="transformer", region="US", supplier="small", as_of=AS_OF,
                   minimum_fit_orders=3, minimum_supplier_orders=3, history=history, **kwargs)


def test_replay_uses_historical_lookback_without_enlarging_current_point_window():
    prior_to_current_cutoff = [_order(i) for i in (40, 37, 33)]
    current_window = [_order(i) for i in (30, 27, 24, 21, 18, 15, 12, 9)]
    no_lookahead = _order(31, duration=15, observed=AS_OF)
    request = _case([*prior_to_current_cutoff, *current_window, no_lookahead], lookback_days=30)
    result = forecast(request)
    assert result["eligible_orders"] == result["interval_candidate_rows"] == result["interval_calibration_rows"] == 8
    assert result["interval_days"] == [1, 1]
    assert {row["order_id"] for row in result["source_records"]} == {order.id for order in current_window}


def test_supplier_calibration_is_not_starved_by_other_suppliers_recent_orders():
    focused = [_order(i) for i in range(130, 142)]
    unrelated_supplier = [_order(i, supplier="other") for i in range(10, 120)]
    result = forecast(_case([*focused, *unrelated_supplier]))
    assert result["fit"] == "supplier"
    assert result["interval_candidate_rows"] == 12
    # Same-day observations are unavailable for a prediction ordered that date.
    assert result["interval_calibration_rows"] == 8
    assert result["interval_days"] == [1, 1]


def test_interval_reason_distinguishes_sparse_sample_from_unavailable_coverage_rank():
    focused = [_order(i) for i in range(35, 65, 3)]
    sparse = forecast(_case(focused))
    assert sparse["interval_calibration_rows"] == 7
    assert sparse["interval_reason"] == "insufficient_route_residuals"
    revision = _case([*focused, _order(32)], coverage=0.95)
    too_high = forecast(revision)
    assert too_high["interval_calibration_rows"] == 8
    assert too_high["interval_reason"] == "target_coverage_exceeds_finite_rank"
    assert too_high["interval_days"] is too_high["interval_target_coverage"] is None
    available = forecast(revision.model_copy(update={"coverage": 0.8}))
    assert available["interval_days"] == [1, 1]
    assert available["interval_reason"] == "available"


def test_http_interval_lower_bound_has_no_impossible_day_zero():
    request = _case([_order(day, duration=10 if 24 <= day <= 45 else 1) for day in range(6, 72, 3)])
    response = TestClient(app).post("/api/planning/lead-time", json=request.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["estimate_days"] == 1
    assert result["interval_days"] == [1, 10]


def test_half_day_point_retained_but_range_rounded_out_to_whole_days():
    warmup = [_order(i) for i in (40, 37, 33)]
    recent = [_order(i, duration=2 if i < 19 else 1) for i in (30, 27, 24, 21, 18, 15, 12, 9)]
    result = forecast(_case([*warmup, *recent], lookback_days=30))
    assert result["estimate_days"] == 1.5
    assert result["interval_days"] == [1, 3]
