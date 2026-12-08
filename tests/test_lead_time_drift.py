from datetime import date, timedelta

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.lead_time_forecast import Order, Request, backtest

START = date(2024, 1, 1)


def _order(index, *, duration=10, quote=20, ordered=None, delay=0, region="US"):
    ordered = ordered or START + timedelta(days=14 * index)
    delivered = ordered + timedelta(days=duration)
    return Order(id=f"po-{index}", family="Transformer", region=region, supplier="A", ordered=ordered,
                 delivered=delivered, observed_at=delivered + timedelta(days=delay), source=f"PO ledger row {index}",
                 quoted_days=quote, quote_observed_at=ordered if quote is not None else None)


def _request(history):
    return Request(family="Transformer", region="US", supplier="A", history=history,
                   as_of=START + timedelta(days=600))


def test_http_backtest_shows_actual_error_change_and_paired_quote_baseline():
    request = _request([_order(i, duration=10 if i < 24 else 28) for i in range(36)])
    cutoff = request.history[12].ordered
    response = TestClient(app).post("/api/planning/lead-time/backtest",
                                    json={"request": request.model_dump(mode="json"), "test_from": cutoff.isoformat()})
    assert response.status_code == 200, response.text
    result = response.json()
    monitor = result["drift_monitor"]
    assert monitor["status"] == "descriptive"
    assert monitor["split_order_date"] == request.history[24].ordered.isoformat()
    assert monitor["earlier"]["forecast_mae_days"] == 0
    assert monitor["recent"]["forecast_mae_days"] == 18
    assert monitor["recent"]["forecast_median_absolute_error_days"] == 18
    assert monitor["recent"]["forecast_median_signed_error_days"] == -18
    assert monitor["change"]["forecast_mae_days"] == 18
    assert monitor["change"]["forecast_minus_family_region_mae_days"] == 0
    assert monitor["change"]["forecast_minus_quote_mae_days"] == 20
    assert 0 <= monitor["earlier"]["observed_interval_coverage"] <= 1
    assert result["rows"][-1]["actual_days"] == 28
    assert result["rows"][-1]["outcome_source"] == "PO ledger row 35"


def test_split_keeps_equal_order_dates_together_and_does_not_depend_on_input_order():
    orders = [_order(i) for i in range(36)]
    orders[24] = _order(24, ordered=orders[23].ordered)
    request = _request(orders)
    cutoff = orders[12].ordered
    monitor = backtest(request, cutoff)["drift_monitor"]
    reversed_monitor = backtest(_request(orders[::-1]), cutoff)["drift_monitor"]
    assert monitor == reversed_monitor
    assert monitor["earlier"]["last_order_date"] < monitor["recent"]["first_order_date"]
    assert monitor["earlier"]["eligible_rows"] + monitor["recent"]["eligible_rows"] == 24


def test_sparse_cohort_reports_abstentions_without_drift_delta():
    orders = [_order(i) for i in range(24)]
    late = _order(24, delay=700)
    foreign = _order(25, region="CA")
    result = backtest(_request([*orders, late, foreign]), START)
    assert result["eligible_rows"] == 24
    assert result["scored_rows"] == 16
    monitor = result["drift_monitor"]
    assert monitor["earlier"]["eligible_rows"] == 12
    assert monitor["earlier"]["abstained_rows"] == 8
    assert monitor["status"] == "insufficient_scored_rows"
    assert monitor["change"] is None
    assert result["error_drift"] is None


def test_quote_delta_requires_enough_paired_rows_in_both_cohorts():
    orders = [_order(i, quote=None if i % 2 else 22) for i in range(36)]
    report = backtest(_request(orders), orders[12].ordered)["drift_monitor"]
    assert report["status"] == "descriptive"
    assert report["earlier"]["paired_quote_rows"] == report["recent"]["paired_quote_rows"] == 6
    assert report["change"]["forecast_minus_quote_mae_days"] is None


def test_no_outcomes_and_single_order_date_return_explicit_status():
    request = _request([])
    empty = backtest(request, START)
    assert empty["forecast_mae_days"] is None
    assert empty["drift_monitor"]["status"] == "insufficient_distinct_order_dates"
    orders = [_order(i, ordered=START) for i in range(20)]
    same_day = backtest(_request(orders), START)
    assert same_day["eligible_rows"] == same_day["abstained_rows"] == 20
    assert same_day["drift_monitor"]["change"] is None


def test_replay_never_trains_on_deliveries_not_yet_observed_on_target_order_date():
    ordinary = [_order(i, ordered=START - timedelta(days=45 + i)) for i in range(3)]
    late = [_order(i, ordered=START - timedelta(days=150 + i), duration=90, delay=100)
            for i in range(3, 7)]
    target = _order(7, ordered=START)
    request = _request([*ordinary, *late, target]).model_copy(update={"minimum_fit_orders": 3})
    result = backtest(request, START)
    assert result["scored_rows"] == 1
    assert result["rows"][0]["actual_days"] == result["rows"][0]["estimate_days"] == 10
    assert result["rows"][0]["category_median_days"] == 10
