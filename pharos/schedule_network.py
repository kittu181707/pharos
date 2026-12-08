"""Evidence-linked CPM for procurement scenarios. Dates represent planning, not commitments."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import heapq
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from .schedule_capacity import MAX_RESOURCE_ASSIGNMENTS, MAX_RESOURCES, assess_capacity

ID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Days = Annotated[int, Field(strict=True, ge=0, le=3660)]
Units = Annotated[int, Field(strict=True, ge=1, le=1_000_000)]
_ONE = timedelta(days=1)


class Calendar(BaseModel, extra="forbid"):
    weekdays: set[Annotated[int, Field(strict=True, ge=0, le=6)]] = Field(default_factory=lambda: {0, 1, 2, 3, 4}, min_length=1)
    shutdowns: set[date] = Field(default_factory=set)


class Activity(BaseModel, extra="forbid"):
    id: ID
    duration: Days = Field(description="Whole working days; zero is a milestone at the working start boundary.")
    source: ID
    predecessors: list[ID] = Field(default_factory=list)
    release: date | None = Field(default=None, description="Earliest calendar date; move to the next working day if needed.")
    resource_demand: dict[ID, Units] = Field(default_factory=dict, max_length=MAX_RESOURCES)

    @field_validator("resource_demand", mode="before")
    @classmethod
    def unique_normalized_resources(cls, value):
        if isinstance(value, dict):
            known = [key.strip() for key in value if isinstance(key, str)]
            if len(set(known)) != len(known):
                raise ValueError("Resource demand IDs cannot repeat after trimming.")
        return value


class Change(BaseModel, extra="forbid"):
    activity: ID
    duration: Days | None = None
    release: date | None = None
    source: ID


class Delay(BaseModel, extra="forbid"):
    """An explicit shared event can add work to one or more linked activities."""
    activities: list[ID] = Field(min_length=1)
    days: Days
    source: ID


class Plan(BaseModel, extra="forbid"):
    id: ID
    changes: list[Change] = Field(default_factory=list)
    delays: list[Delay] = Field(default_factory=list)


class RiskCase(Plan):
    probability: Decimal = Field(gt=0, le=1, allow_inf_nan=False, max_digits=12, decimal_places=9)
    probability_source: ID


class ResourceCapacity(BaseModel, extra="forbid"):
    id: ID
    units: Units
    source: ID


class NetworkRequest(BaseModel, extra="forbid"):
    project_start: date
    calendar: Calendar = Field(default_factory=Calendar)
    activities: list[Activity] = Field(min_length=1, max_length=20_000)
    plans: list[Plan] = Field(default_factory=list, max_length=20)
    required_finish: date | None = Field(
        default=None,
        description=("Latest acceptable exclusive finish boundary, not an inclusive end-of-day deadline. "
                     "Compare to finish_boundary without snapping this date to a working day. "
                     "Lateness is measured in calendar days."),
    )
    risk_cases: list[RiskCase] = Field(default_factory=list, max_length=20)
    resources: list[ResourceCapacity] = Field(default_factory=list, max_length=MAX_RESOURCES)


def _working(calendar: Calendar, day: date) -> bool:
    return day.weekday() in calendar.weekdays and day not in calendar.shutdowns


def _snap(calendar: Calendar, day: date) -> date:
    while not _working(calendar, day):
        day += _ONE
    return day


def _advance(calendar: Calendar, day: date, days: int) -> date:
    # Half-open dates: one day starting Friday occupies Friday, with next
    # available handoff Monday (or the first subsequent working day).
    direction = _ONE if days >= 0 else -_ONE
    remaining = abs(days)
    while remaining:
        day += direction
        if _working(calendar, day):
            remaining -= 1
    return day


def _topology(activities: dict[str, Activity]):
    outgoing = defaultdict(list)
    degree = {}
    for key, activity in activities.items():
        if len(set(activity.predecessors)) != len(activity.predecessors):
            raise ValueError(f"Duplicate predecessor for {key}.")
        degree[key] = len(activity.predecessors)
        for parent in activity.predecessors:
            if parent not in activities:
                raise ValueError(f"Unknown predecessor {parent} for {key}.")
            outgoing[parent].append(key)
    ready = [key for key, count in degree.items() if not count]
    heapq.heapify(ready)
    order = []
    while ready:
        key = heapq.heappop(ready)
        order.append(key)
        for dependent in outgoing[key]:
            degree[dependent] -= 1
            if not degree[dependent]:
                heapq.heappush(ready, dependent)
    if len(order) != len(activities):
        raise ValueError("The network contains a dependency cycle.")
    return order, outgoing


def _scenario(request, activities, order, outgoing, plan, resources):
    changes = {change.activity: change for change in plan.changes}
    if len(changes) != len(plan.changes) or changes.keys() - activities.keys():
        raise ValueError(f"{plan.id}: change targets must be known and unique.")
    delays = defaultdict(int)
    delay_sources = defaultdict(list)
    for event in plan.delays:
        if len(set(event.activities)) != len(event.activities) or set(event.activities) - activities.keys():
            raise ValueError(f"{plan.id}: shared delay targets must be known and unique.")
        for key in event.activities:
            delays[key] += event.days
            delay_sources[key].append(event.source)
    start, finish, duration, sources = {}, {}, {}, {}
    calendar = request.calendar
    for key in order:
        activity = activities[key]
        change = changes.get(key)
        release = change.release if change and change.release is not None else activity.release
        duration[key] = (change.duration if change and change.duration is not None else activity.duration) + delays[key]
        if duration[key] > 3660:
            raise ValueError(f"{plan.id}: combined duration exceeds 3660 workdays for {key}.")
        start[key] = _snap(calendar, max(request.project_start, release or request.project_start,
                                         *(finish[parent] for parent in activity.predecessors)))
        finish[key] = _advance(calendar, start[key], duration[key])
        sources[key] = [activity.source, *([change.source] if change else []), *delay_sources[key]]
    completion = max(finish.values())
    latest = {}
    for key in reversed(order):
        end_by = min((latest[dependent] for dependent in outgoing[key]), default=completion)
        latest[key] = _advance(calendar, end_by, -duration[key])
    result = {"id": plan.id, "finish_boundary": completion.isoformat(),
            "calendar_days_late": max(0, (completion - request.required_finish).days) if request.required_finish else None,
            "critical_activity_ids": sorted(key for key in order if latest[key] == start[key]),
            "activities": [{"id": key, "start": start[key].isoformat(), "finish_boundary": finish[key].isoformat(),
                            "latest_start": latest[key].isoformat(), "working_duration": duration[key],
                            "critical": latest[key] == start[key], "sources": sources[key]} for key in order]}
    if resources:
        result["resource_capacity"] = assess_capacity(resources, activities, start, finish)
    return result


def assess_network(request: NetworkRequest) -> dict:
    activities = {item.id: item for item in request.activities}
    if len(activities) != len(request.activities):
        raise ValueError("Activity IDs must be unique.")
    resources = {resource.id: resource for resource in request.resources}
    if len(resources) != len(request.resources):
        raise ValueError("Resource IDs must be unique.")
    assignment_count = sum(len(activity.resource_demand) for activity in request.activities)
    if assignment_count > MAX_RESOURCE_ASSIGNMENTS:
        raise ValueError(f"Supply at most {MAX_RESOURCE_ASSIGNMENTS} resource assignments.")
    if assignment_count * (1 + len(request.plans) + len(request.risk_cases)) > 1_000_000:
        raise ValueError("Resource assignments across scenarios exceed the local capacity assessment budget.")
    for activity in request.activities:
        unknown = activity.resource_demand.keys() - resources.keys()
        if unknown:
            raise ValueError(f"{activity.id}: no capacity supplied for {', '.join(sorted(unknown))}.")
    ids = [plan.id for plan in [*request.plans, *request.risk_cases]]
    if "baseline" in ids or len(set(ids)) != len(ids):
        raise ValueError("Scenario IDs must be unique and cannot be baseline.")
    if request.risk_cases and sum(case.probability for case in request.risk_cases) != Decimal("1"):
        raise ValueError("Risk-case probabilities must sum to 1 for a mutually exclusive, exhaustive model.")
    order, outgoing = _topology(activities)
    try:
        baseline = _scenario(request, activities, order, outgoing, Plan(id="baseline"), resources)
        alternatives = [_scenario(request, activities, order, outgoing, plan, resources) for plan in request.plans]
        risk_cases = [(_scenario(request, activities, order, outgoing, case, resources), case) for case in request.risk_cases]
    except OverflowError as exc:
        raise ValueError("Network duration exceeds the representable date range.") from exc
    for option in alternatives:
        option["calendar_days_recovered"] = (date.fromisoformat(baseline["finish_boundary"]) -
                                               date.fromisoformat(option["finish_boundary"])).days
    distribution = None
    if risk_cases:
        ordered = sorted(risk_cases, key=lambda pair: pair[0]["finish_boundary"])
        critical = {key: Decimal(0) for key in activities}
        cumulative = Decimal(0)
        finish_p50 = finish_p90 = None
        late = Decimal(0)
        over_capacity = Decimal(0)
        for scenario, case in ordered:
            cumulative += case.probability
            finish = scenario["finish_boundary"]
            if finish_p50 is None and cumulative >= Decimal("0.5"):
                finish_p50 = finish
            if finish_p90 is None and cumulative >= Decimal("0.9"):
                finish_p90 = finish
            if scenario["calendar_days_late"]:
                late += case.probability
            if resources and scenario["resource_capacity"]["status"] == "over_capacity":
                over_capacity += case.probability
            for key in scenario["critical_activity_ids"]:
                critical[key] += case.probability
        distribution = {
            "finish_p50_boundary": finish_p50, "finish_p90_boundary": finish_p90,
            "late_probability": float(late) if request.required_finish else None,
            "activity_critical_probability": {key: float(value) for key, value in sorted(critical.items())},
            "cases": [{"id": case.id, "probability": float(case.probability),
                       "probability_source": case.probability_source, "finish_boundary": scenario["finish_boundary"],
                       "critical_activity_ids": scenario["critical_activity_ids"]} for scenario, case in ordered],
            "qualification": "Conditional on the supplied mutually exclusive, exhaustive joint cases; not a calibrated forecast.",
        }
        if resources:
            distribution["resource_over_capacity_case_weight"] = float(over_capacity)
            for entry, (scenario, _) in zip(distribution["cases"], ordered):
                entry["resource_capacity_status"] = scenario["resource_capacity"]["status"]
    return {"baseline": baseline, "plans": alternatives, "risk_distribution": distribution,
            "limitations": ["Finish dates are exclusive working boundaries.",
                            "Scenario events are assumptions with sources, not probabilities or supplier commitments.",
                            "Finish-to-start dependencies only; shared capacity is not leveled."]}
