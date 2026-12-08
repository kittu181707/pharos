"""Review sourced split shipments and stage installation in a local planning scenario."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .schedule_network import ID, Activity, Calendar, Days, NetworkRequest, Units, assess_network


class OrderLine(BaseModel, extra="forbid"):
    id: ID
    unit: ID
    ordered_quantity: Units
    source: ID


class Shipment(BaseModel, extra="forbid"):
    id: ID
    line_id: ID
    unit: ID
    quantity: Units | None
    arrival: date | None
    status: Literal["stated", "conditional", "withdrawn"]
    source: ID

    @model_validator(mode="after")
    def withdrawn_is_undated(self):
        if self.status == "withdrawn" and self.arrival is not None:
            raise ValueError("A withdrawn shipment cannot supply an active arrival date.")
        return self


class Allocation(BaseModel, extra="forbid"):
    shipment_id: ID
    quantity: Units
    source: ID


class Stage(BaseModel, extra="forbid"):
    id: ID
    duration: Days
    source: ID
    predecessors: list[ID] = Field(default_factory=list, max_length=100)
    allocations: list[Allocation] = Field(default_factory=list, max_length=100)


class Request(BaseModel, extra="forbid"):
    project_start: date
    calendar: Calendar = Field(default_factory=Calendar)
    order_lines: list[OrderLine] = Field(min_length=1, max_length=500)
    shipments: list[Shipment] = Field(max_length=2000)
    stages: list[Stage] = Field(min_length=1, max_length=500)


def _index(items, name):
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError(f"Duplicate {name} ID.")
    return result


def _stage_order(stages: dict[str, Stage]):
    successors = defaultdict(list)
    remaining = {}
    for stage in stages.values():
        if len(set(stage.predecessors)) != len(stage.predecessors):
            raise ValueError(f"Duplicate predecessor for stage {stage.id!r}.")
        remaining[stage.id] = len(stage.predecessors)
        for predecessor in stage.predecessors:
            if predecessor not in stages:
                raise ValueError(f"Unknown predecessor {predecessor!r} for stage {stage.id!r}.")
            successors[predecessor].append(stage.id)
    queue = deque(sorted(key for key, indegree in remaining.items() if not indegree))
    order = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for next_stage in sorted(successors[current]):
            remaining[next_stage] -= 1
            if not remaining[next_stage]:
                queue.append(next_stage)
    if len(order) != len(stages):
        raise ValueError("Installation stages contain a dependency cycle.")
    return order


def assess_shipments(request: Request) -> dict:
    lines = _index(request.order_lines, "order line")
    shipments = _index(request.shipments, "shipment")
    stages = _index(request.stages, "stage")
    active_known = defaultdict(int)
    for shipment in shipments.values():
        line = lines.get(shipment.line_id)
        if line is None or line.unit != shipment.unit:
            raise ValueError(f"Shipment {shipment.id!r} must match an ordered line and its exact unit.")
        if shipment.quantity is not None and shipment.status != "withdrawn":
            active_known[line.id] += shipment.quantity
            if active_known[line.id] > line.ordered_quantity:
                raise ValueError(f"Active shipment quantities exceed ordered line {line.id!r}.")
    allocated = defaultdict(int)
    per_line = defaultdict(int)
    direct = {}
    sources = {}
    for stage in stages.values():
        if len({allocation.shipment_id for allocation in stage.allocations}) != len(stage.allocations):
            raise ValueError(f"Stage {stage.id!r} allocates the same shipment more than once.")
        gaps = []
        releases = []
        evidence = []
        for allocation in stage.allocations:
            shipment = shipments.get(allocation.shipment_id)
            if shipment is None:
                raise ValueError(f"Unknown shipment {allocation.shipment_id!r} for stage {stage.id!r}.")
            line = lines[shipment.line_id]
            allocated[shipment.id] += allocation.quantity
            per_line[line.id] += allocation.quantity
            if shipment.quantity is not None and allocated[shipment.id] > shipment.quantity:
                raise ValueError(f"Allocations exceed shipment {shipment.id!r} quantity.")
            if per_line[line.id] > line.ordered_quantity:
                raise ValueError(f"Installation allocations exceed ordered line {line.id!r}.")
            reasons = []
            if shipment.status != "stated":
                reasons.append(shipment.status)
            if shipment.quantity is None:
                reasons.append("unknown_quantity")
            if shipment.arrival is None:
                reasons.append("unknown_arrival")
            if reasons:
                gaps.append({"shipment_id": shipment.id, "reasons": reasons})
            else:
                releases.append(shipment.arrival)
            evidence.append({"shipment_id": shipment.id, "line_id": line.id, "unit": line.unit,
                             "allocated_quantity": allocation.quantity, "allocation_source": allocation.source,
                             "shipment_source": shipment.source, "order_source": line.source})
        direct[stage.id] = (gaps, max(releases, default=None))
        sources[stage.id] = evidence
    blocked = {}
    activities = []
    for stage_id in _stage_order(stages):
        stage = stages[stage_id]
        gaps, release = direct[stage_id]
        upstream = [predecessor for predecessor in stage.predecessors if predecessor in blocked]
        if gaps or upstream:
            blocked[stage_id] = {"shipment_gaps": gaps, "blocked_predecessors": upstream}
        else:
            activities.append(Activity(id=stage.id, duration=stage.duration, source=stage.source,
                                       predecessors=stage.predecessors, release=release))
    planned = {}
    if activities:
        network = assess_network(NetworkRequest(project_start=request.project_start, calendar=request.calendar,
                                                activities=activities))
        planned = {activity["id"]: activity for activity in network["baseline"]["activities"]}
    allocated_by_line = defaultdict(int)
    for stage_id in planned:
        for row in sources[stage_id]:
            allocated_by_line[row["line_id"]] += row["allocated_quantity"]
    coverage = {line.id: {"ordered_quantity": line.ordered_quantity, "unit": line.unit,
                          "allocated_quantity": per_line[line.id],
                          "scheduled_install_quantity": allocated_by_line[line.id]} for line in lines.values()}
    complete = not blocked and all(allocated_by_line[line.id] == line.ordered_quantity for line in lines.values())
    return {
        "status": "full_quantity_scenario" if complete else "incomplete_handoff",
        "handoff_finish_boundary": max(row["finish_boundary"] for row in planned.values()) if complete else None,
        "quantity_coverage": coverage,
        "stages": [
            {"id": key, "status": "scheduled_scenario" if key in planned else "blocked",
             "schedule": planned.get(key), "blockers": blocked.get(key),
             "allocation_evidence": sources[key]} for key in sorted(stages)
        ],
        "limitations": [
            "Buyer-reviewed stated dates are planning inputs, not verified delivery commitments.",
            "Only explicitly allocated whole quantities of one exact unit; no automatic allocation or unit conversion.",
            "Conditional, withdrawn or undated quantities block their stages, not unrelated ready stages.",
            "Single reviewed project calendar, finish-to-start dependencies, and no capacity or supplier validation.",
        ],
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args(argv)
    try:
        result = assess_shipments(Request.model_validate_json(args.input.read_bytes()))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
