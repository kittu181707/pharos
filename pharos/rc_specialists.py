"""Typed, source-linked adapters for the Track 03 release candidate."""

from __future__ import annotations

import base64
import binascii
from datetime import date
import hashlib
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field, StringConstraints

from .forecasting import LeadTimePrediction, LeadTimePredictionRequest, MarketLeadTimeInputs, predict_lead_time
from .lead_time_forecast import Request as LeadTimeRequest, forecast
from .schedule_network import Calendar, NetworkRequest
from .schedule_primavera_xer import XERCalendarReview, import_primavera_xer
from .schedule_project_xml import import_project_xml
from .telemetry import ReviewedOutput, measured

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class ForecastSource(BaseModel, extra="forbid"):
    order_id: Text
    source: Text


class CalibrationSource(ForecastSource):
    order_date: date
    outcome_observed_at: date
    absolute_error_days: float = Field(ge=0)


class DuplicateSource(BaseModel, extra="forbid"):
    order_ids: tuple[Text, Text]
    source: Text


class HistoryForecastRequest(LeadTimeRequest):
    mode: Literal["history"] = "history"


class MarketForecastRequest(MarketLeadTimeInputs):
    mode: Literal["market"]


ForecastRequest = HistoryForecastRequest | MarketForecastRequest


class ForecastResult(ReviewedOutput):
    mode: Literal["history", "market"] = "history"
    status: Literal["estimated", "estimate_without_interval", "insufficient_comparable_history",
                    "possible_duplicate_observations", "market_range_for_review", "insufficient_market_reference"]
    estimate_days: float | None = None
    interval_days: tuple[int, int] | None = None
    eligible_orders: int
    category_median_days: float | None = None
    fit: Literal["supplier", "family_region"] | None = None
    interval_target_coverage: float | None = None
    interval_calibration_rows: int = 0
    interval_candidate_rows: int = 0
    interval_reason: str | None = None
    reason: str | None = None
    source_records: list[ForecastSource] = Field(default_factory=list)
    calibration_source_records: list[CalibrationSource] = Field(default_factory=list)
    possible_duplicates: list[DuplicateSource] = Field(default_factory=list)
    market_prediction: LeadTimePrediction | None = None


@measured
def forecast_lead_time(request: ForecastRequest) -> ForecastResult:
    """Use history by default with observed outcomes, or opt into mode='market' for published reference ranges and a schedule handoff."""
    if isinstance(request, MarketForecastRequest):
        prediction = predict_lead_time(LeadTimePredictionRequest(**request.model_dump(exclude={"mode"})))
        return ForecastResult(
            mode="market", status="market_range_for_review" if prediction.p50_weeks is not None
            else "insufficient_market_reference", eligible_orders=0, market_prediction=prediction,
            confidence_basis=prediction.confidence_basis, limitations=prediction.limitations,
            needs_human=[*prediction.needs_human, "Confirm the reference timing scope and supplier commitment before using this range."],
        )
    if len(request.history) > 1000:
        raise ValueError("Provide at most 1,000 history rows to this interface.")
    raw = forecast(request)
    limitations = raw.pop("limitations", ["No estimate without sufficient in-scope prior outcomes."])
    status = raw["status"]
    return ForecastResult(
        **raw, confidence=0,
        confidence_basis="Statistical interval uses chronological supplied residuals, not decision reliability.",
        needs_human=[
            "Confirm case-specific delivery with the supplier." if status == "estimated"
            else "Obtain comparable outcomes and a dated supplier commitment before use."
        ],
        limitations=limitations,
    )


class ScheduleImportRequest(BaseModel, extra="forbid"):
    filename: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,89}\.(?:xer|xml)$")]
    content_base64: str = Field(min_length=8, max_length=4_000_000)
    reviewed_calendar: Calendar | None = None
    calendar_source: Text | None = None
    xer_review: XERCalendarReview | None = None


class ImportSource(BaseModel, extra="forbid"):
    filename: str
    sha256: str
    calendar_source: Text


class ScheduleImportResult(ReviewedOutput):
    status: Literal["imported_for_review", "unsupported_or_invalid"]
    review_owner: ClassVar[str] = "project_planner"

    source: ImportSource | None = None
    network: NetworkRequest | None = None


@measured
def import_project_schedule(request: ScheduleImportRequest) -> ScheduleImportResult:
    """Import a whole-working-day subset from inline P6 XER or Project XML, never a file path."""
    raw = None
    calendar_source = request.calendar_source or (request.xer_review.source if request.xer_review else None)
    limits = ["Whole-working-day, reviewed-calendar subset only.", "Caller-supplied export and calendar are not authenticated."]
    basis = "The import checks syntax and accepted logic, not the fidelity of the source schedule."
    try:
        raw = base64.b64decode(request.content_base64, validate=True)
        if request.filename.endswith(".xer"):
            if request.xer_review is None or request.reviewed_calendar is not None or request.calendar_source is not None:
                raise ValueError("Supply the explicit XER calendar review for a Primavera export.")
            network = import_primavera_xer(raw, request.filename, request.xer_review).request
        else:
            if request.reviewed_calendar is None or request.calendar_source is None or request.xer_review is not None:
                raise ValueError("Supply the reviewed Project calendar and its source.")
            network = import_project_xml(raw, request.filename, request.reviewed_calendar)
        ids = {a.id for a in network.activities}
        if len(ids) != len(network.activities) or any(p not in ids for a in network.activities for p in a.predecessors):
            raise ValueError("Review duplicate task IDs or unresolved predecessors.")
        remaining = {a.id: len(set(a.predecessors)) for a in network.activities}
        next_ids = {a.id: [] for a in network.activities}
        for task in network.activities:
            for predecessor in set(task.predecessors):
                next_ids[predecessor].append(task.id)
        ready = [key for key, count in remaining.items() if not count]
        visited = 0
        while ready:
            visited += 1
            for child in next_ids[ready.pop()]:
                remaining[child] -= 1
                if not remaining[child]:
                    ready.append(child)
        if visited != len(ids):
            raise ValueError("Resolve cyclic schedule dependencies.")
    except (binascii.Error, ValueError):
        source = ImportSource(filename=request.filename, sha256=hashlib.sha256(raw).hexdigest(),
                              calendar_source=calendar_source) if raw and calendar_source else None
        return ScheduleImportResult(
            status="unsupported_or_invalid", source=source, confidence=0, confidence_basis=basis,
            needs_human=["Review the export, explicitly confirm the calendar, and resolve unsupported schedule logic."],
            limitations=limits,
        )
    return ScheduleImportResult(
        status="imported_for_review", network=network, confidence=0, confidence_basis=basis,
        source=ImportSource(filename=request.filename, sha256=hashlib.sha256(raw).hexdigest(), calendar_source=calendar_source),
        needs_human=["Verify the imported network against the source and review unsupported features before estimating dates."],
        limitations=limits,
    )
