"""HTTP API for the evidence workbench. It calls exactly the same core functions as the MCP server."""
from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import date
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Literal, Optional

import uvicorn
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from pydantic import BaseModel, ValidationError

from . import core
from .api_pipeline import router as _pipeline_router
from .bids import BidLevelRequest, LeveledBids, level_bids
from .checks import (ArrivalResult, ComparableObservation, MassFact, ProductionRange, WeekFact, WeightResult,
                     check_elevator_load, estimate_arrival)
from .errors import ErrorCode, PharosError, make_error
from .review import error_review
from .ingest import MAX_DOCUMENT_BYTES, DocumentLimitError, InvalidDocumentContent
from .input_guards import SubmittalInputError
from .lead_time_forecast import Request as LeadTimeRequest, forecast as forecast_lead_time, backtest as backtest_lead_time
from .http_boundary import APISafetyBoundary
from .native_media import (MAX_MEDIA_JSON_BYTES, MediaMode, NativeMediaCapabilities, NativeMediaRequest,
                           NativeMediaResult, configured_media_mode, ingest_jobsite_media, native_media_capabilities)
from .quote_intake import ExpediteImport, ExpediteIntake, QuotePreview, preview_expedite
from .public_vendor_discovery import PublicVendorDiscoveryResult, PublicVendorRequest, discover_public_vendors
from .site_media_bridge import SiteMediaRecords, SiteMediaRequest, ingest_site_media
from .video_pipeline import SiteVideoRequest, VideoPipelineResult, track_site_video
from .rc_records import LinkRequest, LinkResult, link_procurement_records
from .rc_specialists import (ForecastRequest, ForecastResult, ScheduleImportRequest, ScheduleImportResult,
                             forecast_lead_time as review_forecast, import_project_schedule)
from .schedule_sim import MonteCarloResult, ScheduleSimulationRequest, simulate_schedule_risk
from .schemas import CaseInput, DocumentInput, FindAlternativesInput, Role
from .security import (SECURITY_HEADERS, AuthPrincipal, SecurityContext, SecurityError, check_document_access,
                       check_permission, cors_origins_from_env, enforce_org_access)
from .specialists_extended import register_extended_api_routes
from .schedule import DeliveryRiskResult, PurchaseOrderLine, assess_delivery_risk
from .schedule_network import NetworkRequest, assess_network
from .schedule_leveling import LevelingRequest, level_resources
from .scope import LeveledScope, ScopeRequest, level_recovery_quote
from .stages import Stage, StagePlan, assess_stage_path
from .store import AmbiguousEvidenceSource, PageSource, RecoveryReceiptLimit
from .vendors import (PrequalificationRequest, VendorDiscoveryRequest, VendorDiscoveryResult,
                      VendorPrequalification, discover_vendors, prequalify_vendor)

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
UI_DIST = ROOT / "ui" / "dist"

try:
    _VERSION = version("pharos")
except PackageNotFoundError:  # Vercel can import the source tree without installing the distribution.
    _VERSION = "0.2.0"

app = FastAPI(title="Pharos", version=_VERSION, description="Substitution decision tools: workbench API")
app.include_router(_pipeline_router)
app.add_middleware(APISafetyBoundary)
app.add_middleware(CORSMiddleware, allow_origins=cors_origins_from_env(), allow_methods=["*"], allow_headers=["*"])


def _tool_error_body(request: Request, body: dict[str, Any], code: str, status: int) -> dict[str, Any]:
    """Tool routes also say, in the same shape as a result, that no answer was given and a person must act."""
    if request.url.path.startswith("/api/tools/"):
        body["review"] = error_review(code, f"HTTP status {status}; correct the request or hand the case to a person.")
    return body


@app.exception_handler(RequestValidationError)
async def request_validation_error(request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        _tool_error_body(request, {"detail": make_error(ErrorCode.INVALID_INPUT, "The request does not match its input schema.")},
                         ErrorCode.INVALID_INPUT, 422),
        status_code=422,
    )


@app.exception_handler(PharosError)
async def domain_error(request: Request, exc: PharosError) -> JSONResponse:
    status = {ErrorCode.PERMISSION_DENIED: 403, ErrorCode.NOT_FOUND: 404}.get(exc.code, 400)
    return JSONResponse(_tool_error_body(request, {"detail": exc.to_dict()}, str(exc.code), status), status_code=status)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    body = _tool_error_body(request, {"detail": exc.detail}, f"HTTP_{exc.status_code}", exc.status_code)
    return JSONResponse(body, status_code=exc.status_code, headers=getattr(exc, "headers", None))

# ---------------------------------------------------------------- security
# Optional API-key/HMAC-bearer auth, RBAC, org isolation, rate limiting and CSRF. Everything defaults to
# off (local single-user mode). The private bearer-digest API in http_boundary.py stays the authority
# whenever it is configured: it has already authenticated the caller and scoped the tenant store.
_SECURITY_CTX = SecurityContext.from_env()


def get_security_context() -> SecurityContext:
    return _SECURITY_CTX


def configure_security(ctx: Optional[SecurityContext] = None) -> SecurityContext:
    global _SECURITY_CTX
    _SECURITY_CTX = ctx if ctx is not None else SecurityContext.from_env()
    return _SECURITY_CTX


