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


def test_private_capable_api_reports_leveling_separately_from_cpm():
    client = TestClient(app)
    data = {
        "project_start": "2026-12-07", "resources": [{"id": "crew", "units": 1, "source": "Fixture roster"}],
        "activities": [
            {"id": "A", "duration": 1, "source": "Fixture PO A", "resource_demand": {"crew": 1}},
            {"id": "B", "duration": 1, "source": "Fixture PO B", "resource_demand": {"crew": 1}},
        ],
    }
    r = client.post("/api/planning/level-resources", json=data)
    assert r.status_code == 200 and r.json()["status"] == "scheduled"
    assert r.json()["finish_boundary"] == "2026-12-09"
    data["activities"][0]["resource_demand"]["crew"] = 2
    held = client.post("/api/planning/level-resources", json=data)
    assert held.status_code == 200 and held.json()["status"] == "impossible_declared_demand"
    assert "activities" not in held.json()
