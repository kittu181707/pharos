"""The Pharos MCP server: independently callable specialists and a recovery brief.

Document tools (check_submittal, find_alternatives, screen_consequences, compare_substitution, recovery_brief)
read files and cite page and quote. Calculation tools (assess_delivery_risk, estimate_arrival, check_elevator_load)
take sourced numbers and need no documents. The quote leveler takes structured scope and prices.
All call the same core as the API and the workbench.

Run over stdio (default):   python -m pharos.server
Run over HTTP:              python -m pharos.server --http --port 8808
No network is needed at run time; it can be deployed privately.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import threading
import time
from pathlib import Path
from datetime import date
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import core
from .bids import level_bids
from .checks import check_elevator_load, estimate_arrival
from .quote_intake import preview_expedite
from .schedule import assess_delivery_risk
from .scope import level_recovery_quote
from .stages import assess_stage_path
from .vendors import (PrequalificationRequest, PrequalificationRequirements, VendorDiscoveryRequest,
                      VendorDiscoveryResult, VendorPacket, VendorPrequalification, VendorRegistryEntry,
                      discover_vendors, prequalify_vendor)
from .schemas import CaseInput, DocumentInput

INSTRUCTIONS = (
    "Pharos is a recovery-plan pre-screen for equipment substitutions (transformers and switchgear first), with 14 tools across seven specialist jobs. Callable specialists: "
    "check_submittal (does a supplier submittal meet the buyer spec, requirement by requirement), "
    "compare_substitution (which documented fields changed and what the supplier never supplied), "
    "find_alternatives (which models in a library the caller supplies could meet the spec), "
    "screen_consequences (what each documented change does to a project constraint), "
    "check_elevator_load (does one lift clear its documented payload limit), "
    "assess_delivery_risk (how many project weeks a changed date really recovers, across every PO line needed together), "
    "estimate_arrival (a sourced on-site range and an empirical upper bound when comparable history is sufficient), "
    "assess_stage_path (the sourced completion critical path after the equipment handoff), "
    "level_recovery_quote (compare a structured quote against sourced scope requirements), "
    "level_bids (compare itemized vendor bids, audit subtotals, and flag unresolved scope), "
    "preview_expedite (show the exact readiness, price, validity and conditions in a pasted quote for review), "
    "discover_vendors (rank vendors from a sourced registry the caller supplies, never an open-market guess), "
    "prequalify_vendor (score a supplied vendor packet on licensing, insurance, safety, financial, legal and capacity evidence), "
    "recovery_brief runs the document path end to end and returns options, ranking, recommendation and drafted questions. "
    "Every finding is labelled conclusive, cleared (that one constraint only), needs_engineer, not_stated or could_not_read with page and quote evidence. "
    "Pharos never approves engineering and never invents a vendor, a price or a date; open items become questions."
)

MCP_SERVER_VERSION = "0.3.0"
MCP_SCHEMA_VERSION = "2025-03-26"

mcp = FastMCP("Pharos", instructions=INSTRUCTIONS)
mcp._mcp_server.version = MCP_SERVER_VERSION
_file_root: Path | None = None


def get_server_metadata() -> dict[str, Any]:
    """Return explicit MCP server and schema version metadata."""
    return {
        "name": "Pharos",
        "version": MCP_SERVER_VERSION,
        "schema_version": MCP_SCHEMA_VERSION,
        "tools_count": 14,
    }


def format_error(
    code: str,
    message: str,
    action: str,
    *,
    retryable: bool = False,
    details: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build a standardized, actionable structured error payload (T10.14)."""
    return {
        "error": {
            "code": code,
            "message": message,
            "action": action,
            "retryable": retryable,
            "details": details or {},
            "server_version": MCP_SERVER_VERSION,
        }
    }


def _raise_structured_tool_error(exc: Exception) -> None:
    if isinstance(exc, core.CaseVersionConflict):
        payload = format_error(
            "CASE_VERSION_CONFLICT",
            str(exc),
            "Reload the latest case decision to obtain the current version and retry with expected_version.",
            retryable=True,
        )
    elif isinstance(exc, ValueError):
        payload = format_error(
            "INVALID_INPUT",
            str(exc),
            "Verify the supplied document roles, paths, and required parameters, then retry.",
            retryable=False,
        )
    else:
        payload = format_error(
            "INTERNAL_ERROR",
            f"{type(exc).__name__}: {exc}",
            "Inspect the input payload or server logs and retry.",
            retryable=True,
        )
    raise ValueError(json.dumps(payload)) from exc


