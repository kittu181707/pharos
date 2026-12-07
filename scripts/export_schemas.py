"""Export JSON Schemas for tool input and output (structured output contract)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pharos.bids import BidLevelRequest, LeveledBids
from pharos.checks import ArrivalResult, WeightResult
from pharos.native_media import NativeMediaCapabilities, NativeMediaRequest, NativeMediaResult
from pharos.quote_intake import ExpediteIntake, QuotePreview
from pharos.schedule import DeliveryRiskResult
from pharos.stages import StagePlan
from pharos.schemas import AlternativesResult, CaseInput, CompareResult, DecisionResult, ScreenResult, SubmittalCheck
from pharos.scope import LeveledScope, ScopeRequest
from pharos.vendors import (PrequalificationRequest, VendorDiscoveryRequest, VendorDiscoveryResult,
                            VendorPrequalification)

out = Path(__file__).resolve().parent.parent / "schemas"
out.mkdir(exist_ok=True)
contracts = {
    "case_input": CaseInput,
    "compare_result": CompareResult,
    "screen_result": ScreenResult,
    "decision_result": DecisionResult,
    "submittal_check": SubmittalCheck,
    "alternatives_result": AlternativesResult,
    "recovery_quote_input": ScopeRequest,
    "recovery_quote_result": LeveledScope,
    "bid_level_input": BidLevelRequest,
    "bid_level_result": LeveledBids,
    "expedite_intake": ExpediteIntake,
    "quote_preview": QuotePreview,
    "stage_plan": StagePlan,
    "delivery_risk_result": DeliveryRiskResult,
    "arrival_result": ArrivalResult,
    "elevator_load_result": WeightResult,
    "vendor_discovery_input": VendorDiscoveryRequest,
    "vendor_discovery_result": VendorDiscoveryResult,
    "vendor_prequalification_input": PrequalificationRequest,
    "vendor_prequalification_result": VendorPrequalification,
    "native_media_capabilities": NativeMediaCapabilities,
    "native_media_request": NativeMediaRequest,
    "native_media_result": NativeMediaResult,
}
for name, model in contracts.items():
    (out / f"{name}.schema.json").write_text(json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8")
print("wrote", sorted(p.name for p in out.glob("*.json")))
