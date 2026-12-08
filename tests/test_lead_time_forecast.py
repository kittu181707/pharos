from datetime import date, timedelta

from pharos.lead_time_forecast import Order, Request, backtest, forecast

START = date(2024, 1, 1)


def sample(index, *, duration=12, region="US", supplier="A", observed_at=None):
    ordered = START + timedelta(days=21 * index)
    delivery = ordered + timedelta(days=duration)
    return Order(id=f"order-{index}", family="Transformer", region=region, supplier=supplier,
                 ordered=ordered, delivered=delivery, observed_at=observed_at or delivery,
                 source=f"PO table row {index}", quoted_days=15, quote_observed_at=ordered)


def test_future_observation_and_other_regions_excluded_and_interval_evaluated():
    future = sample(50, duration=888)
    foreign = sample(51, region="DE")
    held = sample(0, observed_at=START + timedelta(days=1000))
    config = Request(family="transformer", region="us", supplier="a", as_of=START + timedelta(days=660),
                     history=[held, future, foreign, *[sample(i) for i in range(1, 30)]])
    result = forecast(config)
    assert result["eligible_orders"] == 29 and result["estimate_days"] == 12
    assert result["interval_days"] == [12, 12]
    assert {r["order_id"] for r in result["source_records"]}.isdisjoint({"order-0", "order-50", "order-51"})
    evaluation = backtest(config, START + timedelta(days=420))
    assert evaluation["forecast_mae_days"] == 0 and evaluation["quote_mae_days"] == 3
    assert evaluation["observed_interval_coverage"] == 1
    assert evaluation["scored_rows"] == evaluation["paired_quote_rows"] == 10


def test_abstention_sparse_fallback_and_short_history_no_interval():
    history = [sample(i) for i in range(9)]
    config = Request(family="Transformer", region="US", supplier="unknown", as_of=START + timedelta(days=250), history=history)
    assert forecast(config)["fit"] == "family_region"
    assert forecast(config)["interval_days"] is None
    assert forecast(config.model_copy(update={"region": "DE"}))["status"] == "insufficient_comparable_history"


def test_quote_baseline_cannot_use_observation_after_order():
    import pytest
    from pydantic import ValidationError

    order = sample(2).model_dump()
    order["quote_observed_at"] = order["ordered"] + timedelta(days=1)
    with pytest.raises(ValidationError, match="available by the order date"):
        Order.model_validate(order)
