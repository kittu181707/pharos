"""Dependency-aware schedule simulation, resource leveling, split shipments, and Monte Carlo engine."""

from __future__ import annotations

import re

import heapq
import math
import random
from collections import defaultdict
from time import perf_counter
from typing import Annotated, ClassVar, Literal, TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .telemetry import ReviewedOutput, ToolOutput, measured

if TYPE_CHECKING:
    from .schedule_import import NormalizedSchedule


RelType = Literal["FS", "SS", "FF", "SF"]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Weeks = Annotated[float, Field(ge=0, le=5200, allow_inf_nan=False)]
MAX_TASKS = 5_000
MAX_LINKS = 20_000
MAX_SCENARIO_TASK_RUNS = 200_000


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DurationDist(_Input):
    """Stochastic duration distribution for Monte Carlo simulation."""

    kind: Literal["fixed", "pert", "triangular", "empirical"] = "fixed"
    optimistic: Weeks = 0.0
    mode: Weeks = 0.0
    pessimistic: Weeks = 0.0
    lambd: float = Field(default=4.0, gt=0.0, le=20)
    samples: list[Weeks] = Field(default_factory=list, max_length=2_000)

    @model_validator(mode="after")
    def validate_params(self) -> "DurationDist":
        if self.kind in {"pert", "triangular"}:
            if not (self.optimistic <= self.mode <= self.pessimistic):
                raise ValueError("DurationDist requires optimistic <= mode <= pessimistic.")
        elif self.kind == "empirical":
            if not self.samples:
                raise ValueError("Empirical DurationDist requires at least one sample.")
            if any(s < 0 for s in self.samples):
                raise ValueError("Empirical samples must be non-negative.")
        return self

    def sample(self, rng: random.Random) -> float:
        if self.kind == "fixed":
            return self.mode
        if self.kind == "empirical":
            return float(rng.choice(self.samples))
        a, m, b = self.optimistic, self.mode, self.pessimistic
        if b <= a:
            return a
        if self.kind == "triangular":
            return rng.triangular(a, b, m)
        # Beta-PERT
        span = b - a
        alpha = 1.0 + self.lambd * (m - a) / span
        beta = 1.0 + self.lambd * (b - m) / span
        return a + rng.betavariate(alpha, beta) * span

    def expected(self) -> float:
        if self.kind == "fixed":
            return self.mode
        if self.kind == "empirical":
            return sum(self.samples) / len(self.samples)
        if self.kind == "triangular":
            return (self.optimistic + self.mode + self.pessimistic) / 3.0
        return (self.optimistic + self.lambd * self.mode + self.pessimistic) / (self.lambd + 2.0)


class ResourceCapacity(_Input):
    """Finite capacity pool for installation crews, cranes, manufacturing lines, or logistics."""

    resource_id: Label
    capacity: int = Field(default=1, ge=1, le=10_000, strict=True)
    source: Source | None = None
    source_quote: Quote | None = None
    kind: Literal["installation", "manufacturing", "logistics", "general"] = "general"


class TaskDependency(_Input):
    """Directed dependency between two simulation tasks."""

    predecessor_id: Label
    rel_type: RelType = "FS"
    lag_weeks: float = Field(default=0.0, ge=-5200, le=5200)


class ShipmentLot(_Input):
    """One lot of a split shipment with optional staged installation duration."""

    lot_id: Label
    quantity_fraction: float = Field(gt=0.0, le=1.0)
    ready_week: Weeks
    install_duration_weeks: Weeks = 0.0
    resource_id: Label | None = None


class SimTask(_Input):
    """Simulation task or PO line with dependencies, resources, and optional uncertainty."""

    task_id: Label
    name: str = Field(default="", max_length=200)
    source: Source | None = None
    source_quote: Quote | None = None
    duration_weeks: Weeks = 0.0
    duration_dist: DurationDist | None = None
    earliest_start_week: Weeks = 0.0
    predecessors: list[Label] = Field(default_factory=list, max_length=100)
    dependencies: list[TaskDependency] = Field(default_factory=list, max_length=100)
    resource_requirements: dict[Label, Annotated[int, Field(ge=1, le=10_000, strict=True)]] = Field(default_factory=dict, max_length=32)
    mfg_group: Label | None = None
    logistics_group: Label | None = None
    is_milestone: bool = False
    priority: int = 0
    split_lots: list[ShipmentLot] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_splits(self) -> "SimTask":
        if self.split_lots:
            if len({lot.lot_id for lot in self.split_lots}) != len(self.split_lots):
                raise ValueError("A split shipment cannot repeat lot IDs.")
            if not math.isclose(sum(lot.quantity_fraction for lot in self.split_lots), 1.0, abs_tol=1e-8):
                raise ValueError("Split shipment quantities must sum to 100%.")
            if any(dep.rel_type != "FS" for dep in self.all_dependencies()):
                raise ValueError("Split shipment upstream dependencies support finish-to-start only.")
            if self.mfg_group or self.duration_dist or self.duration_weeks:
                raise ValueError("Represent parent manufacturing and duration as a separate predecessor before splitting lots.")
        return self

    def all_dependencies(self) -> list[TaskDependency]:
        seen: dict[tuple[str, str, float], TaskDependency] = {}
        for p in self.predecessors:
            dep = TaskDependency(predecessor_id=p, rel_type="FS", lag_weeks=0.0)
            seen[(dep.predecessor_id, dep.rel_type, dep.lag_weeks)] = dep
        for dep in self.dependencies:
            seen[(dep.predecessor_id, dep.rel_type, dep.lag_weeks)] = dep
        return list(seen.values())