def discover_vendors_tool(
    category: str,
    capabilities: list[str] | None = None,
    certifications: list[str] | None = None,
    location: str | None = None,
    max_candidates: int = 10,
    registry: list[VendorRegistryEntry] | None = None,
    as_of: date | None = None,
) -> VendorDiscoveryResult:
    """Rank only vendors in a registry the caller supplies. Each shortlist claim needs a source URL, a retrieval date and a quote. Never searches the open market."""
    return discover_vendors(VendorDiscoveryRequest(
        category=category,
        as_of=as_of,
        capabilities=capabilities or [],
        certifications=certifications or [],
        location=location,
        max_candidates=max_candidates,
        registry=registry or [],
    ))


def prequalify_vendor_tool(
    packet: VendorPacket,
    requirements: PrequalificationRequirements,
) -> VendorPrequalification:
    """Score a supplied vendor packet on legal, licensing, insurance, safety, financial, litigation and capacity evidence. Missing evidence is needs_data, never a pass."""
    return prequalify_vendor(PrequalificationRequest(packet=packet, requirements=requirements))


mcp.add_tool(assess_delivery_risk, structured_output=True)
mcp.add_tool(assess_stage_path, structured_output=True)
mcp.add_tool(estimate_arrival, structured_output=True)
mcp.add_tool(check_elevator_load, structured_output=True)
mcp.add_tool(level_recovery_quote, structured_output=True)
mcp.add_tool(level_bids, structured_output=True)
mcp.add_tool(preview_expedite, structured_output=True)
mcp.add_tool(discover_vendors_tool, name="discover_vendors", structured_output=True)
mcp.add_tool(prequalify_vendor_tool, name="prequalify_vendor", structured_output=True)


def _input(
    case_id: Optional[str],
    package_dir: Optional[str],
    documents: Optional[list[dict[str, Any]]],
    revised_documents: Optional[list[dict[str, Any]]],
    project_facts: Optional[dict[str, Any]],
    recovery_target_weeks: Optional[float],
    library_dir: Optional[str] = None,
    offered_model: Optional[str] = None,
    expected_version: Optional[int] = None,
) -> CaseInput:
    inp = CaseInput(
        case_id=case_id,
        package_dir=package_dir,
        documents=[DocumentInput(**d) for d in (documents or [])],
        revised_documents=[DocumentInput(**d) for d in (revised_documents or [])],
        project_facts=project_facts,
        recovery_target_weeks=recovery_target_weeks,
        library_dir=library_dir,
        offered_model=offered_model,
        expected_version=expected_version,
    )
    return core.restrict_file_access(inp, _file_root) if _file_root is not None else inp


_DOC_HELP = (
    "documents: list of {role, path | text | content_base64, name?, revision?}. role is one of "
    "spec (buyer specification), original (baseline equipment documents), alternate (supplier submittal), "
    "logistics (delivery and room constraints), schedule (JSON project schedule), library (datasheet or CSV catalogue to search)."
)

_COMPARE_SUBSTITUTION_DOC = (
    "Compare the buyer's spec, the original equipment documents and the alternate submittal.\n\n    Returns, for a defined set of transformer/generator fields, each value with model, revision, page, quote and\n    units, marks every field documented / not_stated / could_not_read / conflicting, lists documented differences\n    (changed vs original, deviates from spec), and lists what the supplier never supplied."
)

_SCREEN_CONSEQUENCES_DOC = (
    'Link each documented change to a specific project constraint and label it.\n\n    Physical checks: heaviest shipping section vs freight elevator, weight per area vs floor limit, dimensions vs\n    door and overhead clearance, heat loss vs cooling allowance. Electrical: an impedance (or generator reactance)\n    change returns needs_engineer with a drafted question; no electrical clearance or arc-flash number is issued.\n    project_facts may supply constraints directly: elevator_capacity_kg, slab_limit_kg_m2, door_width_mm,\n    door_height_mm, ceiling_clearance_mm, cooling_capacity_kw.'
)