class _MetricsCollector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = time.monotonic()
        self.requests_total = 0
        self.errors_total = 0
        self.latency_ms_sum = 0.0
        self.status_counts: dict[str, int] = {}

    def record(self, status_code: int, latency_ms: float) -> None:
        with self._lock:
            self.requests_total += 1
            self.errors_total += status_code >= 400
            self.latency_ms_sum += latency_ms
            self.status_counts[str(status_code)] = self.status_counts.get(str(status_code), 0) + 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            avg = (self.latency_ms_sum / self.requests_total) if self.requests_total else 0.0
            return {"requests_total": self.requests_total, "errors_total": self.errors_total,
                    "avg_latency_ms": round(avg, 3), "uptime_seconds": round(time.monotonic() - self.started_at, 3),
                    "status_counts": dict(self.status_counts)}


_METRICS = _MetricsCollector()


@app.middleware("http")
async def _security_and_metrics_middleware(request: Request, call_next: Any) -> Any:
    started = time.perf_counter()
    ctx = get_security_context()
    path = request.url.path

    def finish(resp: Any, status: int) -> Any:
        _METRICS.record(status, (time.perf_counter() - started) * 1000)
        if ctx.security_headers_enabled:
            for name, value in SECURITY_HEADERS.items():
                resp.headers.setdefault(name, value)
        return resp

    if ctx.rate_limit_enabled and path.startswith("/api/") and path not in {"/api/health", "/api/health/ready"}:
        # Keyed by peer address, never by a caller-chosen header, so rotating keys cannot evade the limit.
        decision = ctx.rate_limiter.allow(request.client.host if request.client else "unknown")
        if not decision.allowed:
            return finish(JSONResponse(_tool_error_body(request, {"detail": "Rate limit exceeded."}, "HTTP_429", 429), status_code=429,
                                       headers={"Retry-After": str(decision.retry_after_sec)}), 429)
    if (ctx.csrf_enabled and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and not request.headers.get("Authorization") and not request.headers.get("X-API-Key")):
        try:
            # Double submit: the cookie is mandatory, and must equal the signed header token.
            ctx.csrf.verify_token(request.headers.get("X-CSRF-Token"), request.cookies.get("pharos_csrf") or "")
        except SecurityError as exc:
            return finish(JSONResponse(_tool_error_body(request, {"detail": str(exc)}, f"HTTP_{exc.status_code}", exc.status_code),
                                       status_code=exc.status_code), exc.status_code)
    response = await call_next(request)
    return finish(response, response.status_code)


def _principal(authorization: Optional[str] = Header(default=None),
               x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")) -> AuthPrincipal:
    if core.has_request_store():
        # Authenticated and tenant-scoped by the private API boundary.
        return AuthPrincipal(subject="private-api", role="admin", org_id="default", auth_type="private_bearer")
    try:
        return get_security_context().authenticate(authorization=authorization, api_key=x_api_key)
    except SecurityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


def _require_perm(principal: AuthPrincipal, permission: str) -> None:
    try:
        check_permission(principal, permission)
    except SecurityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))


def _enforce_case_org(principal: AuthPrincipal, case_id: Optional[str]) -> bool:
    """Reject cross-organization access to an existing case. True if the case already existed."""
    if not case_id:
        return False
    st = core.get_store()
    existing_org = st.get_case_org(case_id)
    if existing_org is None:
        return False
    try:
        enforce_org_access(principal, existing_org)
    except SecurityError as exc:
        st.record_audit_event("case.access_denied", "case", case_id, actor=principal.subject, role=principal.role,
                              org_id=existing_org, case_id=case_id, outcome="denied",
                              details={"actor_org_id": principal.org_id})
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return True


def _assign_new_case_org(principal: AuthPrincipal, case_id: Optional[str], existed: bool) -> None:
    if not existed and case_id and principal.org_id not in {"default", "*"}:
        core.get_store().set_case_org(case_id, principal.org_id)


def _audit(principal: AuthPrincipal, action: str, resource_type: str, resource_id: str, *,
           case_id: Optional[str] = None, outcome: str = "success", details: Optional[dict[str, Any]] = None) -> None:
    core.get_store().record_audit_event(action, resource_type, resource_id, actor=principal.subject,
                                        role=principal.role, org_id=principal.org_id, case_id=case_id,
                                        outcome=outcome, details=details)


