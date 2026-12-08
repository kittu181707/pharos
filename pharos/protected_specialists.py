"""Typed, upload-only inputs for the protected Track 03 specialist profile."""
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import specialists_extended as extended
from .adjudication import AdjudicationRole, EvidencePolicy, EvidenceRecord
from .bids import BidCashFlowInput, BidTCOInput, TCOParameters
from .public_vendor_discovery import PublicVendorDiscoveryResult, PublicVendorRequest
from .public_vendor_discovery import discover_public_vendors as _discover_public_vendors
from .specialists_extended import SpecialistResponse


class CommercialPayload(BaseModel, extra="forbid"):
    cashflow_bids: list[BidCashFlowInput] | None = Field(default=None, min_length=1)
    annual_wacc: float | None = None
    tco_bids: list[BidTCOInput] | None = Field(default=None, min_length=1)
    tco_parameters: TCOParameters | None = None


class StandardsDocument(BaseModel, extra="forbid"):
    name: str = Field(min_length=1)
    role: str | None = None
    revision: str | None = None
    text: str | None = None
    content_b64: str | None = None


class StandardsPayload(BaseModel, extra="forbid"):
    documents: list[StandardsDocument] = Field(min_length=1, max_length=64)


class ProvenancePayload(BaseModel, extra="forbid"):
    decision: dict[str, Any]
    submittal_check: dict[str, Any] | None = None
    screen_result: dict[str, Any] | None = None
    compare_result: dict[str, Any] | None = None
    documents: list[dict[str, Any]] | None = None
    source_texts: dict[str, str] | None = None
    allowed_vendors: list[str] | None = None
    allowed_models: list[str] | None = None


class AdjudicationPayload(BaseModel, extra="forbid"):
    case_id: str = Field(min_length=1)
    target_role: AdjudicationRole
    decision_payload: dict[str, Any]
    findings: list[dict[str, Any]] | None = None
    evidence_records: list[EvidenceRecord] | None = None
    as_of_date: date | None = None
    evidence_policy: EvidencePolicy | None = None


class OfflinePublicVendorRequest(PublicVendorRequest):
    offline: Literal[True] = Field(default=True, description="Protected MCP runs offline.")
    snapshot_path: None = Field(default=None, description="Upload the recording inline in snapshot.")


def discover_public_vendors(request: OfflinePublicVendorRequest) -> PublicVendorDiscoveryResult:
    """Rank leads from an inline public-source recording, or report unavailable_offline."""
    return _discover_public_vendors(request)


def evaluate_bid_tco_npv(payload: CommercialPayload, sources: list[dict[str, Any]] | None = None) -> SpecialistResponse:
    """Evaluate sourced vendor bids using cash-flow NPV and loss-capitalized TCO."""
    return extended.evaluate_bid_tco_npv(payload.model_dump(mode="json", exclude_none=True), sources)


def check_standards_and_multilingual(
    payload: StandardsPayload, sources: list[dict[str, Any]] | None = None,
) -> SpecialistResponse:
    """Compare standards editions and normalize technical text or PDF uploads for review."""
    return extended.check_standards_and_multilingual(payload.model_dump(mode="json", exclude_none=True), sources)


def trace_decision_provenance(
    payload: ProvenancePayload, sources: list[dict[str, Any]] | None = None,
) -> SpecialistResponse:
    """Trace a decision through supplied evidence and audit its claims."""
    return extended.trace_decision_provenance(payload.model_dump(mode="json", exclude_none=True), sources)


def create_adjudication_packet(
    payload: AdjudicationPayload, sources: list[dict[str, Any]] | None = None,
) -> SpecialistResponse:
    """Prepare a human sign-off packet and optionally check evidence freshness."""
    return extended.create_adjudication_packet(payload.model_dump(mode="json", exclude_none=True), sources)
