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
import threading
import time
from contextvars import ContextVar
from functools import partial, wraps
import hashlib
import hmac
import json
import logging
import os
import re
import sqlite3
from pathlib import Path
from datetime import date
from typing import Any, Optional

import anyio
from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import ValidationError
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from . import core
from .bids import level_bids
from .checks import check_elevator_load, estimate_arrival
from .context import RULES_ONLY
from .errors import ErrorCode, PharosError
from .ingest import DocumentLimitError, InvalidDocumentContent
from .input_guards import SubmittalInputError
from .review import error_review
from .native_media import configured_media_mode, ingest_jobsite_media
from .quote_intake import preview_expedite
from .rc_records import link_procurement_records
from .rc_specialists import forecast_lead_time, import_project_schedule
from .schedule_sim import simulate_schedule_risk
from .schedule import assess_delivery_risk
from .scope import level_recovery_quote
from .stages import assess_stage_path
from .public_vendor_discovery import PublicVendorDiscoveryResult, PublicVendorRequest
from .public_vendor_discovery import discover_public_vendors as _discover_public_vendors
from .site_media_bridge import SiteMediaRecords, SiteMediaRequest
from .site_media_bridge import ingest_site_media as _ingest_site_media
from .video_pipeline import track_site_video
from .vendors import (PrequalificationRequest, PrequalificationRequirements, PublicAwardWindow, PublicUSAwardWindow,
                      VendorDiscoveryRequest, VendorDiscoveryResult, VendorOriginalDocument,
                      VendorPacket, VendorPrequalification, VendorRegistryEntry, discover_vendors,
                      prequalify_vendor)
from .schemas import (
    AlternativesResult,
    CaseInput,
    CompareResult,
    DecisionResult,
    DocumentInput,
    PublicCatalogueSearch,
    ScreenResult,
    SubmittalCheck,
)
from .store import RecoveryReceiptLimit, Store

_REVIEW_INSTRUCTIONS = (
    "Pharos is a recovery-plan pre-screen for equipment substitutions (transformers and switchgear first). "
    "Every finding is labelled conclusive, cleared (that one constraint only), needs_engineer, not_stated "
    "or could_not_read with page and quote evidence. Pharos never approves engineering and never invents "
    "a vendor, a price or a date; open items become questions."
)

_file_root: Path | None = None
_principal_store: ContextVar[Store | None] = ContextVar("pharos_mcp_principal_store", default=None)
_principal_tools: ContextVar[frozenset[str] | None] = ContextVar("pharos_mcp_principal_tools", default=None)
_TOOL_CONTRACT_META = {"pharos/contractVersion": "1.0"}
_QUEUE_BUDGET = ContextVar[float | None]("pharos_mcp_queue_budget", default=None)
_MAX_MCP_REQUEST_BYTES = 32 * 1024 * 1024
_MAX_MCP_BODY_SECONDS = 30
_MAX_MCP_PENDING_BODIES = 8
_LOG = logging.getLogger(__name__)

MCP_SERVER_VERSION = "0.3.0"
MCP_SCHEMA_VERSION = "2025-03-26"