_DECIDE_AND_ASK_DOC = (
    "Assess the best schedule plan, substitute alone, and buying action separately. The baseline and proposed plan expose hard deadline and requested recovery status, per-line actions, and schedule follow-up. The legacy answer and milestone still describe substitution alone. Prepare the buyer's questions.\n\n    Compares baseline and alternate dates at the same project milestone, names the controlling item, states the\n    maximum recoverable weeks and the conditions behind it, says what else must be ready to hit the target\n    (answer: yes / only_if / no_not_alone / no / needs_data), reports costs only when a quote or documented\n    estimate backs them, and returns drafted vendor, engineer and readable-copy questions. Pass revised_documents\n    with the same case_id to update the same decision; the result includes a diff against the previous version.\n    The schedule comes from a 'schedule' JSON document or project_facts['schedule']."
)


@mcp.tool(description=_COMPARE_SUBSTITUTION_DOC + " " + _DOC_HELP)
def compare_substitution(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    try:
        res = core.compare_substitution(_input(case_id, package_dir, documents, revised_documents, project_facts, None))
        return res.model_dump(mode="json")
    except Exception as exc:
        _raise_structured_tool_error(exc)


@mcp.tool(description=_SCREEN_CONSEQUENCES_DOC + " " + _DOC_HELP)
def screen_consequences(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    try:
        res = core.screen_consequences(_input(case_id, package_dir, documents, revised_documents, project_facts, None))
        return res.model_dump(mode="json")
    except Exception as exc:
        _raise_structured_tool_error(exc)


@mcp.tool(name="recovery_brief", description=_DECIDE_AND_ASK_DOC + " " + _DOC_HELP)
def recovery_brief(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    recovery_target_weeks: Optional[float] = None,
    expected_version: Optional[int] = None,
) -> dict[str, Any]:
    try:
        inp = _input(case_id, package_dir, documents, revised_documents, project_facts, recovery_target_weeks,
                     expected_version=expected_version)
        res = core.decide_and_ask(inp)
        return res.model_dump(mode="json")
    except Exception as exc:
        _raise_structured_tool_error(exc)


_CHECK_SUBMITTAL_DOC = (
    "Check a supplier submittal against the buyer's specification, requirement by requirement.\n\n    Needs a 'spec' and an 'alternate' document. Each requirement returns complies / deviates / missing / unreadable / conflicting, "
    "with the requirement and the submittal value quoted from their pages. 'missing' says which pages were searched for what; an unreadable page is never reported as missing. "
    "offered_model selects the column when the submittal is a multi-model table."
)

_FIND_ALTERNATIVES_DOC = (
    "Search a library the caller supplies for models that could meet the buyer's requirements.\n\n    Needs a 'spec' document and library documents (role 'library', or library_dir with PDF/TXT/CSV files). "
    "Each candidate is checked with the same logic as check_submittal and cited on both sides. Returns supported / needs_confirmation / falls_short, ranked; "
    "none_supported is true when nothing in the library qualifies. A library listing is not stock, an offer or a certified equivalent, and nothing is ever generated."
)


@mcp.tool(description=_CHECK_SUBMITTAL_DOC + " " + _DOC_HELP)
def check_submittal(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    offered_model: Optional[str] = None,
) -> dict[str, Any]:
    try:
        res = core.check_submittal(_input(case_id, package_dir, documents, revised_documents, project_facts, None, None, offered_model))
        return res.model_dump(mode="json")
    except Exception as exc:
        _raise_structured_tool_error(exc)


@mcp.tool(description=_FIND_ALTERNATIVES_DOC + " " + _DOC_HELP)
def find_alternatives(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    library_dir: Optional[str] = None,
    max_candidates: int = 10,
) -> dict[str, Any]:
    try:
        res = core.find_alternatives(_input(case_id, package_dir, documents, None, project_facts, None, library_dir), max_candidates=max_candidates)
        return res.model_dump(mode="json")
    except Exception as exc:
        _raise_structured_tool_error(exc)


class IdempotencyStore:
    """Thread-safe TTL store for Idempotency-Key deduplication on mutating MCP HTTP calls."""

    def __init__(self, ttl_s: float = 300.0) -> None:
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, str, int, dict[str, str], bytes]] = {}

    def lookup(self, key: str, fingerprint: str) -> tuple[str, Optional[tuple[int, dict[str, str], bytes]]]:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, (ts, *_) in self._entries.items() if now - ts > self.ttl_s]
            for k in expired:
                del self._entries[k]
            entry = self._entries.get(key)
            if entry is None:
                return "miss", None
            _, fp, status, headers, body = entry
            if fp != fingerprint:
                return "conflict", None
            return "hit", (status, headers, body)

    def save(self, key: str, fingerprint: str, status: int, headers: dict[str, str], body: bytes) -> None:
        with self._lock:
            self._entries[key] = (time.monotonic(), fingerprint, status, headers, body)


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Require Authorization: Bearer <token> when PHAROS_MCP_AUTH_TOKEN is configured."""

    def __init__(self, app: Any, auth_token: Optional[str] = None) -> None:
        super().__init__(app)
        self._explicit_token = auth_token

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        expected = self._explicit_token if self._explicit_token is not None else os.environ.get("PHAROS_MCP_AUTH_TOKEN", "")
        if expected:
            auth_header = request.headers.get("authorization", "")
            prefix = "Bearer "
            if not auth_header.startswith(prefix) or not hmac.compare_digest(auth_header[len(prefix):], expected):
                return JSONResponse(
                    status_code=401,
                    content=format_error(
                        "UNAUTHORIZED",
                        "Missing or invalid bearer token for Pharos MCP HTTP endpoint.",
                        "Provide header 'Authorization: Bearer <PHAROS_MCP_AUTH_TOKEN>' and retry.",
                        retryable=False,
                    ),
                )
        return await call_next(request)


class IdempotencyMiddleware(BaseHTTPMiddleware):
    """Deduplicate mutating POST calls carrying an Idempotency-Key header."""

    def __init__(self, app: Any, store: Optional[IdempotencyStore] = None) -> None:
        super().__init__(app)
        self.store = store or IdempotencyStore()

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        idem_key = request.headers.get("idempotency-key")
        if request.method != "POST" or not idem_key:
            return await call_next(request)

        body = await request.body()
        fingerprint = hashlib.sha256(f"{request.method}:{request.url.path}:".encode() + body).hexdigest()
        outcome, cached = self.store.lookup(idem_key, fingerprint)
        if outcome == "conflict":
            return JSONResponse(
                status_code=409,
                content=format_error(
                    "IDEMPOTENCY_CONFLICT",
                    f"Idempotency-Key {idem_key!r} was already used with a different request payload.",
                    "Generate a fresh Idempotency-Key for a new request payload.",
                    retryable=False,
                ),
            )
        if outcome == "hit" and cached is not None:
            status, headers, cached_body = cached
            replay_headers = {**headers, "X-Idempotency-Replayed": "true"}
            replay_headers.pop("content-length", None)
            return Response(content=cached_body, status_code=status, headers=replay_headers)

        async def _receive() -> dict[str, Any]:
            return {"type": "http.request", "body": body, "more_body": False}

        rebuilt_request = Request(request.scope, _receive)
        resp = await call_next(rebuilt_request)
        resp_body = b""
        async for chunk in resp.body_iterator:
            resp_body += chunk
        resp_headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
        if resp.status_code < 500:
            self.store.save(idem_key, fingerprint, resp.status_code, resp_headers, resp_body)
        return Response(content=resp_body, status_code=resp.status_code, headers=resp_headers)


def build_http_app(
    auth_token: Optional[str] = None,
    idempotency_ttl_s: float = 300.0,
) -> Any:
    """Build the Streamable HTTP ASGI app with Bearer auth and Idempotency-Key middleware."""
    app = mcp.streamable_http_app()
    app.add_middleware(IdempotencyMiddleware, store=IdempotencyStore(ttl_s=idempotency_ttl_s))
    app.add_middleware(BearerAuthMiddleware, auth_token=auth_token)
    return app


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(prog="pharos-mcp", description="Pharos MCP server")
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8808)
    args = ap.parse_args(argv)
    if args.http:
        import uvicorn

        global _file_root
        _file_root = Path(os.environ.get("PHAROS_MCP_FILE_ROOT") or Path(__file__).resolve().parent.parent / "samples")
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        uvicorn.run(build_http_app(), host=args.host, port=args.port)
    else:
        mcp.run()


if __name__ == "__main__":
    main()
