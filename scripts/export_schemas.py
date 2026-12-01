"""Export JSON Schemas for tool input and output (structured output contract)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pharos.bids import BidLevelRequest, LeveledBids
from pharos.quote_intake import ExpediteIntake, QuotePreview
from pharos.stages import StagePlan
from pharos.schemas import AlternativesResult, CaseInput, CompareResult, DecisionResult, ScreenResult, SubmittalCheck
from pharos.scope import LeveledScope, ScopeRequest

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
}
for name, model in contracts.items():
    (out / f"{name}.schema.json").write_text(json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8")
print("wrote", sorted(p.name for p in out.glob("*.json")))