class ScheduledTaskResult(BaseModel):
    """Deterministic schedule result for a single task."""

    task_id: str
    start_week: float
    finish_week: float
    duration_weeks: float
    total_float_weeks: float | None = None
    is_critical: bool | None = None
    delayed_by_resource: bool = False


class DeterministicScheduleResult(ToolOutput):
    """Result of deterministic dependency + capacity-leveled scheduling."""

    completion_week: float
    tasks: dict[str, ScheduledTaskResult]
    milestone_weeks: dict[str, float]
    critical_path_ids: list[str]
    resource_peak_usage: dict[str, int] = Field(default_factory=dict)
    elapsed_ms: float = 0.0


class PercentileSummary(BaseModel):
    p10: float
    p50: float
    p80: float
    p90: float
    p95: float
    mean: float
    min: float
    max: float


class ScheduleSimulationRequest(_Input):
    tasks: list[SimTask] = Field(min_length=1, max_length=MAX_TASKS)
    resources: list[ResourceCapacity] = Field(default_factory=list, max_length=128)
    n_simulations: int = Field(default=500, ge=1, le=2_000, strict=True)
    seed: int = Field(default=42, ge=0, le=2**32 - 1, strict=True)
    target_milestone_ids: list[Label] | None = Field(default=None, max_length=64)
    deadline_week: Weeks | None = None
    deadline_source: Source | None = None
    deadline_source_quote: Quote | None = None

    @model_validator(mode="after")
    def check_sources(self) -> "ScheduleSimulationRequest":
        if any(task.source is None for task in self.tasks) or any(resource.source is None for resource in self.resources):
            raise ValueError("Every task and finite resource needs a source reference.")
        if (self.deadline_week is None) != (self.deadline_source is None):
            raise ValueError("Supply the deadline week and its source together.")
        declared = {r.resource_id for r in self.resources}
        for task in self.tasks:
            for kind, group in (("mfg", task.mfg_group), ("logistics", task.logistics_group)):
                if group is not None and f"{kind}:{group}" not in declared:
                    raise ValueError(f"Declare sourced capacity for {kind} group {group}.")
        return self


class ScheduleEvidence(BaseModel):
    """A caller-supplied quote and the source reference (document and page) it was taken from."""

    subject: str
    source: str
    document: str
    page: int | None = None
    quote: str


_SOURCE_PAGE = re.compile(r"^(?P<document>.*?)[\s,;:(\-]*\bp(?:age|g|\.)?\s*(?P<page>\d{1,4})\b[)\s]*$", re.I)


def _evidence(subject: str, source: str | None, quote: str | None) -> ScheduleEvidence | None:
    """Pair a supplied quote with its source reference; a source like "Duration sources, page 1" names document and page."""
    if not source or not quote:
        return None
    m = _SOURCE_PAGE.match(source.strip())
    document = (m["document"] if m else source).strip(" ,;:-") or source
    return ScheduleEvidence(subject=subject, source=source, document=document, page=int(m["page"]) if m else None, quote=quote)


