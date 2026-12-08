"""Extended Track 03 specialist contract layer, pipeline handoff, and MCP/API registration.

Provides:
- ``SpecialistResponse``: unified structured-JSON contract for all extended specialists.
- ``handoff_payload``: pipeline adapter so one specialist's output feeds cleanly into the next.
- ``register_extended_mcp_tools(mcp)`` and ``register_extended_api_routes(app)``:
  registers the 9 extended Track 03 specialists using lazy/safe imports so this module
  works standalone or alongside any subset of merged feature branches.
- ``verify_track03_contracts(result)``: programmatic validator for Track 03 mandatory rules.
"""
from __future__ import annotations

import importlib
import inspect
import json
from dataclasses import dataclass
from math import isfinite
from time import perf_counter
from typing import Any, Callable, ClassVar, Literal, Optional

from fastapi import FastAPI
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

from .review import ReviewEnvelope

SpecialistStatus = Literal["ok", "needs_data", "needs_human", "unavailable", "error"]

LOW_CONFIDENCE_THRESHOLD = 0.7
_PROVENANCE_KEYS = ("document", "source", "url", "sha256", "record_id", "file", "path", "page", "quote")
_FABRICATION_MARKERS = ("FABRICATED", "TBD_INVENTED", "SYNTHETIC_PLACEHOLDER", "INVENTED_ENTITY")


class ContractViolationError(AssertionError):
    """Raised when a specialist output violates a Track 03 mandatory contract rule."""


class SpecialistResponse(ReviewEnvelope):
    review_owner: ClassVar[str] = "planner"

    """Unified structured-JSON response contract for all Track 03 specialists."""

    specialist: str = Field(..., min_length=1)
    status: SpecialistStatus
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human: bool = False
    human_handoff_reason: Optional[str] = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    telemetry: dict[str, Any] = Field(default_factory=dict)


class SpecialistRequest(BaseModel):
    """HTTP request envelope for extended specialist endpoints."""

    payload: dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    handoff: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class ExtendedSpecialistSpec:
    name: str
    route_path: str
    description: str
    candidates: tuple[tuple[str, str], ...]


