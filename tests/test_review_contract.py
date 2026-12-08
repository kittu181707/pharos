"""The shared trust contract: every callable specialist returns confidence and a human handoff."""
from pharos.bids import LeveledBids
from pharos.checks import ArrivalResult, WeightResult
from pharos.quote_intake import QuotePreview
from pharos.rc_records import LinkResult
from pharos.rc_specialists import ForecastResult, ScheduleImportResult
from pharos.schedule_sim import MonteCarloResult
from pharos.schedule import DeliveryRiskResult
from pharos.schemas import (AlternativesResult, CompareResult, DecisionResult, ScreenResult,
                            SubmittalCheck)
from pharos.scope import LeveledScope
from pharos.stages import StagePlan
from pharos.vendors import VendorDiscoveryResult, VendorPrequalification

TOOLS = {
    "check_submittal": SubmittalCheck,
    "find_alternatives": AlternativesResult,
    "compare_substitution": CompareResult,
    "screen_consequences": ScreenResult,
    "assess_delivery_risk": DeliveryRiskResult,
    "estimate_arrival": ArrivalResult,
    "assess_stage_path": StagePlan,
    "level_bids": LeveledBids,
    "level_recovery_quote": LeveledScope,
    "preview_expedite": QuotePreview,
    "recovery_brief": DecisionResult,
    "check_elevator_load": WeightResult,
    "discover_vendors": VendorDiscoveryResult,
    "prequalify_vendor": VendorPrequalification,
    "forecast_lead_time": ForecastResult,
    "import_project_schedule": ScheduleImportResult,
    "simulate_schedule_risk": MonteCarloResult,
    "link_procurement_records": LinkResult,
}


def test_every_tool_publishes_confidence_and_a_human_handoff():
    assert len(TOOLS) == 18
    for name, model in TOOLS.items():
        fields = model.model_fields
        assert "confidence" in fields, name
        assert "confidence_basis" in fields, name
        assert "needs_human" in fields, name
        assert "limitations" in fields, name


def test_server_instructions_name_every_tool(monkeypatch):
    monkeypatch.setenv("PHAROS_NATIVE_MEDIA", "disabled")
    from pharos.server import _make_mcp, tool_names

    server = _make_mcp(protected=True)
    assert "18 tools" in server.instructions
    assert set(tool_names(server)) == set(TOOLS)
    for name in TOOLS:
        assert name in server.instructions, name


def test_every_output_schema_is_exported():
    from pathlib import Path

    schema_files = {
        "check_submittal": "submittal_check",
        "find_alternatives": "alternatives_result",
        "compare_substitution": "compare_result",
        "screen_consequences": "screen_result",
        "assess_delivery_risk": "delivery_risk_result",
        "estimate_arrival": "arrival_result",
        "assess_stage_path": "stage_plan",
        "level_bids": "bid_level_result",
        "level_recovery_quote": "recovery_quote_result",
        "preview_expedite": "quote_preview",
        "recovery_brief": "decision_result",
        "check_elevator_load": "elevator_load_result",
        "discover_vendors": "vendor_discovery_result",
        "prequalify_vendor": "vendor_prequalification_result",
        "forecast_lead_time": "forecast_result",
        "import_project_schedule": "schedule_import_result",
        "simulate_schedule_risk": "schedule_simulation_result",
        "link_procurement_records": "record_link_result",
    }
    schemas = Path(__file__).resolve().parents[1] / "schemas"
    for name, stem in schema_files.items():
        path = schemas / f"{stem}.schema.json"
        assert path.exists(), name
        text = path.read_text(encoding="utf-8")
        assert '"confidence"' in text and '"needs_human"' in text, name
