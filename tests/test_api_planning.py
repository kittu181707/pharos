from fastapi.testclient import TestClient

from pharos.api import app


def test_planning_network_has_explicit_evidence_and_invalid_network_error():
    client = TestClient(app)
    r = client.post("/api/planning/network", json={
        "project_start": "2026-12-07",
        "activities": [{"id": "A", "duration": 1, "source": "Fixture PO 12"}],
    })
    assert r.status_code == 200
    assert r.json()["baseline"]["finish_boundary"] == "2026-12-08"
    assert "Fixture PO 12" in r.json()["baseline"]["activities"][0]["sources"]
    bad = client.post("/api/planning/network", json={
        "project_start": "2026-12-07",
        "activities": [{"id": "A", "duration": 1, "source": "Fixture", "predecessors": ["A"]}],
    })
    assert bad.status_code == 400


def test_forecast_api_uses_sourced_history_and_safely_abstains():
    client = TestClient(app)
    query = {"family": "transformer", "region": "US", "supplier": "fixture",
             "as_of": "2026-12-07", "history": []}
    r = client.post("/api/planning/lead-time", json=query)
    assert r.status_code == 200 and r.json()["status"] == "insufficient_comparable_history"
    backtest = client.post("/api/planning/lead-time/backtest", json={"request": query, "test_from": "2026-12-01"})
    assert backtest.status_code == 200 and backtest.json()["scored_rows"] == 0
