from __future__ import annotations

from fastapi.testclient import TestClient

from pharos.api import app


def test_pipeline_run_and_sample():
    client = TestClient(app)
    sample = client.get("/api/samples/pipeline")
    assert sample.status_code == 200
    assert "offers" in sample.json()

    run = client.post("/api/pipeline/run", json={"thin_evidence": False})
    assert run.status_code == 200
    body = run.json()
    assert body["hold"] is None
    tools = [step["tool"] for step in body["steps"]]
    assert tools == [
        "discover_vendors",
        "prequalify_vendor",
        "prequalify_vendor",
        "level_bids",
        "check_submittal",
        "assess_delivery_risk",
        "decision_brief",
    ]
    assert body["decision"] is not None
    assert body["decision"]["sources"]


def test_public_vendor_discovery_recorded_and_results_endpoints():
    client = TestClient(app)
    pvd = client.post(
        "/api/tools/discover-public-vendors-recorded",
        json={"category": "liquid-filled transformer", "region": "Malaysia"},
    )
    assert pvd.status_code == 200
    assert pvd.json()["status"] == "candidates_found"
    assert pvd.json()["candidates"]

    vid = client.get("/api/results/video-tracking")
    assert vid.status_code == 200
    assert len(vid.json()["clips"]) == 3

    scms = client.get("/api/results/lead-time-scms")
    assert scms.status_code == 200
    assert scms.json()["overall"]["n"] == 1642

    sb = client.get("/api/results/scoreboard")
    assert sb.status_code == 200
    assert sb.json()["sets"]

    lt_sample = client.get("/api/samples/lead-time")
    assert lt_sample.status_code == 200
    lt_resp = client.post("/api/tools/forecast-lead-time", json=lt_sample.json())
    assert lt_resp.status_code == 200
    assert lt_resp.json()["status"] == "estimated"
    assert lt_resp.json()["interval_days"] is not None
