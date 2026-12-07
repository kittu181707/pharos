"""Bounded serial resource scheduling, separate from the CPM assessment."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel, Field

from .schedule_network import Activity, Calendar, ResourceCapacity, _topology, _working

MAX_ACTIVITIES = 2_000
MAX_WORKDAYS = 10_000
MAX_CALENDAR_DAYS = 80_000
MAX_CELL_CHECKS = 2_000_000
DAY = timedelta(days=1)


class LevelingRequest(BaseModel, extra="forbid"):
    project_start: date
    calendar: Calendar = Field(default_factory=Calendar)
    activities: list[Activity] = Field(min_length=1, max_length=MAX_ACTIVITIES)
    resources: list[ResourceCapacity] = Field(min_length=1, max_length=100)


def level_resources(request: LevelingRequest) -> dict:
    """Place tasks in lexical topological order into earliest feasible slots."""
    activities = {task.id: task for task in request.activities}
    resources = {resource.id: resource for resource in request.resources}
    if len(activities) != len(request.activities) or len(resources) != len(request.resources):
        raise ValueError("Activity and resource IDs must each be unique.")
    if sum(len(task.predecessors) for task in activities.values()) > 50_000:
        raise ValueError("Leveling supports at most 50,000 precedence edges.")
    order, _ = _topology(activities)
    report = {
        "heuristic": "lexical_topological_earliest_feasible",
        "qualification": "Non-optimal planning estimate with fixed renewable capacities on one shared calendar; "
                         "does not modify CPM, validate commitments, or split activities.",
        "resources": [resources[key].model_dump() for key in sorted(resources)],
    }
    impossible = []
    for key in order:
        task = activities[key]
        for resource_id, units in sorted(task.resource_demand.items()):
            if resource_id not in resources:
                raise ValueError(f"{key}: no capacity supplied for {resource_id}.")
            if task.duration and units > resources[resource_id].units:
                impossible.append({"activity_id": key, "resource_id": resource_id, "demand_units": units,
                                   "capacity_units": resources[resource_id].units})
    if impossible:
        return {**report, "status": "impossible_declared_demand", "conflicts": impossible[:50],
                "omitted_conflicts": max(0, len(impossible) - 50)}

    calendar_days = 0
    workdates = []
    cursor = request.project_start

    def extend() -> None:
        nonlocal cursor, calendar_days
        while not _working(request.calendar, cursor):
            cursor += DAY
            calendar_days += 1
            if calendar_days >= MAX_CALENDAR_DAYS:
                raise _Limit("calendar_span")
        if len(workdates) > MAX_WORKDAYS or calendar_days >= MAX_CALENDAR_DAYS:
            raise _Limit("calendar_span")
        workdates.append(cursor)
        if cursor < date.max:
            cursor += DAY
            calendar_days += 1

    def at(index: int) -> date:
        while index >= len(workdates):
            if workdates and workdates[-1] == date.max:
                raise _Limit("date_range")
            extend()
        return workdates[index]

    # Resolve releases once in chronological order. Indices advance only
    # on project working days; a boundary is available for the next task.
    release_index = {}
    idx = 0
    load = defaultdict(dict)
    finish, cpm_finish = {}, {}
    placements = []
    checks = 0
    try:
        for key, task in sorted(activities.items(), key=lambda pair: pair[1].release or request.project_start):
            release = task.release or request.project_start
            while at(idx) < release:
                idx += 1
            release_index[key] = idx

        for key in order:
            task = activities[key]
            cpm_finish[key] = max(release_index[key], max((cpm_finish[p] for p in task.predecessors), default=0)) + task.duration
            start = max(release_index[key], max((finish[p] for p in task.predecessors), default=0))
            demand = sorted(task.resource_demand.items())
            while True:
                end = start + task.duration
                if end > MAX_WORKDAYS:
                    raise _Limit("workday_horizon")
                blocked = None
                if demand:
                    for day in range(start, end):
                        for resource_id, units in demand:
                            checks += 1
                            if checks > MAX_CELL_CHECKS:
                                raise _Limit("capacity_checks")
                            if load[resource_id].get(day, 0) + units > resources[resource_id].units:
                                blocked = day
                                break
                        if blocked is not None:
                            break
                if blocked is None:
                    break
                # Any later start through the blocked day would still
                # occupy that day for this non-preemptible task.
                start = blocked + 1
            for resource_id, units in demand:
                usage = load[resource_id]
                for day in range(start, end):
                    usage[day] = usage.get(day, 0) + units
            finish[key] = end
            placements.append({"id": key, "start": at(start).isoformat(), "finish_boundary": at(end).isoformat(),
                               "working_duration": task.duration, "source": task.source})
    except OverflowError:
        return {**report, "status": "not_scheduled", "reason": "date_range"}
    except _Limit as exc:
        return {**report, "status": "not_scheduled", "reason": str(exc)}

    lower = max(cpm_finish.values())
    for resource_id, resource in resources.items():
        work = sum(task.duration * task.resource_demand.get(resource_id, 0) for task in activities.values())
        lower = max(lower, (work + resource.units - 1) // resource.units)
    end = max(finish.values())
    return {**report, "status": "scheduled", "activities": placements, "finish_boundary": at(end).isoformat(),
            "lower_bound_workdays": lower, "cpm_lower_bound_workdays": max(cpm_finish.values()),
            "heuristic_gap_workdays": end - lower}


class _Limit(Exception):
    pass
