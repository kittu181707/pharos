import asyncio
from datetime import date, timedelta

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.lead_time_forecast import Order, Request, forecast
from pharos.server import _make_mcp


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


def test_forecast_modes_are_explicit_and_preserve_the_history_api():
    client = TestClient(app)
    route = "/api/tools/forecast-lead-time"
    history = supplied_market().model_dump(mode="json")
    for payload in (history, history | {"mode": "history"}):
        response = client.post(route, json=payload)
        assert response.status_code == 200
        result = response.json()
        assert result["mode"] == "history" and result["status"] == "estimated"
        assert result["estimate_days"] == 11 and result["market_prediction"] is None
    market = {"category": "distribution_transformer", "rating_kva": 500}
    for payload in (market, market | {"mode": "history"}, history | {"mode": "market"},
                    market | {"mode": "market", "reference_path": "other.json"}):
        assert client.post(route, json=payload).status_code == 422
    result = client.post(route, json=market | {"mode": "market"}).json()
    assert result["mode"] == "market" and result["status"] == "market_range_for_review"
    assert result["market_prediction"]["p50_weeks"] > 0
    assert result["market_prediction"]["schedule_handoff"]["missing_dependencies"] == ["transit", "drawing_approval"]


def test_market_mcp_handoff_emits_arrival_with_sourced_durations():
    request = {"mode": "market", "category": "distribution_transformer", "rating_kva": 500,
               "order_week": 5, "transit_weeks": 2, "transit_weeks_source": "Carrier quote 17",
               "base_duration_basis": "po_to_factory_gate", "drawings_in_base": False, "drawing_approval_cycles": 1, "drawing_cycle_weeks": 3, "drawing_cycle_source": "Drawing schedule p. 2"}
    mcp = _make_mcp(local_stdio=True)
    _, result = asyncio.run(mcp.call_tool("forecast_lead_time", {"request": request}))
    prediction = result["market_prediction"]
    handoff = prediction["schedule_handoff"]
    assert result["mode"] == "market" and result["estimate_days"] is None
    assert prediction["method"] == "reference_table"
    assert handoff["on_site_week_likely"] == prediction["p50_weeks"] + 10
    assert handoff["transit"] == {"duration_weeks": 2, "source": "Carrier quote 17", "status": "sourced"}
    assert handoff["missing_dependencies"] == handoff["unsourced_dependencies"] == []
