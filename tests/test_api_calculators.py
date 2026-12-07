from __future__ import annotations

from fastapi.testclient import TestClient

from pharos.api import app

TOOLS = {
    "check_submittal", "find_alternatives", "compare_substitution", "screen_consequences",
    "assess_delivery_risk", "estimate_arrival", "assess_stage_path", "check_elevator_load",
    "level_recovery_quote", "level_bids", "preview_expedite", "discover_vendors",
    "prequalify_vendor", "recovery_brief", "forecast_lead_time", "import_project_schedule",
    "simulate_schedule_risk", "link_procurement_records",
    "discover_public_vendors", "track_site_video", "ingest_site_media",
    "evaluate_bid_tco_npv", "check_standards_and_multilingual",
    "trace_decision_provenance", "create_adjudication_packet",
}


def test_health_lists_every_callable_tool_once():
    tools = TestClient(app).get("/api/health").json()["tools"]
    from pharos.server import mcp, tool_names

    assert len(tools) == 25 == len(set(tools))
    assert tools == tool_names(mcp)
    assert set(tools) == TOOLS


def test_arrival_endpoint_returns_a_sourced_conditional_range():
    client = TestClient(app)
    response = client.post("/api/tools/estimate-arrival", json={
        "quoted_production_weeks": {"minimum": 22, "maximum": 24, "source": "Quote rev C, page 2"},
        "transit_weeks": {"value": 2, "source": "Freight terms, row 1"},
        "approval_week": {"value": 6, "source": "Schedule rev A, row 17"},
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["onsite_week_range"] == [30, 32]
    assert data["confidence"] == 1.0 and data["confidence_basis"]
    assert data["limitations"]


def test_elevator_endpoint_never_clears_an_incomplete_lift():
    client = TestClient(app)
    incomplete = client.post("/api/tools/check-elevator-load", json={
        "section_kg": {"value": 2100, "source": "Packing list rev B, row 2"},
        "limit_kg": {"value": 3600, "source": "Logistics plan rev A, page 3"},
    })
    assert incomplete.status_code == 200, incomplete.text
    assert incomplete.json()["status"] == "needs_data"
    assert incomplete.json()["confidence"] == 0.0
    assert incomplete.json()["needs_human"]

    cleared = client.post("/api/tools/check-elevator-load", json={
        "section_kg": {"value": 2100, "source": "Packing list rev B, row 2"},
        "limit_kg": {"value": 3600, "source": "Logistics plan rev A, page 3"},
        "additional_load_kg": {"value": 900, "source": "Rigging plan rev A, row 4"},
    })
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status"] == "within_weight_limit"
    assert cleared.json()["confidence"] == 1.0


def test_delivery_risk_endpoint_reports_recovery_and_controlling_line():
    client = TestClient(app)
    response = client.post("/api/tools/assess-delivery-risk", json={
        "po_lines": [
            {"line_id": "transformer", "baseline": {"week": 82, "source": "PO-17 rev A, line 1"},
             "proposed": {"week": 30, "source": "Substitution quote rev B, page 2"}},
            {"line_id": "switchgear", "baseline": {"week": 80, "source": "PO-25 rev C, line 3"}},
        ],
        "post_handoff_weeks": {"value": 2, "source": "Schedule, install and test activity 9"},
        "recovery_target_weeks": {"value": 4, "source": "Recovery brief, page 1"},
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["potential_recovery_weeks"] == 2
    assert data["recovery_target_status"] == "not_met"
    assert data["proposed"]["controlling_line_ids"] == ["switchgear"]
    assert data["action_deadline_week"] == 78
    assert 0 <= data["confidence"] <= 1 and data["confidence_basis"]
    assert data["limitations"]