def _inside(path: Path, root: Path) -> bool:
    """True only if `path` is `root` or lies beneath it (a string prefix check would let a sibling like samples_evil through)."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _allowed(path: str) -> bool:
    return _inside(Path(path), SAMPLES)


def _guard(inp: CaseInput) -> CaseInput:
    """The web API only reads files under samples/. Uploaded files arrive as bytes, never as paths."""
    return core.restrict_file_access(inp, SAMPLES)


def _err(exc: Exception) -> HTTPException:
    if isinstance(exc, SubmittalInputError):
        return HTTPException(400, exc.detail)
    if isinstance(exc, DocumentLimitError):
        return HTTPException(413, make_error(ErrorCode.DOCUMENT_LIMIT, str(exc)))
    if isinstance(exc, InvalidDocumentContent):
        return HTTPException(400, make_error(ErrorCode.INVALID_INPUT, str(exc)))
    return HTTPException(409 if isinstance(exc, core.CaseVersionConflict) else 400, str(exc))


@dataclass(frozen=True)
class DemoHints:
    """Sample identity for a hosted demo whose function instances do not share /tmp."""

    sample: Optional[str] = None
    target: Optional[float] = None


def _demo_hints(
    x_pharos_sample: Optional[str] = Header(default=None, alias="X-Pharos-Sample"),
    x_pharos_target: Optional[str] = Header(default=None, alias="X-Pharos-Target"),
) -> DemoHints:
    target = None
    if x_pharos_target:
        try:
            target = float(x_pharos_target)
        except ValueError:
            pass
    return DemoHints(sample=x_pharos_sample, target=target)


def _demo_enabled() -> bool:
    return os.environ.get("PHAROS_DEMO_REHYDRATE") == "1" and "PHAROS_API_TOKEN_DIGESTS" not in os.environ


def _sample_target(case_id: str, prefix: str) -> Optional[float]:
    """Read an optional target from a UI case id such as ui-target-tradeoff-t4-123-456."""
    tail = case_id[len(prefix):]
    if not tail.startswith("t"):
        return None
    value = tail[1:].split("-", 1)[0]
    try:
        return float(value)
    except ValueError:
        return None


def _demo_package(case_id: Optional[str], hints: DemoHints) -> Optional[tuple[Path, Optional[float]]]:
    if not _demo_enabled() or not case_id:
        return None
    if hints.sample:
        pkg = (SAMPLES / hints.sample).resolve()
        if _inside(pkg, SAMPLES) and (pkg / "manifest.json").exists():
            return pkg, hints.target
    if not case_id.startswith("ui-"):
        return None
    for set_dir in sorted(SAMPLES.iterdir()):
        if not set_dir.is_dir():
            continue
        for pkg in sorted(set_dir.iterdir()):
            prefix = f"ui-{pkg.name}-"
            if case_id.startswith(prefix) and (pkg / "manifest.json").exists():
                return pkg, hints.target if hints.target is not None else _sample_target(case_id, prefix)
    return None


def _demo_input(inp: CaseInput, hints: DemoHints) -> CaseInput:
    """Attach a bundled sample when a fresh Vercel instance has not seen this case yet."""
    if (not _demo_enabled() or not inp.case_id or inp.package_dir or inp.documents
            or inp.revised_documents or core.get_store().case_exists(inp.case_id)):
        return inp
    found = _demo_package(inp.case_id, hints)
    if found is None:
        return inp
    pkg, target = found
    updates: dict[str, Any] = {"package_dir": str(pkg), "expected_version": None}
    if inp.recovery_target_weeks is None and target is not None:
        updates["recovery_target_weeks"] = target
    return inp.model_copy(update=updates)


def _ensure_demo_case(case_id: str, hints: DemoHints, *, decide: bool = False) -> None:
    if not _demo_enabled() or core.get_store().case_exists(case_id):
        return
    found = _demo_package(case_id, hints)
    if found is None:
        return
    pkg, target = found
    inp = CaseInput(case_id=case_id, package_dir=str(pkg),
                    recovery_target_weeks=hints.target if hints.target is not None else target)
    if decide:
        core.decide_and_ask(_guard(inp))
    else:
        with core.prepare_case(_guard(inp), core.get_store()):
            pass


def _project_facts(raw: Optional[str]) -> dict | None:
    if not raw:
        return None
    try:
        facts = json.loads(raw)
    except ValueError as exc:
        raise _err(exc)
    if not isinstance(facts, dict):
        raise HTTPException(400, "project_facts_json must be a JSON object")
    return facts


@app.get("/api/health")
def health() -> dict[str, Any]:
    from .server import mcp, tool_names

    return {"status": "ok", "tools": tool_names(mcp)}


@app.get("/api/health/ready")
def health_ready() -> JSONResponse:
    integrity = core.get_store().verify_integrity()
    return JSONResponse({"status": "ready" if integrity.get("ok") else "not_ready", "database": integrity},
                        status_code=200 if integrity.get("ok") else 503)


@app.get("/api/metrics")
def metrics(format: Optional[str] = Query(default=None)) -> Any:
    snap = _METRICS.snapshot()
    integrity = core.get_store().verify_integrity()
    snap["database"] = {"dialect": integrity.get("dialect"), "schema_version": integrity.get("schema_version"),
                        "tables": integrity.get("tables", {})}
    if format == "prometheus":
        lines = [
            "# HELP pharos_http_requests_total Total HTTP requests processed",
            "# TYPE pharos_http_requests_total counter",
            f"pharos_http_requests_total {snap['requests_total']}",
            "# HELP pharos_http_errors_total Total HTTP 4xx/5xx responses",
            "# TYPE pharos_http_errors_total counter",
            f"pharos_http_errors_total {snap['errors_total']}",
            "# HELP pharos_http_avg_latency_ms Average HTTP latency in milliseconds",
            "# TYPE pharos_http_avg_latency_ms gauge",
            f"pharos_http_avg_latency_ms {snap['avg_latency_ms']}",
            "# HELP pharos_cases_total Total persisted cases",
            "# TYPE pharos_cases_total gauge",
            f"pharos_cases_total {snap['database']['tables'].get('cases', 0)}",
        ]
        return PlainTextResponse("\n".join(lines) + "\n")
    return snap


@app.post("/api/tools/forecast-lead-time", response_model=ForecastResult)
def tool_forecast(request: ForecastRequest) -> ForecastResult:
    try:
        return review_forecast(request)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/import-project-schedule", response_model=ScheduleImportResult)
def tool_schedule_import(request: ScheduleImportRequest) -> ScheduleImportResult:
    return import_project_schedule(request)


@app.post("/api/tools/simulate-schedule-risk", response_model=MonteCarloResult)
def tool_schedule_simulation(request: ScheduleSimulationRequest) -> MonteCarloResult:
    try:
        return simulate_schedule_risk(request)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/discover-public-vendors", response_model=PublicVendorDiscoveryResult)
def tool_discover_public_vendors(
    inp: PublicVendorRequest, principal: AuthPrincipal = Depends(_principal),
) -> PublicVendorDiscoveryResult:
    _require_perm(principal, "read")
    return discover_public_vendors(inp)


@app.post("/api/tools/track-site-video", response_model=VideoPipelineResult)
def tool_track_site_video(
    inp: SiteVideoRequest, principal: AuthPrincipal = Depends(_principal),
) -> VideoPipelineResult:
    _require_perm(principal, "read")
    return track_site_video(inp.path, fps=inp.fps, context=inp.context)


@app.post("/api/tools/ingest-site-media", response_model=SiteMediaRecords)
def tool_ingest_site_media(
    inp: SiteMediaRequest, principal: AuthPrincipal = Depends(_principal),
) -> SiteMediaRecords:
    _require_perm(principal, "read")
    return ingest_site_media(inp)


@app.post("/api/tools/link-procurement-records", response_model=LinkResult)
def tool_record_links(request: LinkRequest) -> LinkResult:
    return link_procurement_records(request)


def _native_media_access(request: Request) -> MediaMode:
    mode = configured_media_mode()
    if mode == "disabled":
        return mode
    origin = request.headers.getlist("origin")
    if (
        (origin and origin != [str(request.base_url).rstrip("/")])
        or request.headers.get("sec-fetch-site") in {"cross-site", "same-site"}
    ):
        raise HTTPException(403, "Native media requires a same-origin browser request.")
    if mode == "private":
        if not core.has_request_store():
            raise HTTPException(403, "Native media requires the authenticated private API.")
    else:
        loopback = {"localhost", "127.0.0.1", "::1"}
        if request.client is None or request.client.host not in loopback or request.url.hostname not in loopback:
            raise HTTPException(403, "Local native media requires a direct same-origin loopback request.")
    return mode


@app.get("/api/media/capabilities", response_model=NativeMediaCapabilities)
def media_capabilities(request: Request) -> NativeMediaCapabilities:
    """Let the browser check permissions and provisioning before requesting microphone or camera access."""
    return native_media_capabilities(_native_media_access(request))


@app.post("/api/tools/ingest-jobsite-media", response_model=NativeMediaResult)
async def tool_ingest_jobsite_media(request: Request) -> NativeMediaResult:
    """Process one inline jobsite recording or selected video still for review."""
    if _native_media_access(request) == "disabled":
        raise HTTPException(503, "Native media is disabled.")
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "Send the media request as application/json.")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_MEDIA_JSON_BYTES:
            raise HTTPException(413, "Native media request exceeds the aggregate byte limit.")
        payload.extend(chunk)
    try:
        media_request = NativeMediaRequest.model_validate_json(payload)
    except ValidationError:
        # Do not reflect input bytes (or a transcription) in error bodies.
        raise HTTPException(422, "Use the native media schema with inline media bytes.") from None
    return await run_in_threadpool(ingest_jobsite_media, media_request)


class ForecastBacktestRequest(BaseModel):
    request: LeadTimeRequest
    test_from: date


@app.post("/api/planning/network")
def planning_network(inp: NetworkRequest) -> dict[str, Any]:
    """Evaluate an explicitly bounded, source-linked delivery network."""
    plans = [*inp.plans, *inp.risk_cases]
    estimated_work = sum(task.duration for task in inp.activities) * (1 + len(plans))
    estimated_work += sum(
        sum(change.duration or 0 for change in plan.changes)
        + sum(delay.days * len(delay.activities) for delay in plan.delays)
        for plan in plans
    )
    estimated_edges = sum(len(task.predecessors) for task in inp.activities)
    assignment_work = sum(len(task.resource_demand) for task in inp.activities) * (1 + len(plans))
    if (len(inp.activities) > 5_000 or estimated_work > 2_000_000 or estimated_edges > 50_000
            or len(inp.calendar.shutdowns) > 1_000 or assignment_work > 100_000):
        raise HTTPException(422, "Network exceeds the HTTP planning-work budget. Use a narrower model or run the local CLI.")
    try:
        return assess_network(inp)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/planning/level-resources")
def planning_level_resources(inp: LevelingRequest) -> dict[str, Any]:
    """Build a bounded feasible candidate, separate from calendar-only CPM."""
    try:
        return level_resources(inp)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/planning/lead-time")
def planning_lead_time(inp: LeadTimeRequest) -> dict[str, Any]:
    """Run the chronological historical estimator without retaining or forwarding the input."""
    if len(inp.history) > 1_000:
        raise HTTPException(422, "Use at most 1,000 historical rows through HTTP or run the local CLI.")
    try:
        return forecast_lead_time(inp)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/planning/lead-time/backtest")
def planning_lead_time_backtest(inp: ForecastBacktestRequest) -> dict[str, Any]:
    if len(inp.request.history) > 512:
        raise HTTPException(422, "Use at most 512 rows for HTTP backtesting or run the local CLI.")
    try:
        return backtest_lead_time(inp.request, inp.test_from)
    except ValueError as exc:
        raise _err(exc)


class ArrivalRequest(BaseModel):
    quoted_production_weeks: ProductionRange
    transit_weeks: WeekFact
    approval_week: WeekFact | None = None
    start: Literal["approval", "order"] = "approval"
    order_week: WeekFact | None = None
    comparable_observations: list[ComparableObservation] | None = None
    need_week: WeekFact | None = None


class ElevatorLoadRequest(BaseModel):
    section_kg: MassFact
    limit_kg: MassFact
    additional_load_kg: MassFact | None = None
    documented_gross_kg: MassFact | None = None


class DeliveryRiskRequest(BaseModel):
    po_lines: list[PurchaseOrderLine]
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact | None = None
    recovery_target_weeks: WeekFact | None = None


@app.post("/api/tools/estimate-arrival")
def tool_estimate_arrival(inp: ArrivalRequest) -> ArrivalResult:
    return estimate_arrival(
        quoted_production_weeks=inp.quoted_production_weeks,
        transit_weeks=inp.transit_weeks,
        approval_week=inp.approval_week,
        start=inp.start,
        order_week=inp.order_week,
        comparable_observations=inp.comparable_observations,
        need_week=inp.need_week,
    )


@app.post("/api/tools/check-elevator-load")
def tool_check_elevator_load(inp: ElevatorLoadRequest) -> WeightResult:
    return check_elevator_load(
        section_kg=inp.section_kg,
        limit_kg=inp.limit_kg,
        additional_load_kg=inp.additional_load_kg,
        documented_gross_kg=inp.documented_gross_kg,
    )


@app.post("/api/tools/assess-delivery-risk")
def tool_assess_delivery_risk(inp: DeliveryRiskRequest) -> DeliveryRiskResult:
    return assess_delivery_risk(
        po_lines=inp.po_lines,
        post_handoff_weeks=inp.post_handoff_weeks,
        required_handoff_week=inp.required_handoff_week,
        recovery_target_weeks=inp.recovery_target_weeks,
    )


@app.post("/api/tools/level-recovery-quote")
def tool_level_recovery_quote(inp: ScopeRequest) -> LeveledScope:
    try:
        return level_recovery_quote(inp.requirements, inp.offers, inp.base_price)
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/samples/commercial-bids")
def sample_commercial_bids() -> BidLevelRequest:
    return BidLevelRequest.model_validate_json((SAMPLES / "buyer" / "commercial-bids.json").read_bytes())


@app.post("/api/tools/assess-stage-path")
def tool_assess_stage_path(stages: list[Stage]) -> StagePlan:
    try:
        return assess_stage_path(stages)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/level-bids")
def tool_level_bids(inp: BidLevelRequest) -> LeveledBids:
    try:
        return level_bids(inp)
    except ValueError as exc:
        raise _err(exc)


@app.post("/api/tools/preview-expedite")
def tool_preview_expedite(inp: ExpediteIntake) -> QuotePreview:
    return preview_expedite(inp)


@app.get("/api/samples/vendor-discovery")
def sample_vendor_discovery() -> VendorDiscoveryRequest:
    return VendorDiscoveryRequest.model_validate_json((SAMPLES / "vendor" / "discovery-request.json").read_bytes())


@app.post("/api/tools/discover-vendors")
def tool_discover_vendors(inp: VendorDiscoveryRequest) -> VendorDiscoveryResult:
    return discover_vendors(inp)


@app.get("/api/samples/vendor-prequalification")
def sample_vendor_prequalification() -> PrequalificationRequest:
    return PrequalificationRequest.model_validate_json((SAMPLES / "vendor" / "prequalification-request.json").read_bytes())


@app.post("/api/tools/prequalify-vendor")
def tool_prequalify_vendor(inp: PrequalificationRequest) -> VendorPrequalification:
    return prequalify_vendor(inp)


@app.post("/api/cases/{case_id}/expedites")
def tool_import_expedite(case_id: str, inp: ExpediteImport,
                        hints: DemoHints = Depends(_demo_hints),
                        principal: AuthPrincipal = Depends(_principal)):
    _require_perm(principal, "write")
    existed = _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints, decide=True)
    try:
        res = core.import_expedite(case_id, inp)
        _assign_new_case_org(principal, case_id, existed)
        _audit(principal, "case.import_expedite", "case", case_id, case_id=case_id)
        return res
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/samples")
def samples() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for set_dir in sorted(SAMPLES.iterdir() if SAMPLES.exists() else []):
        if not set_dir.is_dir():
            continue
        for pkg in sorted(set_dir.iterdir()):
            mf = pkg / "manifest.json"
            if not mf.exists():
                continue
            m = json.loads(mf.read_text(encoding="utf-8"))
            out.append({
                "id": f"{set_dir.name}/{pkg.name}", "set": set_dir.name, "name": pkg.name, "title": m.get("title"),
                "recovery_target_weeks": m.get("recovery_target_weeks"),
                "documents": [d["role"] for d in m.get("documents", [])],
                "revisions": [r["label"] for r in m.get("revisions", [])],
            })
    return out


@app.post("/api/tools/compare")
def tool_compare(inp: CaseInput, hints: DemoHints = Depends(_demo_hints),
                 principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, inp.case_id)
    try:
        return core.compare_substitution(_guard(_demo_input(inp, hints))).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/screen")
def tool_screen(inp: CaseInput, hints: DemoHints = Depends(_demo_hints),
                principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, inp.case_id)
    try:
        return core.screen_consequences(_guard(_demo_input(inp, hints))).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/check-submittal")
def tool_check_submittal(inp: CaseInput, hints: DemoHints = Depends(_demo_hints),
                         principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, inp.case_id)
    try:
        return core.check_submittal(_guard(_demo_input(inp, hints))).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/find-alternatives")
def tool_find_alternatives(inp: FindAlternativesInput, hints: DemoHints = Depends(_demo_hints),
                           principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, inp.case_id)
    try:
        return core.find_alternatives(_guard(_demo_input(inp, hints)), public_catalogue=inp.public_catalogue).model_dump(mode="json")
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/tools/decide")
def tool_decide(inp: CaseInput, hints: DemoHints = Depends(_demo_hints),
                idempotency_keys: Optional[list[str]] = Header(default=None, alias="Idempotency-Key"),
                principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "decide")
    existed = _enforce_case_org(principal, inp.case_id)
    key = None
    if idempotency_keys is not None:
        if not core.has_request_store():
            raise HTTPException(400, {"code": "private_idempotency_required"})
        if len(idempotency_keys) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", idempotency_keys[0]):
            raise HTTPException(400, {"code": "invalid_idempotency_key"})
        if not inp.case_id or inp.expected_version is None:
            raise HTTPException(400, {"code": "missing_case_version_for_idempotency"})
        key = idempotency_keys[0]
    try:
        res = core.decide_and_ask(_guard(_demo_input(inp, hints)), idempotency_key=key).model_dump(mode="json")
        if res.get("case_id"):
            _assign_new_case_org(principal, res["case_id"], existed)
            _audit(principal, "case.decide", "case", res["case_id"], case_id=res["case_id"])
        return res
    except core.RecoveryKeyConflict:
        raise HTTPException(409, {"code": "idempotency_conflict"}) from None
    except RecoveryReceiptLimit:
        raise HTTPException(422, {"code": "idempotency_limit"}) from None
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/from-sample")
def from_sample(sample_id: str = Form(...), case_id: Optional[str] = Form(None), recovery_target_weeks: Optional[float] = Form(None), project_facts_json: Optional[str] = Form(None),
                principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "decide")
    existed = _enforce_case_org(principal, case_id)
    pkg = (SAMPLES / sample_id).resolve()
    if not _inside(pkg, SAMPLES) or not (pkg / "manifest.json").exists():
        raise HTTPException(404, "unknown sample package")
    inp = CaseInput(package_dir=str(pkg), case_id=case_id, recovery_target_weeks=recovery_target_weeks,
                    project_facts=_project_facts(project_facts_json))
    try:
        res = core.decide_and_ask(_guard(inp)).model_dump(mode="json")
        if res.get("case_id"):
            _assign_new_case_org(principal, res["case_id"], existed)
            _audit(principal, "case.from_sample", "case", res["case_id"], case_id=res["case_id"],
                   details={"sample_id": sample_id})
        return res
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/{case_id}/apply-sample-revision")
def apply_sample_revision(case_id: str, sample_id: str = Form(...), label: str = Form(...),
                          expected_version: Optional[int] = Form(None, ge=0),
                          hints: DemoHints = Depends(_demo_hints),
                          principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "decide")
    _enforce_case_org(principal, case_id)
    pkg = (SAMPLES / sample_id).resolve()
    if not _inside(pkg, SAMPLES) or not (pkg / "manifest.json").exists():
        raise HTTPException(404, "unknown sample package")
    try:
        manifest, _ = core.load_manifest(str(pkg), SAMPLES)
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)
    rev = next((r for r in manifest.get("revisions", []) if r["label"] == label), None)
    if rev is None:
        raise HTTPException(404, "unknown revision")
    _ensure_demo_case(case_id, hints, decide=True)
    if not core.get_store().case_exists(case_id):
        raise HTTPException(404, "unknown case")
    docs = [DocumentInput(**{**d, "path": str(pkg / d["path"])}) for d in rev["documents"]]
    try:
        inp = CaseInput(case_id=case_id, revised_documents=docs, expected_version=expected_version)
        res = core.decide_and_ask(_guard(inp)).model_dump(mode="json")
        _audit(principal, "case.apply_revision", "case", case_id, case_id=case_id, details={"label": label})
        return res
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/upload")
async def upload(
    files: list[UploadFile] = File(...),
    roles: str = Form(...),
    revisions: Optional[str] = Form(None),
    case_id: Optional[str] = Form(None),
    recovery_target_weeks: Optional[float] = Form(None),
    project_facts_json: Optional[str] = Form(None),
    principal: AuthPrincipal = Depends(_principal),
) -> Any:
    _require_perm(principal, "decide")
    existed = _enforce_case_org(principal, case_id)
    role_list = [r.strip() for r in roles.split(",")]
    rev_list = [r.strip() or None for r in revisions.split(",")] if revisions else [None] * len(files)
    if len(files) > 5 or len(set(role_list)) != len(role_list) or (revisions is not None and len(rev_list) != len(files)):
        raise HTTPException(400, "Provide at most one file per role and one revision per file when revisions are supplied.")
    if len(role_list) != len(files):
        raise HTTPException(400, "give one role per file (comma separated, in file order)")
    docs: list[DocumentInput] = []
    for f, role, rev in zip(files, role_list, rev_list + [None] * len(files)):
        if role not in {"spec", "original", "alternate", "logistics", "schedule"}:
            raise HTTPException(400, f"unknown role '{role}'")
        data = await f.read(MAX_DOCUMENT_BYTES + 1)
        if len(data) > MAX_DOCUMENT_BYTES:
            raise HTTPException(413, "Document exceeds the file size limit.")
        docs.append(DocumentInput(role=role, content_base64=base64.b64encode(data).decode("ascii"), name=f.filename, revision=rev))  # type: ignore[arg-type]
    facts = _project_facts(project_facts_json)
    inp = CaseInput(case_id=case_id, documents=docs, project_facts=facts, recovery_target_weeks=recovery_target_weeks)
    try:
        res = core.decide_and_ask(_guard(inp)).model_dump(mode="json")
        if res.get("case_id"):
            _assign_new_case_org(principal, res["case_id"], existed)
            _audit(principal, "case.upload", "case", res["case_id"], case_id=res["case_id"],
                   details={"roles": role_list})
        return res
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.post("/api/cases/{case_id}/revise")
async def revise(case_id: str, file: UploadFile = File(...), role: str = Form("alternate"),
                 revision: Optional[str] = Form(None), expected_version: Optional[int] = Form(None, ge=0),
                 hints: DemoHints = Depends(_demo_hints),
                 principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "decide")
    _enforce_case_org(principal, case_id)
    if role not in {"spec", "original", "alternate", "logistics", "schedule"}:
        raise HTTPException(400, f"unknown role '{role}'")
    _ensure_demo_case(case_id, hints, decide=True)
    data = await file.read(MAX_DOCUMENT_BYTES + 1)
    if len(data) > MAX_DOCUMENT_BYTES:
        raise HTTPException(413, "Document exceeds the file size limit.")
    doc = DocumentInput(role=role, content_base64=base64.b64encode(data).decode("ascii"), name=file.filename, revision=revision)  # type: ignore[arg-type]
    try:
        inp = CaseInput(case_id=case_id, revised_documents=[doc], expected_version=expected_version)
        res = core.decide_and_ask(_guard(inp)).model_dump(mode="json")
        _audit(principal, "case.revise", "case", case_id, case_id=case_id, details={"role": role})
        return res
    except (ValueError, FileNotFoundError) as exc:
        raise _err(exc)


@app.get("/api/cases")
def list_cases(principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    if get_security_context().auth_required or principal.auth_type not in {"anonymous", "private_bearer"}:
        return core.get_store().list_cases(org_id=None if principal.org_id == "*" else principal.org_id)
    return core.get_store().list_cases()


@app.get("/api/cases/{case_id}")
def get_case(case_id: str, hints: DemoHints = Depends(_demo_hints),
             principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints, decide=True)
    st = core.get_store()
    with st.transaction(write=False):
        latest = st.latest_decision(case_id)
        if latest is None:
            raise HTTPException(404, "no decision for this case yet")
        history = st.history(case_id)
        latest["history"] = history
        return {"decision": latest, "history": history, "document_revisions": st.document_revisions(case_id)}


@app.get("/api/cases/{case_id}/deletion-preview")
def deletion_preview(case_id: str, principal: AuthPrincipal = Depends(_principal)) -> Any:
    if not core.has_request_store():
        raise HTTPException(403, "Case deletion requires the authenticated private API.")
    _require_perm(principal, "delete")
    _enforce_case_org(principal, case_id)
    fingerprint = core.get_store().case_deletion_fingerprint(case_id)
    if fingerprint is None:
        raise HTTPException(404, "unknown case")
    return JSONResponse({"case_id": case_id, "operation": "delete_current_case_and_its_documents_and_history",
                         "retains": ["backups", "external exports"]}, headers={"ETag": f'"{fingerprint}"'})


@app.delete("/api/cases/{case_id}", status_code=204, response_class=Response)
def delete_private_case(case_id: str, if_match: Optional[str] = Header(default=None),
                        principal: AuthPrincipal = Depends(_principal)) -> Response:
    if not core.has_request_store():
        raise HTTPException(403, "Case deletion requires the authenticated private API.")
    _require_perm(principal, "delete")
    _enforce_case_org(principal, case_id)
    if not if_match or not re.fullmatch(r'"[0-9a-f]{64}"', if_match):
        raise HTTPException(428, "Supply the current deletion preview ETag as If-Match.")
    result = core.get_store().delete_case(case_id, if_match[1:-1])
    if result == "not_found":
        raise HTTPException(404, "unknown case")
    if result == "stale":
        raise HTTPException(412, "Case content changed. Review a new deletion preview.")
    return Response(status_code=204)


class ClarificationUpdate(BaseModel):
    question: str
    party: str
    sent: bool


@app.get("/api/cases/{case_id}/clarifications")
def get_clarifications(case_id: str, hints: DemoHints = Depends(_demo_hints),
                       principal: AuthPrincipal = Depends(_principal)) -> Any:
    """The clarification queue of the latest decision, with the saved sent/not-sent state of each question."""
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints, decide=True)
    st = core.get_store()
    latest = st.latest_decision(case_id)
    if latest is None:
        raise HTTPException(404, "no decision for this case yet")
    state = st.clarification_state(case_id)
    out = []
    for party, key in (("Vendor", "vendor_questions"), ("Engineer of record", "engineer_questions"), ("Readable copy", "readable_copy_requests")):
        for q in latest.get(key, []):
            k = st.question_key(q)
            out.append({"qkey": k, "party": party, "question": q, "sent": state.get(k, False)})
    return out


@app.post("/api/cases/{case_id}/clarifications")
def update_clarification(case_id: str, body: ClarificationUpdate,
                        hints: DemoHints = Depends(_demo_hints),
                        principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "write")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints, decide=True)
    st = core.get_store()
    if not st.case_exists(case_id):
        raise HTTPException(404, "unknown case")
    res = st.set_clarification(case_id, body.question, body.party, body.sent)
    _audit(principal, "case.clarification", "clarification", res["qkey"], case_id=case_id, details={"sent": body.sent})
    return res


@app.get("/api/cases/{case_id}/versions/{version}")
def get_version(case_id: str, version: int, hints: DemoHints = Depends(_demo_hints),
                principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints, decide=True)
    d = core.get_store().get_decision(case_id, version)
    if d is None:
        raise HTTPException(404, "unknown version")
    return d


@app.get("/api/cases/{case_id}/compare")
def case_compare(case_id: str, hints: DemoHints = Depends(_demo_hints),
                 principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints)
    try:
        return core.compare_substitution(CaseInput(case_id=case_id)).model_dump(mode="json")
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/cases/{case_id}/screen")
def case_screen(case_id: str, hints: DemoHints = Depends(_demo_hints),
                principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    _ensure_demo_case(case_id, hints)
    try:
        return core.screen_consequences(CaseInput(case_id=case_id)).model_dump(mode="json")
    except ValueError as exc:
        raise _err(exc)


@app.get("/api/cases/{case_id}/page")
def case_page(case_id: str, sha: str, page: int, hints: DemoHints = Depends(_demo_hints),
              document: str | None = None, role: Role | None = None, revision: str | None = None,
              principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "read")
    _enforce_case_org(principal, case_id)
    if principal.max_page is not None and page > principal.max_page:
        raise HTTPException(403, f"Page {page} exceeds caller's page access limit ({principal.max_page}).")
    source = None
    if any(value is not None for value in (document, role, revision)):
        if not document or role is None or revision is None:
            raise HTTPException(400, "Provide document, role and revision together; use an empty revision for an unlabelled source.")
        source = PageSource(document, role, revision or None)
    _ensure_demo_case(case_id, hints)
    try:
        result = core.get_store().get_page(case_id, sha, page, source=source)
    except AmbiguousEvidenceSource as exc:
        raise HTTPException(409, str(exc)) from exc
    if result is None:
        raise HTTPException(404, "page not found")
    try:
        check_document_access(principal, doc_role=str(result["role"]), page=page)
    except SecurityError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    return result


@app.get("/api/cases/{case_id}/audit")
def case_audit(case_id: str, limit: int = Query(default=100, ge=1, le=1000),
               principal: AuthPrincipal = Depends(_principal)) -> Any:
    _require_perm(principal, "audit")
    _enforce_case_org(principal, case_id)
    st = core.get_store()
    if not st.case_exists(case_id):
        raise HTTPException(404, "unknown case")
    org_filter = None if principal.org_id == "*" else principal.org_id
    return {"case_id": case_id, "events": st.list_audit_events(case_id, org_id=org_filter, limit=limit)}


register_extended_api_routes(app)


def _current_ui_asset(suffix: str) -> Optional[Path]:
    """Find the entry asset named by the current build.

    A browser can keep an old index.html after a deploy. That HTML points at a
    content-hashed bundle that no longer exists. Serving the current entry from
    the stale URL keeps the workbench usable until the HTML cache refreshes.
    """
    index = UI_DIST / "index.html"
    if not index.is_file():
        return None
    match = re.search(rf"/assets/(index-[A-Za-z0-9_-]+\.{suffix})", index.read_text(encoding="utf-8"))
    if match is None:
        return None
    asset = UI_DIST / "assets" / match.group(1)
    return asset if asset.is_file() else None


if UI_DIST.exists():
    @app.get("/assets/index-{name}.js", include_in_schema=False)
    def legacy_asset_js(name: str) -> Any:
        requested = UI_DIST / "assets" / f"index-{name}.js"
        asset = requested if requested.is_file() else _current_ui_asset("js")
        if asset is None:
            raise HTTPException(404, "asset not found")
        return FileResponse(asset, media_type="text/javascript",
                            headers={"Cache-Control": "public, max-age=0, must-revalidate"})

    @app.get("/assets/index-{name}.css", include_in_schema=False)
    def legacy_asset_css(name: str) -> Any:
        requested = UI_DIST / "assets" / f"index-{name}.css"
        asset = requested if requested.is_file() else _current_ui_asset("css")
        if asset is None:
            raise HTTPException(404, "asset not found")
        return FileResponse(asset, media_type="text/css",
                            headers={"Cache-Control": "public, max-age=0, must-revalidate"})

    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Any:
        f = (UI_DIST / path).resolve()
        if path and _inside(f, UI_DIST) and f.is_file():
            return FileResponse(f)
        return FileResponse(UI_DIST / "index.html", headers={"Cache-Control": "no-store"})
else:

    @app.get("/", include_in_schema=False)
    def root() -> Any:
        return JSONResponse({"service": "pharos", "ui": "not built (run: make ui)", "docs": "/docs"})


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="pharos-api")
    ap.add_argument("--host", default=os.environ.get("PHAROS_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PHAROS_PORT", "8000")))
    args = ap.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
