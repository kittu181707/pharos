from datetime import date, timedelta

from pharos.lead_time_forecast import Order, Request, forecast


def supplied_market():
    start = date(2024, 1, 1)
    rows = []
    for i in range(22):
        ordered = start + timedelta(days=14 * i)
        delivered = ordered + timedelta(days=10 + i % 3)
        rows.append(Order(id=f"P{i}", family="PDU", region="US", supplier="Vendor",
                          ordered=ordered, delivered=delivered, observed_at=delivered,
                          source=f"Generated buyer register line {i+2}"))
    return Request(family="PDU", region="US", supplier="Vendor",
                   as_of=start + timedelta(days=350), history=rows)


def test_interval_replay_returns_its_actual_calibration_sources_without_future_observations():
    request = supplied_market()
    first = request.history[0]
    pending = first.model_copy(update={"id": "pending", "source": "Pending receipt",
                                      "observed_at": request.as_of + timedelta(days=1)})
    request = request.model_copy(update={"history": [*request.history, pending]})
    result = forecast(request)
    assert result["status"] == "estimated"
    assert result["estimate_days"] == 11
    assert result["interval_days"] == [10, 12]
    rows = result["calibration_source_records"]
    assert len(rows) == result["interval_calibration_rows"] == 14
    assert rows[0] == {"order_id": "P8", "source": "Generated buyer register line 10",
                       "order_date": "2024-04-22", "outcome_observed_at": "2024-05-04",
                       "absolute_error_days": 1}
    assert {row["order_id"] for row in rows}.isdisjoint({"pending", "P0"})


def test_possible_duplicate_cannot_silently_supply_an_extra_comparable():
    request = supplied_market()
    first = request.history[0]
    alias = first.model_copy(update={"id": "alias", "source": "GENERATED  buyer register line 2"})
    request = request.model_copy(update={"history": [*request.history, alias]})
    result = forecast(request)
    assert result["status"] == "possible_duplicate_observations"
    assert result["estimate_days"] is None and result["interval_days"] is None
    assert len(result["possible_duplicates"]) == 1
    assert set(result["possible_duplicates"][0]["order_ids"]) == {"P0", "alias"}