EXTENDED_SPECIALIST_SPECS: tuple[ExtendedSpecialistSpec, ...] = (
    ExtendedSpecialistSpec(
        name="import_project_schedule",
        route_path="/api/tools/import-project-schedule",
        description="Import Primavera P6 (.xer) or Microsoft Project (.xml) schedules into sourced task graphs.",
        candidates=(
            ("pharos.schedule_import", "import_project_schedule"),
            ("pharos.schedule_extended", "import_project_schedule"),
            ("pharos.schedule", "import_project_schedule"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="simulate_schedule_risk",
        route_path="/api/tools/simulate-schedule-risk",
        description="Run Monte Carlo schedule risk simulation (P10/P50/P80/P95) and resource leveling.",
        candidates=(
            ("pharos.monte_carlo", "simulate_schedule_risk"),
            ("pharos.schedule_forecast", "simulate_schedule_risk"),
            ("pharos.schedule", "simulate_schedule_risk"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="forecast_lead_time",
        route_path="/api/tools/forecast-lead-time",
        description="Compute conformal empirical lead-time intervals and supplier drift diagnostics.",
        candidates=(
            ("pharos.lead_time_forecast", "forecast_lead_time"),
            ("pharos.schedule_forecast", "forecast_lead_time"),
            ("pharos.checks", "forecast_lead_time"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="ingest_jobsite_media",
        route_path="/api/tools/ingest-jobsite-media",
        description="Ingest jobsite photo, audio, or video into structured source-cited JSON.",
        candidates=(
            ("pharos.jobsite_media", "ingest_jobsite_media"),
            ("pharos.multimodal", "ingest_jobsite_media"),
            ("pharos.ingest", "ingest_jobsite_media"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="link_procurement_records",
        route_path="/api/tools/link-procurement-records",
        description="Link procurement records across ERP, submittal, PO, and jobsite systems.",
        candidates=(
            ("pharos.record_linking", "link_procurement_records"),
            ("pharos.jobsite_linking", "link_procurement_records"),
            ("pharos.linking", "link_procurement_records"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="evaluate_bid_tco_npv",
        route_path="/api/tools/evaluate-bid-tco-npv",
        description="Evaluate TCO and discounted NPV. Cite each operand with input_path (JSON pointer), value, document, page and quote.",
        candidates=(
            ("pharos.extended_adapters", "evaluate_bid_tco_npv"),
            ("pharos.tco_npv", "evaluate_bid_tco_npv"),
            ("pharos.commercial", "evaluate_bid_tco_npv"),
            ("pharos.bids", "evaluate_bid_tco_npv"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="check_standards_and_multilingual",
        route_path="/api/tools/check-standards-and-multilingual",
        description="Verify standards versions and normalize ES/FR/DE/PT/AR technical documents.",
        candidates=(
            ("pharos.extended_adapters", "check_standards_and_multilingual"),
            ("pharos.standards_multilingual", "check_standards_and_multilingual"),
            ("pharos.multilingual", "check_standards_and_multilingual"),
            ("pharos.doc_understanding", "check_standards_and_multilingual"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="trace_decision_provenance",
        route_path="/api/tools/trace-decision-provenance",
        description="Build an end-to-end decision provenance DAG and run a fabrication audit.",
        candidates=(
            ("pharos.extended_adapters", "trace_decision_provenance"),
            ("pharos.provenance", "trace_decision_provenance"),
            ("pharos.audit", "trace_decision_provenance"),
            ("pharos.telemetry", "trace_decision_provenance"),
        ),
    ),
    ExtendedSpecialistSpec(
        name="create_adjudication_packet",
        route_path="/api/tools/create-adjudication-packet",
        description="Assemble a human signoff adjudication packet with evidence freshness checks.",
        candidates=(
            ("pharos.extended_adapters", "create_adjudication_packet"),
            ("pharos.adjudication", "create_adjudication_packet"),
            ("pharos.compliance_gates", "create_adjudication_packet"),
            ("pharos.decide", "create_adjudication_packet"),
        ),
    ),
)

_SPEC_BY_NAME: dict[str, ExtendedSpecialistSpec] = {spec.name: spec for spec in EXTENDED_SPECIALIST_SPECS}


def _to_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, dict):
        return dict(obj)
    raise ContractViolationError(f"Expected SpecialistResponse or dict, got {type(obj).__name__}.")


def handoff_payload(
    response: SpecialistResponse | dict[str, Any],
    target_specialist: Optional[str] = None,
    overrides: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Adapt any specialist's SpecialistResponse into a downstream specialist input payload."""
    raw = _to_dict(response)
    data = dict(raw.get("data") or {})
    if overrides:
        data.update(overrides)
    sources = [dict(s) if isinstance(s, dict) else {"value": s} for s in (raw.get("sources") or [])]
    status = str(raw.get("status", "needs_data"))
    needs_human = bool(raw.get("needs_human", False))
    return {
        "upstream_specialist": raw.get("specialist"),
        "target_specialist": target_specialist,
        "upstream_status": status,
        "upstream_confidence": float(raw.get("confidence", 0.0)),
        "needs_human": needs_human,
        "human_handoff_reason": raw.get("human_handoff_reason"),
        "sources": sources,
        "payload": data,
        "handoff_ready": status == "ok",
    }


def _scan_for_fabrication(value: Any, path: str = "root") -> None:
    if isinstance(value, str):
        upper = value.upper()
        for marker in _FABRICATION_MARKERS:
            if marker in upper:
                raise ContractViolationError(
                    f"Fabricated entity marker '{marker}' detected at {path}."
                )
        return
    if isinstance(value, dict):
        if value.get("fabricated") is True or value.get("is_fabricated") is True:
            raise ContractViolationError(f"Explicit fabricated flag set at {path}.")
        for key, item in value.items():
            _scan_for_fabrication(item, f"{path}.{key}")
        return
    if isinstance(value, list):
        for idx, item in enumerate(value):
            _scan_for_fabrication(item, f"{path}[{idx}]")


def verify_track03_contracts(result: SpecialistResponse | dict[str, Any]) -> dict[str, Any]:
    """Assert every Track 03 mandatory contract rule on a specialist output.

    Rules enforced:
    1. Structured JSON serializable (no NaN/Inf or non-JSON types).
    2. Required fields present with valid types (`specialist`, `status`, `data`, `telemetry`).
    3. `confidence` is a finite number in `[0.0, 1.0]`.
    4. `needs_human` is strictly a boolean; low confidence (< 0.7) or non-`ok` status requires `needs_human=True` with a non-empty `human_handoff_reason`.
    5. `sources` is an explicit list; `ok` results with `confidence > 0` must cite at least one provenance-bearing source.
    6. Zero fabricated entities or markers in `data` or `sources`.
    """
    raw = _to_dict(result)

    try:
        json.dumps(raw, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ContractViolationError(f"Result is not strictly JSON serializable: {exc}") from exc

    specialist = raw.get("specialist")
    if not isinstance(specialist, str) or not specialist.strip():
        raise ContractViolationError("Missing or empty 'specialist' identifier.")

    status = raw.get("status")
    if not isinstance(status, str) or status not in ("ok", "needs_data", "needs_human", "unavailable", "error"):
        raise ContractViolationError(f"Invalid 'status': {status!r}.")

    confidence = raw.get("confidence")
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not isfinite(confidence):
        raise ContractViolationError(f"Invalid 'confidence' type or value: {confidence!r}.")
    if not (0.0 <= float(confidence) <= 1.0):
        raise ContractViolationError(f"Confidence {confidence} out of [0.0, 1.0] bounds.")

    needs_human = raw.get("needs_human")
    if not isinstance(needs_human, bool):
        raise ContractViolationError(f"'needs_human' must be a boolean, got {type(needs_human).__name__}.")

    sources = raw.get("sources")
    if not isinstance(sources, list):
        raise ContractViolationError(f"'sources' must be a list, got {type(sources).__name__}.")

    for idx, src in enumerate(sources):
        if not isinstance(src, dict) or not any(src.get(k) not in (None, "") for k in _PROVENANCE_KEYS):
            raise ContractViolationError(
                f"Source entry at index {idx} lacks provenance keys ({', '.join(_PROVENANCE_KEYS)})."
            )

    if status == "ok" and float(confidence) > 0.0 and len(sources) == 0:
        raise ContractViolationError("Successful specialist result with confidence > 0 must include explicit sources.")

    if (float(confidence) < LOW_CONFIDENCE_THRESHOLD or status != "ok") and not needs_human:
        raise ContractViolationError(
            f"Low-confidence ({confidence}) or non-ok ({status}) result must set needs_human=True."
        )

    if needs_human:
        reason = raw.get("human_handoff_reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ContractViolationError("Result with needs_human=True must provide a non-empty human_handoff_reason.")

    if not isinstance(raw.get("data"), dict):
        raise ContractViolationError("'data' must be a JSON object/dict.")

    if specialist == "evaluate_bid_tco_npv" and status in {"ok", "needs_human"}:
        _verify_bid_calculation(raw["data"], sources, status, needs_human)

    _scan_for_fabrication(raw.get("data"), "data")
    _scan_for_fabrication(sources, "sources")
    return raw


def _verify_bid_calculation(data: dict[str, Any], sources: list[dict[str, Any]], status: str, needs_human: bool) -> None:
    from .extended_adapters import bid_calculation_dependencies, bid_operand_source_matches

    try:
        expected = bid_calculation_dependencies(data)
    except (KeyError, TypeError) as exc:
        raise ContractViolationError("Invalid bid calculation results.") from exc
    operands = data.get("input_provenance")
    if not isinstance(operands, dict) or not any(expected.values()) or data.get("derived_dependencies") != expected:
        raise ContractViolationError("Bid calculation must provide the dependency map and operand provenance.")
    if set(operands) != {path for paths in expected.values() for path in paths}:
        raise ContractViolationError("Bid calculation operand provenance does not cover the derived values.")

    indicative = False
    for path, operand in operands.items():
        if not isinstance(operand, dict) or "value" not in operand:
            raise ContractViolationError(f"Missing value for bid operand {path}.")
        index = operand.get("source_index")
        if operand.get("status") == "source_linked":
            if (type(index) is not int or not 0 <= index < len(sources)
                    or not bid_operand_source_matches(sources[index], path, operand["value"])):
                raise ContractViolationError(f"Invalid source for bid operand {path}.")
        elif operand.get("status") in ("caller_stated", "model_default") and index is None:
            indicative = True
        else:
            raise ContractViolationError(f"Invalid provenance status for bid operand {path}.")
    if indicative:
        if data.get("calculation_basis") != "indicative" or status != "needs_human" or not needs_human:
            raise ContractViolationError("Bid calculations with caller-stated or default operands require indicative review.")
    elif data.get("calculation_basis") != "source_linked":
        raise ContractViolationError("Bid calculation must identify its source-linked basis.")


def _accepts_payload_sources(fn: Callable[..., Any]) -> bool:
    """Only delegates callable as fn(payload[, sources]); never guess at case-bound or store-writing APIs."""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    required = [p for p in params if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(required) <= 2 and (not required or required[0].name in {"payload", "request", "data", "args"})


def _try_resolve_delegate(spec: ExtendedSpecialistSpec) -> Callable[..., Any] | None:
    for module_name, attr_name in spec.candidates:
        try:
            mod = importlib.import_module(module_name)
            fn = getattr(mod, attr_name)
            if callable(fn) and _accepts_payload_sources(fn):
                return fn
        except (ImportError, AttributeError):
            continue
    return None


def _merge_inputs(
    payload: Optional[dict[str, Any]],
    sources: Optional[list[dict[str, Any]]],
    handoff: Optional[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    merged_payload: dict[str, Any] = {}
    merged_sources: list[dict[str, Any]] = []

    if handoff:
        for src in handoff.get("sources") or []:
            if isinstance(src, dict):
                merged_sources.append(dict(src))
        upstream_payload = handoff.get("payload")
        if isinstance(upstream_payload, dict):
            merged_payload.update(upstream_payload)
        if handoff.get("upstream_specialist"):
            merged_payload.setdefault("_upstream", {
                "specialist": handoff.get("upstream_specialist"),
                "status": handoff.get("upstream_status"),
                "confidence": handoff.get("upstream_confidence"),
                "needs_human": handoff.get("needs_human"),
            })

    if payload:
        merged_payload.update(payload)
    if sources:
        merged_sources.extend(dict(s) for s in sources)
    return merged_payload, merged_sources


def _build_telemetry(started: float, extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    telemetry = {
        "latency_ms": round(1000.0 * (perf_counter() - started), 3),
        "model_calls": 0,
        "models_used": [],
        "tokens": 0,
        "cost_usd": 0.0,
        "guardrail_log": {},
    }
    if extra:
        telemetry.update(extra)
    return telemetry


def _invoke_delegate(
    fn: Callable[..., Any],
    merged_payload: dict[str, Any],
    merged_sources: list[dict[str, Any]],
) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    if len(params) >= 2:
        return fn(merged_payload, merged_sources)
    if len(params) == 1:
        return fn(merged_payload)
    return fn()


def _execute_extended_specialist(
    spec: ExtendedSpecialistSpec,
    payload: Optional[dict[str, Any]] = None,
    sources: Optional[list[dict[str, Any]]] = None,
    handoff: Optional[dict[str, Any]] = None,
) -> SpecialistResponse:
    started = perf_counter()
    merged_payload, merged_sources = _merge_inputs(payload, sources, handoff)
    delegate = _try_resolve_delegate(spec)

    if delegate is None:
        return SpecialistResponse(
            specialist=spec.name,
            status="unavailable",
            confidence=0.0,
            needs_human=True,
            human_handoff_reason=(
                f"Optional specialist module for '{spec.name}' is not merged/installed in this environment."
            ),
            sources=merged_sources,
            data={
                "error": "module_not_available",
                "specialist": spec.name,
                "candidate_modules": [mod for mod, _ in spec.candidates],
                "received_keys": sorted(merged_payload.keys()),
            },
            telemetry=_build_telemetry(started, {"guardrail_log": {"module_unavailable": 1}}),
        )

    try:
        raw_result = _invoke_delegate(delegate, merged_payload, merged_sources)
        if isinstance(raw_result, SpecialistResponse):
            result = raw_result.model_copy(update={
                "telemetry": _build_telemetry(started, raw_result.telemetry),
            })
            return result
        result_dict = _to_dict(raw_result)
        return SpecialistResponse(
            specialist=str(result_dict.get("specialist") or spec.name),
            status=result_dict.get("status", "ok"),
            confidence=float(result_dict.get("confidence", 0.0)),
            needs_human=bool(result_dict.get("needs_human", False)),
            human_handoff_reason=result_dict.get("human_handoff_reason"),
            sources=list(result_dict.get("sources") or merged_sources),
            data=dict(result_dict.get("data") if isinstance(result_dict.get("data"), dict) else result_dict),
            telemetry=_build_telemetry(started, result_dict.get("telemetry")),
        )
    except Exception as exc:  # pragma: no cover - defensive boundary for optional delegates
        return SpecialistResponse(
            specialist=spec.name,
            status="error",
            confidence=0.0,
            needs_human=True,
            human_handoff_reason=f"Specialist '{spec.name}' raised {type(exc).__name__}: {exc}",
            sources=merged_sources,
            data={"error": type(exc).__name__, "detail": str(exc)},
            telemetry=_build_telemetry(started, {"guardrail_log": {"delegate_error": 1}}),
        )


def _make_specialist_callable(spec: ExtendedSpecialistSpec) -> Callable[..., SpecialistResponse]:
    def _tool(
        payload: Optional[dict[str, Any]] = None,
        sources: Optional[list[dict[str, Any]]] = None,
        handoff: Optional[dict[str, Any]] = None,
    ) -> SpecialistResponse:
        return _execute_extended_specialist(spec, payload=payload, sources=sources, handoff=handoff)

    _tool.__name__ = spec.name
    _tool.__doc__ = spec.description
    return _tool


import_project_schedule = _make_specialist_callable(_SPEC_BY_NAME["import_project_schedule"])
simulate_schedule_risk = _make_specialist_callable(_SPEC_BY_NAME["simulate_schedule_risk"])
forecast_lead_time = _make_specialist_callable(_SPEC_BY_NAME["forecast_lead_time"])
ingest_jobsite_media = _make_specialist_callable(_SPEC_BY_NAME["ingest_jobsite_media"])
link_procurement_records = _make_specialist_callable(_SPEC_BY_NAME["link_procurement_records"])
evaluate_bid_tco_npv = _make_specialist_callable(_SPEC_BY_NAME["evaluate_bid_tco_npv"])
check_standards_and_multilingual = _make_specialist_callable(_SPEC_BY_NAME["check_standards_and_multilingual"])
trace_decision_provenance = _make_specialist_callable(_SPEC_BY_NAME["trace_decision_provenance"])
create_adjudication_packet = _make_specialist_callable(_SPEC_BY_NAME["create_adjudication_packet"])

EXTENDED_TOOLS: dict[str, Callable[..., SpecialistResponse]] = {
    "import_project_schedule": import_project_schedule,
    "simulate_schedule_risk": simulate_schedule_risk,
    "forecast_lead_time": forecast_lead_time,
    "ingest_jobsite_media": ingest_jobsite_media,
    "link_procurement_records": link_procurement_records,
    "evaluate_bid_tco_npv": evaluate_bid_tco_npv,
    "check_standards_and_multilingual": check_standards_and_multilingual,
    "trace_decision_provenance": trace_decision_provenance,
    "create_adjudication_packet": create_adjudication_packet,
}


def register_extended_mcp_tools(
    mcp: FastMCP, *, skip_existing: bool = False, exclude: Optional[set[str]] = None,
) -> list[str]:
    """Register the extended Track 03 specialist tools on a FastMCP server instance.

    skip_existing leaves any tool the server already exposes untouched (the release implementations win);
    exclude names tools to leave out. Returns the names registered by this call.
    """
    registered: list[str] = []
    present = {t.name for t in mcp._tool_manager.list_tools()} if skip_existing else set()
    for spec in EXTENDED_SPECIALIST_SPECS:
        if spec.name in present or spec.name in (exclude or ()):
            continue
        mcp.add_tool(EXTENDED_TOOLS[spec.name], name=spec.name, description=spec.description, structured_output=True)
        registered.append(spec.name)
    return registered


def register_extended_api_routes(app: FastAPI) -> list[str]:
    """Register FastAPI endpoints for all 9 extended Track 03 specialist tools."""
    registered_paths: list[str] = []

    def list_extended_specialists() -> dict[str, Any]:
        return {
            "count": len(EXTENDED_SPECIALIST_SPECS),
            "specialists": [
                {
                    "name": spec.name,
                    "route_path": spec.route_path,
                    "description": spec.description,
                }
                for spec in EXTENDED_SPECIALIST_SPECS
            ],
        }

    app.add_api_route("/api/tools/extended", list_extended_specialists, methods=["GET"])
    registered_paths.append("/api/tools/extended")

    for spec in EXTENDED_SPECIALIST_SPECS:
        fn = EXTENDED_TOOLS[spec.name]

        def _make_endpoint(tool_fn: Callable[..., SpecialistResponse]) -> Callable[[SpecialistRequest], SpecialistResponse]:
            def endpoint(req: SpecialistRequest) -> SpecialistResponse:
                return tool_fn(payload=req.payload, sources=req.sources, handoff=req.handoff)
            return endpoint

        app.add_api_route(
            spec.route_path,
            _make_endpoint(fn),
            methods=["POST"],
            response_model=SpecialistResponse,
            name=spec.name,
            summary=spec.description,
        )
        registered_paths.append(spec.route_path)

    return registered_paths
