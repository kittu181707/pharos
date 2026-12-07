"""Constant whole-day capacity checks for an already-calculated CPM scenario."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from itertools import islice

MAX_RESOURCES = 100
MAX_RESOURCE_ASSIGNMENTS = 100_000
MAX_DETAILS = 50
MAX_ID_SAMPLE = 12


def assess_capacity(resources, activities, start: dict[str, date], finish: dict[str, date]) -> dict:
    # Each activity occupies [start, finish), on project working days only.
    # Both boundaries are working dates. An event span between distinct
    # boundaries therefore contains at least one working date.
    events = defaultdict(lambda: defaultdict(list))
    for key in sorted(activities):
        if start[key] == finish[key]:
            continue
        for resource, units in activities[key].resource_demand.items():
            events[resource][start[key]].append((key, units))
            events[resource][finish[key]].append((key, -units))
    summaries = []
    conflicts = []
    periods = 0
    for key in sorted(resources):
        resource = resources[key]
        active = {}
        load = peak = overloads = 0
        by_day = events[key]
        days = sorted(by_day)
        for idx, day in enumerate(days[:-1]):
            # Aggregate starts and finishes on this boundary before checking;
            # activities touching at a handoff never share capacity.
            for activity, units in by_day[day]:
                load += units
                if units > 0:
                    active[activity] = units
                else:
                    active.pop(activity)
            peak = max(peak, load)
            if load <= resource.units:
                continue
            overloads += 1
            periods += 1
            if len(conflicts) < MAX_DETAILS:
                conflicts.append({
                    "resource_id": key, "start": day.isoformat(), "end_boundary": days[idx + 1].isoformat(),
                    "capacity_units": resource.units, "demand_units": load, "shortfall_units": load - resource.units,
                    "active_activity_count": len(active),
                    "activity_ids_sample": list(islice(active, MAX_ID_SAMPLE)),
                })
        summaries.append({"id": key, "capacity_units": resource.units, "capacity_source": resource.source,
                          "peak_demand_units": peak, "overloaded_intervals": overloads})
    return {
        "status": "over_capacity" if periods else "within_declared_capacity",
        "overloaded_intervals": periods, "omitted_interval_details": periods - len(conflicts),
        "conflicts": conflicts, "resources": summaries,
        "qualification": "Constant declared demand and capacity on the project working calendar only. CPM dates are unchanged; this is not leveling.",
    }