def format_error(code: str, message: str, action: str, *, retryable: bool = False,
                 details: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Standard actionable error payload shared by tool errors and HTTP middleware."""
    return {"error": {"code": code, "message": message, "action": action, "retryable": retryable,
                      "details": details or {}, "server_version": MCP_SERVER_VERSION,
                      "review": error_review(code, action)}}


class StructuredToolError(ValueError):
    """A plain invalid-input ValueError whose text is a format_error JSON payload.

    Still a ValueError, so the protected handler maps it exactly as before.
    """


def _structured_errors(tool):
    """Wrap only bare ValueError; every typed release error (conflicts, limits, paths) passes through."""
    @wraps(tool)
    def wrapped(*args, **kwargs):
        try:
            return tool(*args, **kwargs)
        except ValueError as exc:
            if type(exc) is not ValueError:
                raise
            raise StructuredToolError(json.dumps(format_error(
                "INVALID_INPUT", str(exc),
                "Verify the supplied document roles, paths, and required parameters, then retry.",
            ))) from exc

    return wrapped


class _McpBusy(RuntimeError):
    pass


class _FilePathDisabled(ValueError):
    pass


def _protected_error(code: str, message: str, action: str, *, retry_not_started: bool = False):
    return CallToolResult(
        isError=True, content=[TextContent(type="text", text=message)],
        _meta={
            **_TOOL_CONTRACT_META,
            "pharos/error": {
                "code": code, "action": action,
                "safeToRetryWithoutRechecking": retry_not_started,
            },
            "pharos/review": error_review(code, action),
        },
    )


class _ProtectedMCP(FastMCP):
    """Stable application errors without accepting error payloads as successful tool data."""

    offline_specialists = False

    async def list_tools(self):
        tools = await super().list_tools()
        allowed = _principal_tools.get()
        return tools if allowed is None else [tool for tool in tools if tool.name in allowed]

    async def call_tool(self, name, arguments):
        # Validation is explicit on this protected handler, so validation output
        # never echoes rejected argument values and uses the same error contract.
        if not hasattr(self, "_pharos_input_validators"):
            self._pharos_input_validators = {
                tool.name: Draft202012Validator(tool.inputSchema) for tool in await super().list_tools()
            }
        validator = self._pharos_input_validators.get(name)
        if validator is None:
            return _protected_error("UNKNOWN_TOOL", "Pharos does not expose that tool.", "Call tools/list and use a listed name.")
        allowed = _principal_tools.get()
        if allowed is not None and name not in allowed:
            return _protected_error("TOOL_NOT_PERMITTED", "This principal lacks permission for the tool.",
                                    "Call tools/list to see the tools available to this principal.")
        if not validator.is_valid(arguments):
            return _protected_error("INVALID_ARGUMENTS", "The tool arguments do not match its schema.",
                                    "Read this tool's input schema and correct the provided fields.")
        if self.offline_specialists and (
            (name == "discover_vendors" and any(arguments.get(field) is not None
                                                for field in ("public_uk_awards", "public_us_awards")))
            or (name == "prequalify_vendor" and arguments.get("check_uk_sanctions"))
        ):
            return _protected_error("UNAVAILABLE_OFFLINE", "Live award and sanctions queries are unavailable offline.",
                                    "Supply a buyer registry or uploaded qualification evidence for local review.")
        rules = RULES_ONLY.set(self.offline_specialists or RULES_ONLY.get())
        try:
            return await super().call_tool(name, arguments)
        except ToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, _McpBusy):
                return _protected_error("MCP_BUSY", "No worker slot was available; the tool did not start.",
                                        "Wait before retrying this request.", retry_not_started=True)
            if isinstance(cause, _FilePathDisabled):
                return _protected_error("FILE_PATH_DISABLED",
                                        "Authenticated MCP accepts document text or base64 only; server file paths are disabled.",
                                        "Upload text or base64 instead of a server path.")
            if isinstance(cause, core.RecoveryKeyConflict):
                return _protected_error("IDEMPOTENCY_CONFLICT", "The recovery key belongs to a different request.",
                                        "Replay the exact request or use a new key and review the current case version.")
            if isinstance(cause, RecoveryReceiptLimit):
                return _protected_error("IDEMPOTENCY_LIMIT", "A recovery receipt exceeded the size or count limit.",
                                        "Contact your Pharos administrator before submitting another keyed recovery request.")
            if isinstance(cause, core.CaseVersionConflict):
                return _protected_error("CASE_VERSION_CONFLICT", "The case changed after the supplied version.",
                                        "Read the current case and review its version before a new write.")
            if isinstance(cause, core.AmbiguousDocumentRole):
                return _protected_error("AMBIGUOUS_DOCUMENT_ROLE", "Several documents claim the same current case role.",
                                        "Send one current document per non-library role or one explicit revision.")
            if isinstance(cause, core.CasePageLimitError):
                return _protected_error("CASE_PAGE_LIMIT", "The combined incoming or active case page limit was exceeded.",
                                        "Use fewer or shorter documents in the request and active case, or start a smaller case.")
            if isinstance(cause, DocumentLimitError):
                return _protected_error("DOCUMENT_LIMIT", "A supplied document exceeded a processing limit.",
                                        "Reduce the file size or page count, then submit again.")
            if isinstance(cause, SubmittalInputError):
                return _protected_error(cause.detail["code"], cause.detail["message"],
                                        "Provide a readable supplier submittal and buyer specification.")
            if isinstance(cause, sqlite3.OperationalError):
                return _protected_error("STORAGE_UNAVAILABLE", "Case storage could not complete this request.",
                                        "Check service storage and current case state before retrying a write.")
            if isinstance(cause, ValueError):
                return _protected_error("INVALID_INPUT", "The supplied values could not be used for this tool.",
                                        "Check the semantic requirements and ensure required case documents exist.")
            # Never return raw exception or user-supplied values to the client.
            _LOG.error("Protected MCP tool failed: %s (%s)", name, type(cause).__name__)
            return _protected_error("TOOL_FAILED", "The tool could not complete this request.",
                                    "Check service status and current case state before retrying a write.")
        finally:
            RULES_ONLY.reset(rules)


class _DefaultMCP(FastMCP):
    async def call_tool(self, name, arguments):
        try:
            return await super().call_tool(name, arguments)
        except ToolError as exc:
            cause = exc.__cause__
            if isinstance(cause, ValidationError):
                code, message = ErrorCode.INVALID_INPUT, "The tool arguments do not match its input schema."
            elif isinstance(cause, SubmittalInputError):
                code, message = cause.detail["code"], cause.detail["message"]
            elif isinstance(cause, DocumentLimitError):
                code, message = ErrorCode.DOCUMENT_LIMIT, str(cause)
            elif isinstance(cause, InvalidDocumentContent):
                code, message = ErrorCode.INVALID_INPUT, str(cause)
            elif isinstance(cause, PharosError):
                code, message = cause.code, cause.message
            elif type(cause) is ValueError:
                # A tool's own rejection of unusable input (for example a cyclic stage list): keep its text and
                # add the actionable error contract, including the review handoff.
                code, message = ErrorCode.INVALID_INPUT, str(cause)
            else:
                raise
            raise ToolError(json.dumps(format_error(code, message, "Review the tool inputs and retry."))) from None

_PRINCIPAL = re.compile(r"[a-z][a-z0-9-]{0,62}")
_CREDENTIAL = re.compile(r"[A-Za-z0-9_-]{43,512}")


def authenticated_http_app(
    tokens: dict[str, str], state_dir: Path, *,
    allowed_hosts: list[str] | None = None, max_concurrent_cases: int = 4,
    admission_seconds: float = 5, specialist_profile: bool = False,
    tool_permissions: dict[str, list[str]] | None = None,
):
    """Opt-in upload-only remote ASGI app with one database per bearer principal.

    Serve over HTTPS at a trusted reverse proxy. This provisions keys out of band;
    it is not an OAuth issuer or a negotiated client-registration service.
    """
    if not 0.05 <= admission_seconds <= 30:
        raise ValueError("Configure a worker-queue wait between 0.05 and 30 seconds.")
    if not 1 <= max_concurrent_cases <= 64:
        raise ValueError("Configure between 1 and 64 concurrent MCP case/vendor tool calls.")
    if not isinstance(tokens, dict) or not tokens or len(tokens) > 256:
        raise ValueError("Configure between 1 and 256 MCP principals.")
    keys: list[tuple[str, bytes]] = []
    digests: set[bytes] = set()
    for principal, token in tokens.items():
        if not isinstance(principal, str) or not _PRINCIPAL.fullmatch(principal):
            raise ValueError("MCP principal names must use lower-case letters, digits and hyphens.")
        if not isinstance(token, str) or not _CREDENTIAL.fullmatch(token):
            raise ValueError("Each MCP bearer key must have at least 43 URL-safe characters.")
        digest = hashlib.sha256(token.encode("ascii")).digest()
        if digest in digests:
            raise ValueError("MCP bearer keys must be distinct.")
        digests.add(digest)
        keys.append((principal, digest))

    if allowed_hosts is not None and (not allowed_hosts or any(
        not re.fullmatch(r"(?:[a-zA-Z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::[0-9]{1,5})?", host)
        for host in allowed_hosts
    )):
        raise ValueError("Configure explicit MCP Host header values without wildcards or URL schemes.")
    from mcp.server.transport_security import TransportSecuritySettings

    security = None
    if allowed_hosts:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=["https://" + host for host in allowed_hosts],
        )
    server = _make_mcp(protected=True, transport_security=security, max_concurrent_cases=max_concurrent_cases,
                       admission_seconds=admission_seconds, specialist_profile=specialist_profile)
    grants = {}
    if tool_permissions is not None:
        if not isinstance(tool_permissions, dict) or tool_permissions.keys() != tokens.keys():
            raise ValueError("Configure a tool permission list for each authenticated MCP principal.")
        available = set(tool_names(server))
        for principal, names in tool_permissions.items():
            if not isinstance(names, list) or any(not isinstance(name, str) or name not in available for name in names):
                raise ValueError("MCP tool permissions must name tools available on the selected profile.")
            grants[principal] = frozenset(names)
        server._mcp_server.instructions = _REVIEW_INSTRUCTIONS + " Call tools/list for your permitted specialists."

    state_dir = state_dir.expanduser()
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if state_dir.is_symlink() or not state_dir.is_dir() or (
        os.name == "posix" and state_dir.stat().st_mode & 0o077
    ):
        raise ValueError("Use a real, private directory for MCP state (mode 0700 on POSIX).")
    stores = {}
    for principal, _ in keys:
        db = state_dir / (principal + ".sqlite3")
        if db.is_symlink() or (db.exists() and not db.is_file()):
            raise ValueError("MCP state database must be a regular file.")
        # The directory must be protected by the operator; new DB files are private too.
        fd = os.open(db, os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            if os.name == "posix" and os.fstat(fd).st_mode & 0o077:
                raise ValueError("MCP state database permissions must be private (mode 0600 on POSIX).")
        finally:
            os.close(fd)
        stores[principal] = Store(str(db))

    return _BearerIsolation(server.streamable_http_app(), [(digest, stores[p]) for p, digest in keys],
                            {stores[p]: grant for p, grant in grants.items()})


def _bearer_credential(scope: Scope) -> bytes:
    """The single well-formed bearer credential on a request, or b"". Shared by every auth layer."""
    auth = [value for name, value in scope.get("headers", []) if name.lower() == b"authorization"]
    if len(auth) == 1 and len(auth[0]) <= 519:
        scheme, _, candidate = auth[0].partition(b" ")
        if scheme.lower() == b"bearer" and candidate:
            return candidate
    return b""


class _BearerIsolation:
    def __init__(self, app: ASGIApp, keys: list[tuple[bytes, Store]],
                 grants: dict[Store, frozenset[str]] | None = None):
        self.app, self.keys = app, keys
        self.grants = grants or {}
        self._pending_bodies = anyio.Semaphore(_MAX_MCP_PENDING_BODIES)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        credential = _bearer_credential(scope)
        store = None
        if credential:
            incoming = hashlib.sha256(credential).digest()
            for expected, principal_store in self.keys:
                if hmac.compare_digest(incoming, expected):
                    store = principal_store
        if store is None:
            response = JSONResponse(
                {"error": "unauthorized", "message": "A valid Pharos MCP bearer key is required."},
                status_code=401, headers={"WWW-Authenticate": 'Bearer realm="pharos-mcp"', "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return

        async def secure_send(message):
            if message["type"] == "http.response.start":
                values = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"cache-control"]
                message = {**message, "headers": [*values, (b"cache-control", b"no-store")]}
            await send(message)

        budgets = [value for name, value in scope.get("headers", []) if name.lower() == b"x-pharos-queue-wait-ms"]
        if budgets and (len(budgets) != 1 or not re.fullmatch(rb"[0-9]{1,5}", budgets[0])):
            response = JSONResponse({"error": "invalid_queue_wait_ms"}, status_code=400)
            await response(scope, receive, secure_send)
            return
        async def dispatch(messages: Receive) -> None:
            current = _principal_store.set(store)
            allowed = _principal_tools.set(self.grants.get(store))
            budget = _QUEUE_BUDGET.set(int(budgets[0]) / 1_000 if budgets else None)
            try:
                await self.app(scope, messages, secure_send)
            finally:
                _QUEUE_BUDGET.reset(budget)
                _principal_tools.reset(allowed)
                _principal_store.reset(current)

        if scope["method"] == "POST":
            try:
                self._pending_bodies.acquire_nowait()
            except anyio.WouldBlock:
                response = JSONResponse({"error": "request_capacity"}, status_code=503, headers={"Retry-After": "1"})
                await response(scope, receive, secure_send)
                return
            try:
                await self._bounded_post(scope, receive, secure_send, dispatch)
            finally:
                self._pending_bodies.release()
        else:
            await dispatch(receive)

    @staticmethod
    async def _bounded_post(scope: Scope, receive: Receive, send: Send, dispatch) -> None:
        # Bound and finish the authenticated envelope before the MCP SDK can dispatch
        # a tool. Neither oversized nor incomplete requests may start a case write.
        length = [value for name, value in scope.get("headers", []) if name.lower() == b"content-length"]

        async def reject(status, code):
            await JSONResponse({"error": code}, status_code=status)(scope, receive, send)

        if length and (len(length) != 1 or not re.fullmatch(rb"[0-9]{1,18}", length[0])):
            await reject(400, "invalid_content_length")
            return
        expected = int(length[0]) if length else None
        if expected is not None and expected > _MAX_MCP_REQUEST_BYTES:
            await reject(413, "request_limit")
            return

        buffer = bytearray()
        try:
            with anyio.fail_after(_MAX_MCP_BODY_SECONDS):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    if message["type"] != "http.request":
                        await reject(400, "invalid_request_body")
                        return
                    chunk = message.get("body", b"")
                    if len(buffer) + len(chunk) > _MAX_MCP_REQUEST_BYTES:
                        await reject(413, "request_limit")
                        return
                    buffer.extend(chunk)
                    if not message.get("more_body", False):
                        break
        except TimeoutError:
            await reject(408, "request_timeout")
            return
        if expected is not None and len(buffer) != expected:
            await reject(400, "invalid_content_length")
            return

        body = bytes(buffer)
        del buffer

        async def replay():
            nonlocal body
            if body is not None:
                request, body = body, None
                return {"type": "http.request", "body": request, "more_body": False}
            return await receive()

        await dispatch(replay)


def discover_vendors_tool(
    category: str,
    capabilities: list[str] | None = None,
    certifications: list[str] | None = None,
    location: str | None = None,
    max_candidates: int = 10,
    registry: list[VendorRegistryEntry] | None = None,
    as_of: date | None = None,
    max_registry_age_days: int | None = None,
    public_uk_awards: PublicAwardWindow | None = None,
    public_us_awards: PublicUSAwardWindow | None = None,
) -> VendorDiscoveryResult:
    """Rank sourced registry entries with optional age limits. Bounded UK/US award searches return historical leads, not verified availability, capacity or contacts."""
    return discover_vendors(VendorDiscoveryRequest(
        category=category,
        as_of=as_of,
        capabilities=capabilities or [],
        certifications=certifications or [],
        location=location,
        max_candidates=max_candidates,
        registry=registry or [],
        max_registry_age_days=max_registry_age_days,
        public_uk_awards=public_uk_awards,
        public_us_awards=public_us_awards,
    ))


def prequalify_vendor_tool(
    packet: VendorPacket,
    requirements: PrequalificationRequirements,
    require_original_documents: bool = False,
    original_documents: list[VendorOriginalDocument] | None = None,
    check_uk_sanctions: bool = False,
    require_trusted_document_signatures: bool = False,
) -> VendorPrequalification:
    """Screen the vendor packet; optionally check original document bytes and the UK public sanctions list. Missing evidence never passes. A list screen does not clear all jurisdictions."""
    return prequalify_vendor(PrequalificationRequest(
        packet=packet, requirements=requirements,
        require_original_documents=require_original_documents,
        original_documents=original_documents or [], check_uk_sanctions=check_uk_sanctions,
        require_trusted_document_signatures=require_trusted_document_signatures,
    ))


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
    principal = _principal_store.get()
    if principal is not None:
        if package_dir is not None or library_dir is not None or any(
            doc.path is not None for doc in inp.documents + inp.revised_documents
        ):
            raise _FilePathDisabled("Authenticated MCP accepts document text or base64 only; server file paths are disabled.")
        return inp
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
    "Assess the best schedule plan, substitute alone, and buying action separately. The baseline and proposed plan expose hard deadline and requested recovery status, per-line actions, and schedule follow-up. The legacy answer and milestone still describe substitution alone. Prepare the buyer's questions.\n\n    Compares baseline and alternate dates at the same project milestone, names the controlling item, states the\n    maximum recoverable weeks and the conditions behind it, says what else must be ready to hit the target\n    (answer: yes / only_if / no_not_alone / no / needs_data), reports costs only when a quote or documented\n    estimate backs them, and returns drafted vendor, engineer and readable-copy questions. Pass revised_documents\n    with the same case_id to update the same decision; the result includes a diff against the previous version.\n    Supply case_id, expected_version and a unique idempotency_key to safely replay an inline request. Replays return the original brief, not the latest case state. The schedule comes from a 'schedule' JSON document or project_facts['schedule']."
)


def compare_substitution(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
) -> CompareResult:
    res = core.compare_substitution(_input(case_id, package_dir, documents, revised_documents, project_facts, None),
                                    store=_principal_store.get())
    return res


def screen_consequences(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
) -> ScreenResult:
    res = core.screen_consequences(_input(case_id, package_dir, documents, revised_documents, project_facts, None),
                                     store=_principal_store.get())
    return res


def recovery_brief(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    recovery_target_weeks: Optional[float] = None,
    expected_version: Optional[int] = None,
    idempotency_key: Optional[str] = None,
) -> DecisionResult:
    inp = _input(case_id, package_dir, documents, revised_documents, project_facts, recovery_target_weeks,
                 expected_version=expected_version)
    res = core.decide_and_ask(inp, store=_principal_store.get(), idempotency_key=idempotency_key)
    return res


_CHECK_SUBMITTAL_DOC = (
    "Check a supplier submittal against the buyer's specification, requirement by requirement.\n\n    Needs a 'spec' and an 'alternate' document. Each requirement returns complies / deviates / missing / unreadable / conflicting, "
    "with the requirement and the submittal value quoted from their pages. 'missing' says which pages were searched for what; an unreadable page is never reported as missing. "
    "offered_model selects the column when the submittal is a multi-model table."
)

_FIND_ALTERNATIVES_DOC = (
    "Search candidate documents against a buyer specification. Supply a 'spec' document and either library documents "
    "(role 'library', or library_dir) or opt in to public_catalogue for indexed dry-type transformers. "
    "Each candidate is checked with the same logic as check_submittal and cited on both sides. Returns supported / needs_confirmation / falls_short, ranked; "
    "none_supported is true when nothing in the library qualifies. A library listing is not stock, an offer or a certified equivalent, and nothing is ever generated."
)


def check_submittal(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    revised_documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    offered_model: Optional[str] = None,
) -> SubmittalCheck:
    res = core.check_submittal(_input(case_id, package_dir, documents, revised_documents, project_facts, None, None, offered_model),
                               store=_principal_store.get())
    return res


def find_alternatives(
    case_id: Optional[str] = None,
    package_dir: Optional[str] = None,
    documents: Optional[list[dict[str, Any]]] = None,
    project_facts: Optional[dict[str, Any]] = None,
    library_dir: Optional[str] = None,
    max_candidates: int = 10,
    public_catalogue: Optional[PublicCatalogueSearch] = None,
) -> AlternativesResult:
    res = core.find_alternatives(_input(case_id, package_dir, documents, None, project_facts, None, library_dir),
                                 store=_principal_store.get(), max_candidates=max_candidates, public_catalogue=public_catalogue)
    return res


# Public document tools raise structured INVALID_INPUT for bare ValueErrors (typed release errors unchanged).
compare_substitution = _structured_errors(compare_substitution)
screen_consequences = _structured_errors(screen_consequences)
recovery_brief = _structured_errors(recovery_brief)
check_submittal = _structured_errors(check_submittal)
find_alternatives = _structured_errors(find_alternatives)


def discover_public_vendors(request: PublicVendorRequest) -> PublicVendorDiscoveryResult:
    """Find sourced company and product leads from public datasets."""
    return _discover_public_vendors(request)


def ingest_site_media(request: SiteMediaRequest) -> SiteMediaRecords:
    """Extract reviewable facts from submitted photo OCR text and transcripts."""
    return _ingest_site_media(request)


def _make_mcp(*, protected: bool = False, local_stdio: bool = False, transport_security=None, max_concurrent_cases: int = 4,
              admission_seconds: float = 5, specialist_profile: bool = False) -> FastMCP:
    if specialist_profile and not protected:
        raise ValueError("The offline specialist profile requires authenticated HTTP.")
    slots = anyio.Semaphore(max_concurrent_cases) if protected else None
    server_type = _ProtectedMCP if protected else _DefaultMCP
    server = server_type(
        "Pharos",
        stateless_http=protected, json_response=protected,
        transport_security=transport_security,
    )

    def contract_meta(name):
        meta = dict(_TOOL_CONTRACT_META)
        if protected:
            meta["pharos/permission"] = name
        if specialist_profile:
            meta["pharos/network"] = "offline"
        return meta

    for name, tool in (
        ("assess_delivery_risk", assess_delivery_risk), ("assess_stage_path", assess_stage_path),
        ("estimate_arrival", estimate_arrival), ("check_elevator_load", check_elevator_load),
        ("level_recovery_quote", level_recovery_quote), ("level_bids", level_bids),
        ("preview_expedite", preview_expedite), ("discover_vendors", discover_vendors_tool),
        ("prequalify_vendor", prequalify_vendor_tool),
        ("forecast_lead_time", forecast_lead_time),
        ("import_project_schedule", import_project_schedule),
        ("simulate_schedule_risk", simulate_schedule_risk),
        ("link_procurement_records", link_procurement_records),
    ):
        if slots is not None and name in {
            "discover_vendors", "prequalify_vendor", "forecast_lead_time", "import_project_schedule",
            "simulate_schedule_risk", "link_procurement_records",
        }:
            tool = _require_case_identity(tool, slots, admission_seconds=admission_seconds)
        server.add_tool(tool, name=name, structured_output=True, meta=contract_meta(name))
    for name, tool, description in (
        ("compare_substitution", compare_substitution, _COMPARE_SUBSTITUTION_DOC),
        ("screen_consequences", screen_consequences, _SCREEN_CONSEQUENCES_DOC),
        ("recovery_brief", recovery_brief, _DECIDE_AND_ASK_DOC),
        ("check_submittal", check_submittal, _CHECK_SUBMITTAL_DOC),
        ("find_alternatives", find_alternatives, _FIND_ALTERNATIVES_DOC),
    ):
        if slots is not None:
            tool = _require_case_identity(tool, slots, admission_seconds=admission_seconds)
        server.add_tool(tool, name=name, description=description + " " + _DOC_HELP, structured_output=True,
                        meta=contract_meta(name))
    media_mode = configured_media_mode()
    if not protected:
        for tool in (discover_public_vendors, track_site_video, ingest_site_media):
            server.add_tool(_structured_errors(tool), structured_output=True, meta=dict(_TOOL_CONTRACT_META))
    if (protected and media_mode == "private") or (local_stdio and media_mode == "local"):
        tool = ingest_jobsite_media
        if slots is not None:
            tool = _require_case_identity(tool, slots, admission_seconds=admission_seconds)
        server.add_tool(tool, name="ingest_jobsite_media", structured_output=True, meta=contract_meta("ingest_jobsite_media"))
    if specialist_profile:
        from . import protected_specialists as specialists

        server.offline_specialists = True
        for tool in (specialists.evaluate_bid_tco_npv, specialists.check_standards_and_multilingual,
                     specialists.trace_decision_provenance, specialists.create_adjudication_packet,
                     specialists.discover_public_vendors, ingest_site_media):
            server.add_tool(_require_case_identity(tool, slots, admission_seconds=admission_seconds),
                            name=tool.__name__, structured_output=True, meta=contract_meta(tool.__name__))
    server._mcp_server.version = MCP_SERVER_VERSION
    if not protected and (not local_stdio or os.environ.get("PHAROS_MCP_EXTENDED") == "1"):
        # Extended Track 03 specialists on the default/HTTP server (set PHAROS_MCP_EXTENDED=1 to add them to
        # stdio). The protected offline profile registers its typed tools separately.
        # ingest_jobsite_media remains gated by media mode.
        from .specialists_extended import register_extended_mcp_tools

        register_extended_mcp_tools(server, skip_existing=True, exclude={"ingest_jobsite_media"})
    if protected:
        # Let the protected handler validate and sanitize arguments. The SDK
        # still validates successful structured output against tool outputSchema.
        server._mcp_server.call_tool(validate_input=False)(server.call_tool)
    names = tool_names(server)
    server._mcp_server.instructions = (
        f"{_REVIEW_INSTRUCTIONS} Callable specialists ({len(names)} tools): {', '.join(names)}."
    )
    return server


def tool_names(server: FastMCP) -> list[str]:
    """Read the names exposed by the FastMCP tool manager."""
    return sorted(tool.name for tool in server._tool_manager.list_tools())


def _require_case_identity(tool, slots: anyio.Semaphore, *, admission_seconds: float = 5):
    @wraps(tool)
    async def wrapped(*args, **kwargs):
        if _principal_store.get() is None:
            raise RuntimeError("Authenticated MCP request has no case identity.")
        budget = _QUEUE_BUDGET.get()
        if budget is not None:
            admission_seconds_for_call = min(budget, admission_seconds)
        else:
            admission_seconds_for_call = admission_seconds
        try:
            if admission_seconds_for_call == 0:
                slots.acquire_nowait()
            else:
                with anyio.fail_after(admission_seconds_for_call):
                    await slots.acquire()
        except (TimeoutError, anyio.WouldBlock):
            raise _McpBusy("MCP_BUSY: no worker slot was available; the tool did not start.") from None
        try:
            # Don't abandon a synchronous case write on cancellation: a retry could
            # otherwise begin while the original operation is still committing.
            return await anyio.to_thread.run_sync(partial(tool, *args, **kwargs), abandon_on_cancel=False)
        finally:
            slots.release()

    return wrapped


mcp = _make_mcp()


def get_server_metadata() -> dict[str, Any]:
    """Explicit MCP server and schema version metadata for the default server."""
    return {"name": "Pharos", "version": MCP_SERVER_VERSION, "schema_version": MCP_SCHEMA_VERSION,
            "tools_count": len(tool_names(mcp))}


def get_server_version() -> str:
    return MCP_SERVER_VERSION


class BearerAuthMiddleware:
    """Single static bearer token (arg or PHAROS_MCP_AUTH_TOKEN); open when none is configured.

    Uses the same credential parser and digest comparison as the per-principal authenticated app.
    """

    def __init__(self, app: ASGIApp, auth_token: Optional[str] = None) -> None:
        self.app, self._explicit_token = app, auth_token

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        expected = self._explicit_token if self._explicit_token is not None else os.environ.get("PHAROS_MCP_AUTH_TOKEN", "")
        if scope["type"] == "http" and expected:
            credential = _bearer_credential(scope)
            if not credential or not hmac.compare_digest(hashlib.sha256(credential).digest(),
                                                         hashlib.sha256(expected.encode()).digest()):
                response = JSONResponse(
                    format_error("UNAUTHORIZED", "Missing or invalid bearer token for Pharos MCP HTTP endpoint.",
                                 "Provide header 'Authorization: Bearer <PHAROS_MCP_AUTH_TOKEN>' and retry."),
                    status_code=401, headers={"WWW-Authenticate": 'Bearer realm="pharos-mcp"', "Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class IdempotencyStore:
    """Thread-safe TTL store of replayable responses for the generic HTTP Idempotency-Key layer."""

    def __init__(self, ttl_s: float = 300.0, max_entries: int = 1024) -> None:
        self.ttl_s, self.max_entries = ttl_s, max_entries
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, str, int, list, bytes]] = {}

    def lookup(self, key: str, fingerprint: str):
        now = time.monotonic()
        with self._lock:
            for k in [k for k, v in self._entries.items() if now - v[0] > self.ttl_s]:
                del self._entries[k]
            entry = self._entries.get(key)
            if entry is None:
                return "miss", None
            if entry[1] != fingerprint:
                return "conflict", None
            return "hit", entry[2:]

    def save(self, key: str, fingerprint: str, status: int, headers: list, body: bytes) -> None:
        with self._lock:
            if len(self._entries) >= self.max_entries:
                self._entries.pop(min(self._entries, key=lambda k: self._entries[k][0]))
            self._entries[key] = (time.monotonic(), fingerprint, status, headers, body)


_IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{16,128}")


def _bridge_idempotency(body: bytes, header_key: str) -> bytes:
    """Map an Idempotency-Key header onto recovery_brief's own keyed-retry argument.

    The durable, case-versioned receipt in core.decide_and_ask is the one retry-safety
    implementation; this only carries the header into it for eligible inline requests.
    """
    try:
        message = json.loads(body)
    except ValueError:
        return body
    key = header_key if _IDEMPOTENCY_KEY.fullmatch(header_key) else hashlib.sha256(header_key.encode()).hexdigest()
    changed = False
    for item in message if isinstance(message, list) else [message]:
        params = item.get("params") if isinstance(item, dict) else None
        if not (isinstance(params, dict) and item.get("method") == "tools/call" and params.get("name") == "recovery_brief"):
            continue
        args = params.get("arguments")
        if not isinstance(args, dict) or "idempotency_key" in args:
            continue
        docs = [*(args.get("documents") or []), *(args.get("revised_documents") or [])]
        if (args.get("case_id") and args.get("expected_version") is not None and not args.get("package_dir")
                and not any(isinstance(d, dict) and d.get("path") for d in docs)):
            args["idempotency_key"] = key
            changed = True
    return json.dumps(message).encode() if changed else body


def _replay_once(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


class IdempotencyMiddleware:
    """Idempotency-Key support for POST requests.

    With a store: a generic replay layer (same key and payload replays the response, a different
    payload is a 409 IDEMPOTENCY_CONFLICT). Without a store (as mounted by build_http_app): the key
    is bridged into recovery_brief's built-in keyed retry safety, so there is only one implementation.
    """

    def __init__(self, app: ASGIApp, store: Optional[IdempotencyStore] = None) -> None:
        self.app, self.store = app, store

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw_key = None
        if scope["type"] == "http" and scope["method"] == "POST":
            raw_key = next((v for k, v in scope.get("headers", []) if k.lower() == b"idempotency-key"), None)
        if not raw_key:
            await self.app(scope, receive, send)
            return
        key = raw_key.decode("latin-1")[:256]
        buffer = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            buffer.extend(message.get("body", b""))
            if len(buffer) > _MAX_MCP_REQUEST_BYTES:
                await JSONResponse({"error": "request_limit"}, status_code=413)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        body = bytes(buffer)

        if self.store is None:
            body = _bridge_idempotency(body, key)
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"content-length"]
            scope = {**scope, "headers": [*headers, (b"content-length", str(len(body)).encode())]}
            await self.app(scope, _replay_once(body, receive), send)
            return

        fingerprint = hashlib.sha256(scope["path"].encode() + b"\0" + body).hexdigest()
        outcome, cached = self.store.lookup(key, fingerprint)
        if outcome == "conflict":
            await JSONResponse(format_error(
                "IDEMPOTENCY_CONFLICT", "Idempotency-Key was already used with a different request payload.",
                "Generate a fresh Idempotency-Key for a new request payload."), status_code=409)(scope, receive, send)
            return
        if outcome == "hit":
            status, resp_headers, resp_body = cached
            replayed = {k.decode("latin-1"): v.decode("latin-1") for k, v in resp_headers if k.lower() != b"content-length"}
            await Response(content=resp_body, status_code=status,
                           headers={**replayed, "X-Idempotency-Replayed": "true"})(scope, receive, send)
            return
        captured: list[dict[str, Any]] = []

        async def capture(message):
            captured.append(message)

        await self.app(scope, _replay_once(body, receive), capture)
        start = next(m for m in captured if m["type"] == "http.response.start")
        resp_body = b"".join(m.get("body", b"") for m in captured if m["type"] == "http.response.body")
        if start["status"] < 500:
            self.store.save(key, fingerprint, start["status"], list(start.get("headers", [])), resp_body)
        for message in captured:
            await send(message)


def build_http_app(auth_token: Optional[str] = None, idempotency_ttl_s: float = 300.0) -> ASGIApp:
    """Streamable HTTP app for the default server: optional static bearer auth, Idempotency-Key bridging."""
    del idempotency_ttl_s  # kept for the draft signature; receipts are durable in the case store
    app = mcp.streamable_http_app()
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(BearerAuthMiddleware, auth_token=auth_token)
    return app


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(prog="pharos-mcp", description="Pharos MCP server")
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    ap.add_argument("--authenticated", action="store_true", help="use per-principal bearer keys over HTTP")
    ap.add_argument("--specialists", action="store_true", help="enable the offline authenticated specialist profile")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8808)
    args = ap.parse_args(argv)
    if args.specialists and not args.authenticated:
        ap.error("--specialists requires --authenticated")
    if args.authenticated:
        if not args.http:
            ap.error("--authenticated requires --http")
        state = os.environ.get("PHAROS_MCP_STATE_DIR")
        if not state:
            ap.error("PHAROS_MCP_STATE_DIR must point to a private durable directory.")
        try:
            tokens = json.loads(os.environ.get("PHAROS_MCP_BEARER_KEYS", "null"))
            configured_hosts = os.environ.get("PHAROS_MCP_ALLOWED_HOSTS")
            hosts = [host.strip() for host in configured_hosts.split(",")] if configured_hosts is not None else None
            limit = int(os.environ.get("PHAROS_MCP_CONCURRENT_CASES", "4"))
            admission = float(os.environ.get("PHAROS_MCP_ADMISSION_SECONDS", "5"))
            permissions = json.loads(os.environ["PHAROS_MCP_TOOL_PERMISSIONS"]) if "PHAROS_MCP_TOOL_PERMISSIONS" in os.environ else None
            if "PHAROS_MCP_TOOL_PERMISSIONS" in os.environ and not isinstance(permissions, dict):
                raise ValueError("PHAROS_MCP_TOOL_PERMISSIONS must be a JSON object.")
            app = authenticated_http_app(tokens, Path(state), allowed_hosts=hosts, max_concurrent_cases=limit,
                                         admission_seconds=admission, specialist_profile=args.specialists,
                                         tool_permissions=permissions)
        except (ValueError, OSError) as exc:
            ap.error("Invalid authenticated MCP configuration: " + str(exc))
        import uvicorn
        uvicorn.run(app, host=args.host, port=args.port, timeout_keep_alive=5)
    elif args.http:
        global _file_root
        _file_root = Path(os.environ.get("PHAROS_MCP_FILE_ROOT") or Path(__file__).resolve().parent.parent / "samples")
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        import uvicorn
        uvicorn.run(build_http_app(), host=args.host, port=args.port)
    else:
        _make_mcp(local_stdio=True).run()


if __name__ == "__main__":
    main()
