"""Critical paths for activities that follow equipment handoff."""
from __future__ import annotations

from collections import deque
from typing import Annotated, ClassVar

from pydantic import BaseModel, Field

from .checks import WeekFact
from .scope import Text
from .telemetry import ReviewedOutput, measured


class Stage(BaseModel, extra="forbid"):
    id: Text
    duration: WeekFact
    depends_on: list[str] = Field(default_factory=list)


class StageForecast(BaseModel):
    id: str
    start_offset_weeks: int
    finish_offset_weeks: int
    float_weeks: int
    source: str


class StagePlan(ReviewedOutput):
    weeks_after_handoff: int
    completion_driver_ids: list[str]
    critical_stage_ids: list[str]
    stages: list[StageForecast]
    review_owner: ClassVar[str] = "project_planner"



@measured
def assess_stage_path(stages: Annotated[list[Stage], Field(min_length=1, max_length=200)]) -> StagePlan:
    """Calculate the longest path from handoff to completion of every required stage."""
    by_id = {stage.id: stage for stage in stages}
    if not 1 <= len(stages) <= 200 or len(by_id) != len(stages):
        raise ValueError("Supply one to 200 stages with unique IDs.")
    outgoing: dict[str, list[str]] = {stage.id: [] for stage in stages}
    pending = {}
    for stage in stages:
        parents = set(stage.depends_on)
        if not parents <= by_id.keys() or len(parents) != len(stage.depends_on):
            raise ValueError(f"Stage {stage.id!r} has unknown or repeated dependencies.")
        for parent in stage.depends_on:
            outgoing[parent].append(stage.id)
        pending[stage.id] = len(parents)

    ready = deque(key for key in by_id if pending[key] == 0)
    ordered = []
    starts: dict[str, int] = {}
    finishes: dict[str, int] = {}
    while ready:
        key = ready.popleft()
        stage = by_id[key]
        ordered.append(key)
        starts[key] = max((finishes[parent] for parent in stage.depends_on), default=0)
        finishes[key] = starts[key] + stage.duration.value
        for child in outgoing[key]:
            pending[child] -= 1
            if pending[child] == 0:
                ready.append(child)
    if len(ordered) != len(by_id):
        raise ValueError("Stage dependencies contain a cycle. Confirm the project sequence.")

    completion = max(finishes.values())
    late_starts: dict[str, int] = {}
    for key in reversed(ordered):
        late_finish = min((late_starts[child] for child in outgoing[key]), default=completion)
        late_starts[key] = late_finish - by_id[key].duration.value
    return StagePlan(
        weeks_after_handoff=completion,
        completion_driver_ids=[key for key in ordered if not outgoing[key] and finishes[key] == completion],
        critical_stage_ids=[key for key in ordered if late_starts[key] == starts[key]],
        stages=[StageForecast(id=key, start_offset_weeks=starts[key], finish_offset_weeks=finishes[key],
                              float_weeks=late_starts[key] - starts[key], source=by_id[key].duration.source) for key in ordered],
        confidence=1.0,
        confidence_basis=(
            "All stage durations carry sources, every dependency resolves and the graph is acyclic; "
            "the result is arithmetic on the supplied durations, not a delivery forecast."
        ),
        needs_human=[],
        limitations=[
            "Durations are inputs, not commitments; confirm the stage list is complete.",
            "Calendars, holidays, resource limits, inspections and approvals are not modeled.",
        ],
    )