class MonteCarloResult(ReviewedOutput):
    """Result of dependency-aware Monte Carlo schedule simulation."""

    review_owner: ClassVar[str] = "project_planner"
    status: Literal["needs_human"] = "needs_human"
    confidence_basis: str = ("Caller references establish the scenario inputs, but no independent project outcomes or "
                             "calibrated duration forecasts establish decision confidence.")
    needs_human: list[str] = Field(default_factory=lambda: [
        "Project scheduler: confirm activity logic, calendars, and supplier durations.",
        "Procurement lead: check capacity and deadline against approved records.",
    ])
    task_sources: dict[str, str] = Field(default_factory=dict)
    resource_sources: dict[str, str] = Field(default_factory=dict)
    deadline_source: str | None = None
    evidence: list[ScheduleEvidence] = Field(
        default_factory=list, description="Document quotes the caller supplied for durations, resources and the deadline.")
    human_handoff_reason: str = ("Confirm durations, calendar assumptions and capacity against the project schedule. "
                                 "Probabilities are conditional on caller-supplied distributions, not calibrated forecasts.")
    limitations: list[str] = Field(default_factory=lambda: [
        "Continuous project weeks; no working-day or holiday calendar is applied. Use the dated schedule tools for that.",
        "Task duration distributions are sampled independently; group capacity does not calibrate correlated durations.",
        "Resource leveling uses a deterministic priority heuristic, not a globally optimal schedule.",
        "Dependency criticality is withheld when capacity constraints are modeled.",
    ])

    n_simulations: int
    seed: int
    completion: PercentileSummary
    milestones: dict[str, PercentileSummary]
    prob_on_time: float | None = None
    deadline_week: float | None = None
    deadline_scope: str | None = Field(default=None, description="What prob_on_time measures: project_finish or milestones:<ids>.")
    milestone_prob_on_time: dict[str, float] = Field(
        default_factory=dict, description="Per-milestone P(finish <= deadline); present whenever a deadline is given.")
    float_weeks: float | None = Field(
        default=None, description="Deadline week minus the median finish of what the deadline measures (negative = late).")
    float_basis: str | None = None
    criticality_scope: str = "project_finish"
    criticality_index: dict[str, float] = Field(default_factory=dict, description="Criticality against criticality_scope.")
    milestone_criticality: dict[str, dict[str, float]] = Field(
        default_factory=dict, description="Per target milestone: share of runs each task is on its longest path.")
    elapsed_ms: float = 0.0


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def _summarize_samples(samples: list[float]) -> PercentileSummary:
    s = sorted(samples)
    return PercentileSummary(
        p10=round(_percentile(s, 0.10), 4),
        p50=round(_percentile(s, 0.50), 4),
        p80=round(_percentile(s, 0.80), 4),
        p90=round(_percentile(s, 0.90), 4),
        p95=round(_percentile(s, 0.95), 4),
        mean=round(sum(s) / len(s), 4),
        min=round(s[0], 4),
        max=round(s[-1], 4),
    )


def expand_split_shipments(tasks: list[SimTask]) -> list[SimTask]:
    """Expand tasks with split_lots into per-lot arrival + staged installation sub-tasks."""
    expanded: list[SimTask] = []
    for task in tasks:
        if not task.split_lots:
            expanded.append(task)
            continue
        lot_install_ids: list[str] = []
        for lot in task.split_lots:
            lot_arr_id = f"{task.task_id}__lot_{lot.lot_id}_arrival"
            lot_inst_id = f"{task.task_id}__lot_{lot.lot_id}_install"
            # All lot arrivals inherit the parent's explicit readiness gate.
            expanded.append(
                SimTask(
                    task_id=lot_arr_id,
                    name=f"{task.name or task.task_id} Lot {lot.lot_id} Arrival",
                    duration_weeks=0.0,
                    earliest_start_week=max(task.earliest_start_week, lot.ready_week),
                    dependencies=task.all_dependencies(),
                    logistics_group=task.logistics_group,
                    priority=task.priority,
                )
            )
            reqs = dict(task.resource_requirements)
            if lot.resource_id:
                reqs[lot.resource_id] = reqs.get(lot.resource_id, 0) + 1
            expanded.append(
                SimTask(
                    task_id=lot_inst_id,
                    name=f"{task.name or task.task_id} Lot {lot.lot_id} Install",
                    duration_weeks=lot.install_duration_weeks,
                    predecessors=[lot_arr_id],
                    resource_requirements=reqs,
                    priority=task.priority,
                )
            )
            lot_install_ids.append(lot_inst_id)
        # Join node representing full task completion
        expanded.append(
            SimTask(
                task_id=task.task_id,
                name=task.name,
                duration_weeks=0.0,
                predecessors=lot_install_ids,
                is_milestone=task.is_milestone,
                priority=task.priority,
            )
        )
    return expanded


def _topological_order(tasks: list[SimTask]) -> tuple[list[SimTask], dict[str, int], list[list[tuple[int, RelType, float]]]]:
    """Compute topological order and pre-indexed predecessor tuples."""
    if not 1 <= len(tasks) <= MAX_TASKS:
        raise ValueError(f"Expanded schedule must contain 1 to {MAX_TASKS} tasks.")
    if sum(len(t.all_dependencies()) for t in tasks) > MAX_LINKS:
        raise ValueError("Schedule exceeds the dependency budget.")
    id_to_idx: dict[str, int] = {}
    for idx, t in enumerate(tasks):
        if t.task_id in id_to_idx:
            raise ValueError(f"Duplicate task_id: {t.task_id}")
        id_to_idx[t.task_id] = idx

    n = len(tasks)
    in_degree = [0] * n
    succs: list[list[int]] = [[] for _ in range(n)]
    preds: list[list[tuple[int, RelType, float]]] = [[] for _ in range(n)]

    for idx, t in enumerate(tasks):
        for dep in t.all_dependencies():
            if dep.predecessor_id not in id_to_idx:
                raise ValueError(f"Task '{t.task_id}' references unknown predecessor '{dep.predecessor_id}'.")
            p_idx = id_to_idx[dep.predecessor_id]
            if p_idx == idx:
                raise ValueError(f"Self-dependency on task '{t.task_id}'.")
            preds[idx].append((p_idx, dep.rel_type, dep.lag_weeks))
            succs[p_idx].append(idx)
            in_degree[idx] += 1

    queue = [(tasks[i].priority, tasks[i].task_id, i) for i in range(n) if in_degree[i] == 0]
    heapq.heapify(queue)
    order: list[int] = []
    while queue:
        _, _, u = heapq.heappop(queue)
        order.append(u)
        for v in succs[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                heapq.heappush(queue, (tasks[v].priority, tasks[v].task_id, v))

    if len(order) != n:
        raise ValueError("Cycle detected in schedule dependencies.")
    ordered_tasks = [tasks[i] for i in order]
    new_idx = {t.task_id: i for i, t in enumerate(ordered_tasks)}
    ordered_preds: list[list[tuple[int, RelType, float]]] = [[] for _ in range(n)]
    for new_i, t in enumerate(ordered_tasks):
        for dep in t.all_dependencies():
            ordered_preds[new_i].append((new_idx[dep.predecessor_id], dep.rel_type, dep.lag_weeks))
    return ordered_tasks, new_idx, ordered_preds


def _build_resource_map(
    tasks: list[SimTask], resources: list[ResourceCapacity] | None
) -> tuple[dict[str, int], list[dict[str, int]]]:
    """Merge explicit resources with shared mfg_group / logistics_group constraints."""
    cap_map: dict[str, int] = {r.resource_id: r.capacity for r in (resources or [])}
    if len(cap_map) != len(resources or []):
        raise ValueError("Resource capacity IDs must be unique.")
    if len(cap_map) > 128:
        raise ValueError("Schedule exceeds the finite-resource budget.")
    task_reqs: list[dict[str, int]] = []
    for t in tasks:
        reqs = dict(t.resource_requirements)
        if t.mfg_group:
            key = f"mfg:{t.mfg_group}"
            reqs[key] = reqs.get(key, 0) + 1
            cap_map.setdefault(key, 1)
        if t.logistics_group:
            key = f"logistics:{t.logistics_group}"
            reqs[key] = reqs.get(key, 0) + 1
            cap_map.setdefault(key, 1)
        for r_id in reqs:
            if r_id not in cap_map:
                raise ValueError(f"Task references an undeclared finite resource: {r_id}.")
            if reqs[r_id] > cap_map[r_id]:
                raise ValueError(f"Task requirements exceed the declared capacity for {r_id}.")
        task_reqs.append(reqs)
    if len(cap_map) > 128:
        raise ValueError("Schedule exceeds the finite-resource budget.")
    return cap_map, task_reqs


def _find_feasible_start(
    es: float,
    dur: float,
    reqs: dict[str, int],
    cap_map: dict[str, int],
    allocations: dict[str, list[tuple[float, float, int]]],
) -> float:
    """Find earliest start >= es where all required resources have sufficient capacity over [t, t + dur)."""
    if dur <= 0.0 or not reqs:
        return es
    t = es
    while True:
        end = t + dur
        conflict_next: float | None = None
        for r_id, need in reqs.items():
            cap = cap_map[r_id]
            if need > cap:
                raise ValueError(f"Task requires {need} units of '{r_id}', exceeding capacity {cap}.")
            intervals = allocations[r_id]
            if not intervals:
                continue
            # Sweep only allocations overlapping this candidate interval. End
            # events release capacity before starts at the same boundary.
            events = [(max(t, lo), qty) for lo, hi, qty in intervals if hi > t and lo < end]
            events += [(hi, -qty) for lo, hi, qty in intervals if t < hi < end and lo < end]
            used = 0
            for pt, delta in sorted(events):
                used += delta
                if used + need > cap:
                    conflict_next = min(hi for lo, hi, _ in intervals if lo <= pt < hi)
                    break
            if conflict_next is not None:
                break
        if conflict_next is None:
            return t
        t = conflict_next


def _run_single_pass(
    ordered_tasks: list[SimTask],
    ordered_preds: list[list[tuple[int, RelType, float]]],
    durations: list[float],
    cap_map: dict[str, int],
    task_reqs: list[dict[str, int]],
) -> tuple[list[float], list[float], list[bool]]:
    """Execute one forward pass with dependency propagation and optional resource leveling."""
    n = len(ordered_tasks)
    starts = [0.0] * n
    finishes = [0.0] * n
    delayed = [False] * n
    has_resources = bool(cap_map)
    allocations: dict[str, list[tuple[float, float, int]]] = defaultdict(list) if has_resources else {}

    for i in range(n):
        t = ordered_tasks[i]
        dur = durations[i]
        es = t.earliest_start_week
        for p_idx, rel, lag in ordered_preds[i]:
            if rel == "FS":
                cand = finishes[p_idx] + lag
            elif rel == "SS":
                cand = starts[p_idx] + lag
            elif rel == "FF":
                cand = finishes[p_idx] + lag - dur
            else:  # SF
                cand = starts[p_idx] + lag - dur
            if cand > es:
                es = cand
        if has_resources and task_reqs[i] and dur > 0.0:
            leveled = _find_feasible_start(es, dur, task_reqs[i], cap_map, allocations)
            if leveled > es + 1e-9:
                delayed[i] = True
            es = leveled
            end = es + dur
            for r_id, need in task_reqs[i].items():
                allocations[r_id].append((es, end, need))
        else:
            end = es + dur
        starts[i] = es
        finishes[i] = end
    return starts, finishes, delayed


@measured
def schedule_deterministic(
    tasks: list[SimTask],
    resources: list[ResourceCapacity] | None = None,
) -> DeterministicScheduleResult:
    """Compute dependency-aware, capacity-leveled schedule with critical path and float."""
    t0 = perf_counter()
    expanded = expand_split_shipments(tasks)
    ordered, id_to_idx, preds = _topological_order(expanded)
    cap_map, task_reqs = _build_resource_map(ordered, resources)
    durations = [t.duration_dist.expected() if t.duration_dist else t.duration_weeks for t in ordered]

    starts, finishes, delayed = _run_single_pass(ordered, preds, durations, cap_map, task_reqs)
    completion = max(finishes, default=0.0)

    # Backward pass for total float (on dependency network)
    n = len(ordered)
    lf = [completion] * n
    ls = [completion - durations[i] for i in range(n)]
    succ_deps: list[list[tuple[int, RelType, float]]] = [[] for _ in range(n)]
    for i in range(n):
        for p_idx, rel, lag in preds[i]:
            succ_deps[p_idx].append((i, rel, lag))

    for i in range(n - 1, -1, -1):
        dur = durations[i]
        if succ_deps[i]:
            best_lf = completion
            for s_idx, rel, lag in succ_deps[i]:
                if rel == "FS":
                    cand = ls[s_idx] - lag
                elif rel == "SS":
                    cand = ls[s_idx] - lag + dur
                elif rel == "FF":
                    cand = lf[s_idx] - lag
                else:  # SF
                    cand = lf[s_idx] - lag + dur
                if cand < best_lf:
                    best_lf = cand
            lf[i] = best_lf
            ls[i] = best_lf - dur

    task_results: dict[str, ScheduledTaskResult] = {}
    milestones: dict[str, float] = {}
    critical_ids: list[str] = []
    for i, t in enumerate(ordered):
        flt = max(0.0, round(ls[i] - starts[i], 4))
        is_crit = None if cap_map else (ls[i] - starts[i] <= 1e-6)
        if is_crit:
            critical_ids.append(t.task_id)
        task_results[t.task_id] = ScheduledTaskResult(
            task_id=t.task_id,
            start_week=round(starts[i], 4),
            finish_week=round(finishes[i], 4),
            duration_weeks=round(durations[i], 4),
            total_float_weeks=None if cap_map else flt,
            is_critical=is_crit,
            delayed_by_resource=delayed[i],
        )
        if t.is_milestone:
            milestones[t.task_id] = round(finishes[i], 4)

    peak_usage: dict[str, int] = {}
    if cap_map:
        for r_id in cap_map:
            events: list[tuple[float, int]] = []
            for i in range(n):
                need = task_reqs[i].get(r_id, 0)
                if need > 0 and durations[i] > 0:
                    events.append((starts[i], need))
                    events.append((finishes[i], -need))
            events.sort(key=lambda x: (x[0], x[1]))
            cur = 0
            mx = 0
            for _, delta in events:
                cur += delta
                if cur > mx:
                    mx = cur
            peak_usage[r_id] = mx

    return DeterministicScheduleResult(
        completion_week=round(completion, 4),
        tasks=task_results,
        milestone_weeks=milestones,
        critical_path_ids=critical_ids,
        resource_peak_usage=peak_usage,
        elapsed_ms=round(1000.0 * (perf_counter() - t0), 3),
    )


@measured
def run_monte_carlo(
    tasks: list[SimTask],
    resources: list[ResourceCapacity] | None = None,
    n_simulations: int = 500,
    seed: int = 42,
    target_milestone_ids: list[str] | None = None,
    deadline_week: float | None = None,
) -> MonteCarloResult:
    """Run dependency-aware Monte Carlo schedule simulation (PERT/triangular/empirical)."""
    if isinstance(n_simulations, bool) or not isinstance(n_simulations, int) or not 1 <= n_simulations <= 2_000:
        raise ValueError("n_simulations must be between 1 and 2,000.")
    if deadline_week is not None and (not math.isfinite(deadline_week) or deadline_week < 0):
        raise ValueError("A deadline must be finite and nonnegative.")
    t0 = perf_counter()
    expanded = expand_split_shipments(tasks)
    ordered, id_to_idx, preds = _topological_order(expanded)
    cap_map, task_reqs = _build_resource_map(ordered, resources)
    rng = random.Random(seed)
    n = len(ordered)

    if n * n_simulations > MAX_SCENARIO_TASK_RUNS or (cap_map and n * n * n_simulations > 2_000_000):
        raise ValueError("Schedule exceeds the simulation-work budget; reduce the scenario count or task graph.")
    all_ms = {t.task_id for t in ordered if t.is_milestone}
    ms_ids = target_milestone_ids if target_milestone_ids is not None else sorted(all_ms)
    if len(ms_ids) > 64 or len(set(ms_ids)) != len(ms_ids) or any(mid not in all_ms for mid in ms_ids):
        raise ValueError("Choose at most 64 unique, explicitly declared milestones.")
    ms_indices = [(mid, id_to_idx[mid]) for mid in ms_ids]
    explicit_targets = target_milestone_ids is not None and bool(ms_ids)
    deadline_scope = None
    if deadline_week is not None:
        deadline_scope = f"milestones:{','.join(ms_ids)}" if explicit_targets else "project_finish"
    ms_crit_on = bool(ms_indices) and len(ms_indices) * n * n_simulations <= 2_000_000 and not cap_map
    ms_crit_counts = {mid: [0] * n for mid, _ in ms_indices} if ms_crit_on else {}
    ms_on_time = {mid: 0 for mid, _ in ms_indices}
    successors = [[] for _ in ordered]
    for successor, dependencies in enumerate(preds):
        for predecessor, rel, lag in dependencies:
            successors[predecessor].append((successor, rel, lag))

    comp_samples: list[float] = []
    ms_samples: dict[str, list[float]] = {mid: [] for mid, _ in ms_indices}
    crit_counts = [0] * n
    on_time_count = 0

    for _ in range(n_simulations):
        durations = [
            t.duration_dist.sample(rng) if t.duration_dist else t.duration_weeks
            for t in ordered
        ]
        starts, finishes, _ = _run_single_pass(ordered, preds, durations, cap_map, task_reqs)
        comp = max(finishes, default=0.0)
        comp_samples.append(comp)
        if deadline_week is not None:
            scope_finish = max((finishes[i] for _, i in ms_indices), default=0.0) if explicit_targets else comp
            if scope_finish <= deadline_week:
                on_time_count += 1
        for mid, m_idx in ms_indices:
            ms_samples[mid].append(finishes[m_idx])
            if deadline_week is not None and finishes[m_idx] <= deadline_week:
                ms_on_time[mid] += 1
        if not cap_map:
            latest = [comp - d for d in durations]
            for i in range(n - 1, -1, -1):
                for successor, rel, lag in successors[i]:
                    offset = (durations[i] if rel in {"FS", "FF"} else 0.0)
                    if rel in {"FF", "SF"}:
                        offset -= durations[successor]
                    latest[i] = min(latest[i], latest[successor] - offset - lag)
                if latest[i] - starts[i] <= 1e-6:
                    crit_counts[i] += 1
            for mid, m_idx in ms_indices if ms_crit_on else []:
                # Longest path to this milestone only: tasks that cannot affect it are never critical for it.
                inf = float("inf")
                lt = [inf] * n
                lt[m_idx] = finishes[m_idx] - durations[m_idx]
                for i in range(m_idx, -1, -1):
                    for successor, rel, lag in successors[i]:
                        if lt[successor] == inf:
                            continue
                        offset = (durations[i] if rel in {"FS", "FF"} else 0.0)
                        if rel in {"FF", "SF"}:
                            offset -= durations[successor]
                        lt[i] = min(lt[i], lt[successor] - offset - lag)
                    if lt[i] != inf and lt[i] - starts[i] <= 1e-6:
                        ms_crit_counts[mid][i] += 1

    crit_index = {
        ordered[i].task_id: round(crit_counts[i] / n_simulations, 4)
        for i in range(n)
        if crit_counts[i] > 0
    }

    result = MonteCarloResult(
        n_simulations=n_simulations,
        seed=seed,
        completion=_summarize_samples(comp_samples),
        milestones={mid: _summarize_samples(vals) for mid, vals in ms_samples.items()},
        prob_on_time=round(on_time_count / n_simulations, 4) if deadline_week is not None else None,
        deadline_week=deadline_week,
        deadline_scope=deadline_scope,
        milestone_prob_on_time=({m: round(c / n_simulations, 4) for m, c in ms_on_time.items()}
                                if deadline_week is not None else {}),
        criticality_scope="project_finish" if not cap_map else "withheld_capacity_constrained",
        criticality_index=crit_index,
        milestone_criticality={m: {ordered[i].task_id: round(c / n_simulations, 4) for i, c in enumerate(cs) if c > 0}
                               for m, cs in ms_crit_counts.items()},
        elapsed_ms=round(1000.0 * (perf_counter() - t0), 3),
    )
    if deadline_week is not None:
        if explicit_targets and ms_ids:
            result.float_weeks = round(deadline_week - max(result.milestones[m].p50 for m in ms_ids), 4)
            result.float_basis = f"deadline minus the median finish of milestone(s) {', '.join(ms_ids)}"
        else:
            result.float_weeks = round(deadline_week - result.completion.p50, 4)
            result.float_basis = "deadline minus the median project finish"
    if deadline_week is not None and not explicit_targets:
        result.limitations.append(
            "No target milestone was named, so prob_on_time is the probability that the whole project finish (every task) "
            "meets the deadline; read milestone_prob_on_time for the deadline milestone itself.")
    if explicit_targets:
        result.limitations.append("criticality_index is against the project finish; milestone_criticality is per target milestone.")
    return result


@measured
def simulate_schedule_risk(request: ScheduleSimulationRequest) -> MonteCarloResult:
    """Run a sourced, provisional scenario, not a supplier outcome prediction."""
    result = run_monte_carlo(
        request.tasks, request.resources, request.n_simulations, request.seed,
        request.target_milestone_ids, request.deadline_week,
    )
    result.task_sources = {t.task_id: t.source for t in request.tasks if t.source is not None}
    result.resource_sources = {r.resource_id: r.source for r in request.resources if r.source is not None}
    result.deadline_source = request.deadline_source
    found = [_evidence(f"task {t.task_id}", t.source, t.source_quote) for t in request.tasks]
    found += [_evidence(f"resource {r.resource_id}", r.source, r.source_quote) for r in request.resources]
    found.append(_evidence("deadline", request.deadline_source, request.deadline_source_quote))
    result.evidence = [e for e in found if e is not None]
    return result


# --- Event-triggered recalculation (additive layer over the engine above) ---

class ScheduleEvent(_Input):
    """Triggering event for schedule and recovery recalculation."""

    event_type: Literal["supplier_delay", "expedite", "capacity_change", "lot_split", "date_update"]
    target_id: Label
    delta_weeks: float = Field(default=0.0, ge=-5200, le=5200)
    new_duration_weeks: Weeks | None = None
    new_earliest_start_week: Weeks | None = None
    new_capacity: int | None = Field(default=None, ge=1, le=10_000, strict=True)
    new_lots: list[ShipmentLot] | None = Field(default=None, max_length=32)
    description: str = Field(default="", max_length=300)


class RecoveryPlanComparison(BaseModel):
    plan_id: str
    description: str
    completion_week: float
    recovered_weeks: float
    meets_deadline: bool | None = None


class RecoveryRecalcResult(ReviewedOutput):
    """Deterministic what-if recalculation; a scenario comparison, not a forecast."""

    status: Literal["needs_human"] = "needs_human"
    confidence_basis: str = ("Deterministic recalculation of caller-supplied durations and events; no independent "
                             "outcomes establish that the events or recovery effects will occur as modeled.")
    needs_human: list[str] = Field(default_factory=lambda: [
        "Project scheduler: confirm the triggering events and each recovery option's effect against supplier records.",
    ])
    limitations: list[str] = Field(default_factory=lambda: [
        "Single deterministic scenario per option; use run_monte_carlo on the adjusted tasks for a range of outcomes.",
        "Event effects are caller-supplied; this tool does not verify them.",
    ])
    baseline_completion_week: float
    impacted_completion_week: float
    slip_weeks: float
    events_applied: int
    impacted_milestones: dict[str, float]
    recovery_plans: list[RecoveryPlanComparison] = Field(default_factory=list)
    best_recovery_plan_id: str | None = None
    events_unmatched: list[str] = Field(default_factory=list)


def apply_schedule_events(
    tasks: list[SimTask],
    events: list[ScheduleEvent],
    resources: list[ResourceCapacity] | None = None,
    unmatched: list[str] | None = None,
) -> tuple[list[SimTask], list[ResourceCapacity]]:
    """Return updated copies of tasks and resources after applying triggering events.

    Events naming an unknown task are skipped and, when ``unmatched`` is given, recorded there.
    """
    task_map = {t.task_id: t.model_copy(deep=True) for t in tasks}
    res_map = {r.resource_id: r.model_copy(deep=True) for r in (resources or [])}

    for ev in events:
        if ev.event_type == "capacity_change":
            if ev.new_capacity is None:
                continue
            if ev.target_id in res_map:
                res_map[ev.target_id].capacity = ev.new_capacity
            else:
                res_map[ev.target_id] = ResourceCapacity(resource_id=ev.target_id, capacity=ev.new_capacity)
            continue
        task = task_map.get(ev.target_id)
        if task is None:
            if unmatched is not None:
                unmatched.append(f"{ev.event_type}:{ev.target_id}")
            continue
        if ev.event_type in {"supplier_delay", "expedite", "date_update"}:
            if ev.new_duration_weeks is not None:
                task.duration_weeks = ev.new_duration_weeks
            elif ev.delta_weeks != 0.0 and task.duration_dist is None:
                task.duration_weeks = max(0.0, task.duration_weeks + ev.delta_weeks)
            if ev.new_earliest_start_week is not None:
                task.earliest_start_week = ev.new_earliest_start_week
            d = task.duration_dist
            if d is not None and ev.delta_weeks != 0.0:
                if d.kind == "fixed":
                    d.mode = max(0.0, d.mode + ev.delta_weeks)
                elif d.kind in {"pert", "triangular"}:
                    d.optimistic = max(0.0, d.optimistic + ev.delta_weeks)
                    d.mode = max(0.0, d.mode + ev.delta_weeks)
                    d.pessimistic = max(0.0, d.pessimistic + ev.delta_weeks)
                else:
                    d.samples = [max(0.0, s + ev.delta_weeks) for s in d.samples]
        elif ev.event_type == "lot_split" and ev.new_lots is not None:
            task.split_lots = list(ev.new_lots)
            task.duration_weeks = 0.0
            task.duration_dist = None
    return list(task_map.values()), list(res_map.values())


@measured
def recalculate_on_event(
    tasks: list[SimTask],
    events: list[ScheduleEvent],
    resources: list[ResourceCapacity] | None = None,
    deadline_week: float | None = None,
    recovery_options: dict[str, list[ScheduleEvent]] | None = None,
) -> RecoveryRecalcResult:
    """Event-triggered schedule recalculation and recovery option ranking."""
    base = schedule_deterministic(tasks, resources)
    unmatched: list[str] = []
    impacted_tasks, impacted_resources = apply_schedule_events(tasks, events, resources, unmatched)
    events_applied = len(events) - len(unmatched)
    impacted = schedule_deterministic(impacted_tasks, impacted_resources)

    plans: list[RecoveryPlanComparison] = []
    for plan_id, plan_events in (recovery_options or {}).items():
        rec_tasks, rec_resources = apply_schedule_events(impacted_tasks, plan_events, impacted_resources, unmatched)
        rec = schedule_deterministic(rec_tasks, rec_resources)
        plans.append(RecoveryPlanComparison(
            plan_id=plan_id,
            description="; ".join(e.description or f"{e.event_type}:{e.target_id}" for e in plan_events),
            completion_week=rec.completion_week,
            recovered_weeks=round(impacted.completion_week - rec.completion_week, 4),
            meets_deadline=(rec.completion_week <= deadline_week) if deadline_week is not None else None,
        ))
    plans.sort(key=lambda p: (-p.recovered_weeks, p.completion_week, p.plan_id))
    return RecoveryRecalcResult(
        baseline_completion_week=base.completion_week,
        impacted_completion_week=impacted.completion_week,
        slip_weeks=round(impacted.completion_week - base.completion_week, 4),
        events_applied=events_applied,
        impacted_milestones=impacted.milestone_weeks,
        recovery_plans=plans,
        best_recovery_plan_id=plans[0].plan_id if plans and plans[0].recovered_weeks > 0 else None,
        events_unmatched=sorted(set(unmatched)),
    )


def sim_tasks_from_normalized(schedule: "NormalizedSchedule") -> list[SimTask]:
    """Convert an imported NormalizedSchedule into SimTask objects.

    Continuous weeks only: calendar holidays and resource assignments are not carried over
    (declare sourced ResourceCapacity pools explicitly before adding requirements).
    """
    known = {i.item_id for i in schedule.items if not i.is_summary}
    deps_by_succ: dict[str, list[TaskDependency]] = defaultdict(list)
    for dep in schedule.dependencies:
        if dep.predecessor_id not in known or dep.successor_id not in known:
            continue
        deps_by_succ[dep.successor_id].append(TaskDependency(
            predecessor_id=dep.predecessor_id, rel_type=dep.rel_type, lag_weeks=round(dep.lag_days / 5.0, 4)))
    tasks: list[SimTask] = []
    for item in schedule.items:
        if item.is_summary:
            continue
        cal = schedule.calendars.get(item.calendar_id or "")
        days_per_week = len(cal.working_days) if cal and cal.working_days else 5
        tasks.append(SimTask(
            task_id=item.item_id, name=item.name[:200],
            source=f"{schedule.source_format}:{schedule.project_id}:{item.item_id}"[:600],
            duration_weeks=round(item.duration_days / max(1, days_per_week), 4),
            earliest_start_week=float(max(0, item.early_start_week or 0)),
            dependencies=deps_by_succ.get(item.item_id, []),
            is_milestone=item.is_milestone,
        ))
    return tasks
