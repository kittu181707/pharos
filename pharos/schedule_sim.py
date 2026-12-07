"""Dependency-aware schedule simulation, resource leveling, split shipments, and Monte Carlo engine."""

from __future__ import annotations

import math
import random
from collections import defaultdict, deque
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .schedule_import import NormalizedSchedule, RelType
from .telemetry import ToolOutput, measured


class DurationDist(BaseModel):
    """Stochastic duration distribution for Monte Carlo simulation."""

    kind: Literal["fixed", "pert", "triangular", "empirical"] = "fixed"
    optimistic: float = Field(default=0.0, ge=0.0)
    mode: float = Field(default=0.0, ge=0.0)
    pessimistic: float = Field(default=0.0, ge=0.0)
    lambd: float = Field(default=4.0, gt=0.0)
    samples: list[float] = Field(default_factory=list)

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


class ResourceCapacity(BaseModel):
    """Finite capacity pool for installation crews, cranes, manufacturing lines, or logistics."""

    resource_id: str
    capacity: int = Field(default=1, ge=1)
    kind: Literal["installation", "manufacturing", "logistics", "general"] = "general"


class TaskDependency(BaseModel):
    """Directed dependency between two simulation tasks."""

    predecessor_id: str
    rel_type: RelType = "FS"
    lag_weeks: float = 0.0


class ShipmentLot(BaseModel):
    """One lot of a split shipment with optional staged installation duration."""

    lot_id: str
    quantity_fraction: float = Field(gt=0.0, le=1.0)
    ready_week: float = Field(ge=0.0)
    install_duration_weeks: float = Field(default=0.0, ge=0.0)
    resource_id: str | None = None


class SimTask(BaseModel):
    """Simulation task or PO line with dependencies, resources, and optional uncertainty."""

    task_id: str
    name: str = ""
    duration_weeks: float = Field(default=0.0, ge=0.0)
    duration_dist: DurationDist | None = None
    earliest_start_week: float = Field(default=0.0, ge=0.0)
    predecessors: list[str] = Field(default_factory=list)
    dependencies: list[TaskDependency] = Field(default_factory=list)
    resource_requirements: dict[str, int] = Field(default_factory=dict)
    mfg_group: str | None = None
    logistics_group: str | None = None
    is_milestone: bool = False
    priority: int = 0
    split_lots: list[ShipmentLot] = Field(default_factory=list)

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
    total_float_weeks: float = 0.0
    is_critical: bool = False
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


class MonteCarloResult(ToolOutput):
    """Result of dependency-aware Monte Carlo schedule simulation."""

    n_simulations: int
    seed: int
    completion: PercentileSummary
    milestones: dict[str, PercentileSummary]
    prob_on_time: float | None = None
    deadline_week: float | None = None
    criticality_index: dict[str, float] = Field(default_factory=dict)
    elapsed_ms: float = 0.0


class ScheduleEvent(BaseModel):
    """Triggering event for schedule and recovery recalculation."""

    event_type: Literal["supplier_delay", "expedite", "capacity_change", "lot_split", "date_update"]
    target_id: str
    delta_weeks: float = 0.0
    new_duration_weeks: float | None = None
    new_earliest_start_week: float | None = None
    new_capacity: int | None = None
    new_lots: list[ShipmentLot] | None = None
    description: str = ""


class RecoveryPlanComparison(BaseModel):
    plan_id: str
    description: str
    completion_week: float
    recovered_weeks: float
    meets_deadline: bool | None = None


class RecoveryRecalcResult(ToolOutput):
    """Result of event-triggered schedule and recovery recalculation."""

    baseline_completion_week: float
    impacted_completion_week: float
    slip_weeks: float
    events_applied: int
    impacted_milestones: dict[str, float]
    recovery_plans: list[RecoveryPlanComparison] = Field(default_factory=list)
    best_recovery_plan_id: str | None = None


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
        for idx, lot in enumerate(task.split_lots):
            lot_arr_id = f"{task.task_id}__lot_{lot.lot_id}_arrival"
            lot_inst_id = f"{task.task_id}__lot_{lot.lot_id}_install"
            # Lot arrival inherits upstream dependencies of the parent task on the first lot or all lots
            expanded.append(
                SimTask(
                    task_id=lot_arr_id,
                    name=f"{task.name or task.task_id} Lot {lot.lot_id} Arrival",
                    duration_weeks=0.0,
                    earliest_start_week=max(task.earliest_start_week, lot.ready_week),
                    dependencies=task.all_dependencies() if idx == 0 else [],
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

    queue = deque(
        sorted((i for i in range(n) if in_degree[i] == 0), key=lambda i: (tasks[i].priority, tasks[i].task_id))
    )
    order: list[int] = []
    while queue:
        u = queue.popleft()
        order.append(u)
        for v in succs[u]:
            in_degree[v] -= 1
            if in_degree[v] == 0:
                queue.append(v)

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
            cap_map.setdefault(r_id, 1)
        task_reqs.append(reqs)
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
            # Check overlap at t and at any interval start inside (t, end)
            check_points = [t]
            for s_i, e_i, _ in intervals:
                if t < s_i < end:
                    check_points.append(s_i)
            for pt in check_points:
                used = 0
                min_end = None
                for s_i, e_i, q_i in intervals:
                    if s_i <= pt < e_i:
                        used += q_i
                        if min_end is None or e_i < min_end:
                            min_end = e_i
                if used + need > cap:
                    if min_end is not None and (conflict_next is None or min_end < conflict_next):
                        conflict_next = min_end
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
        is_crit = flt <= 1e-6 and (finishes[i] >= completion - 1e-6 or any(ls[s] - starts[i] <= 1e-6 for s, _, _ in succ_deps[i]))
        if is_crit:
            critical_ids.append(t.task_id)
        task_results[t.task_id] = ScheduledTaskResult(
            task_id=t.task_id,
            start_week=round(starts[i], 4),
            finish_week=round(finishes[i], 4),
            duration_weeks=round(durations[i], 4),
            total_float_weeks=flt,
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
    if n_simulations < 1:
        raise ValueError("n_simulations must be at least 1.")
    t0 = perf_counter()
    expanded = expand_split_shipments(tasks)
    ordered, id_to_idx, preds = _topological_order(expanded)
    cap_map, task_reqs = _build_resource_map(ordered, resources)
    rng = random.Random(seed)
    n = len(ordered)

    ms_ids = target_milestone_ids or [t.task_id for t in ordered if t.is_milestone]
    ms_indices = [(mid, id_to_idx[mid]) for mid in ms_ids if mid in id_to_idx]

    comp_samples: list[float] = []
    ms_samples: dict[str, list[float]] = {mid: [] for mid, _ in ms_indices}
    crit_counts = [0] * n
    on_time_count = 0

    for _ in range(n_simulations):
        durations = [
            t.duration_dist.sample(rng) if t.duration_dist else t.duration_weeks
            for t in ordered
        ]
        _, finishes, _ = _run_single_pass(ordered, preds, durations, cap_map, task_reqs)
        comp = max(finishes, default=0.0)
        comp_samples.append(comp)
        if deadline_week is not None and comp <= deadline_week:
            on_time_count += 1
        for mid, m_idx in ms_indices:
            ms_samples[mid].append(finishes[m_idx])
        for i in range(n):
            if finishes[i] >= comp - 1e-6:
                crit_counts[i] += 1

    crit_index = {
        ordered[i].task_id: round(crit_counts[i] / n_simulations, 4)
        for i in range(n)
        if crit_counts[i] > 0
    }

    return MonteCarloResult(
        n_simulations=n_simulations,
        seed=seed,
        completion=_summarize_samples(comp_samples),
        milestones={mid: _summarize_samples(vals) for mid, vals in ms_samples.items()},
        prob_on_time=round(on_time_count / n_simulations, 4) if deadline_week is not None else None,
        deadline_week=deadline_week,
        criticality_index=crit_index,
        elapsed_ms=round(1000.0 * (perf_counter() - t0), 3),
    )


def apply_schedule_events(
    tasks: list[SimTask],
    events: list[ScheduleEvent],
    resources: list[ResourceCapacity] | None = None,
) -> tuple[list[SimTask], list[ResourceCapacity]]:
    """Return updated copies of tasks and resources after applying triggering events."""
    task_map = {t.task_id: t.model_copy(deep=True) for t in tasks}
    res_map = {r.resource_id: r.model_copy(deep=True) for r in (resources or [])}

    for ev in events:
        if ev.event_type == "capacity_change":
            if ev.target_id in res_map and ev.new_capacity is not None:
                res_map[ev.target_id].capacity = max(1, ev.new_capacity)
            elif ev.new_capacity is not None:
                res_map[ev.target_id] = ResourceCapacity(resource_id=ev.target_id, capacity=max(1, ev.new_capacity))
            continue

        task = task_map.get(ev.target_id)
        if task is None:
            continue
        if ev.event_type in {"supplier_delay", "expedite", "date_update"}:
            if ev.new_duration_weeks is not None:
                task.duration_weeks = max(0.0, ev.new_duration_weeks)
            elif ev.delta_weeks != 0.0:
                task.duration_weeks = max(0.0, task.duration_weeks + ev.delta_weeks)
            if ev.new_earliest_start_week is not None:
                task.earliest_start_week = max(0.0, ev.new_earliest_start_week)
            if task.duration_dist is not None and ev.delta_weeks != 0.0:
                d = task.duration_dist
                if d.kind == "fixed":
                    d.mode = max(0.0, d.mode + ev.delta_weeks)
                elif d.kind in {"pert", "triangular"}:
                    d.optimistic = max(0.0, d.optimistic + ev.delta_weeks)
                    d.mode = max(0.0, d.mode + ev.delta_weeks)
                    d.pessimistic = max(0.0, d.pessimistic + ev.delta_weeks)
                elif d.kind == "empirical":
                    d.samples = [max(0.0, s + ev.delta_weeks) for s in d.samples]
        elif ev.event_type == "lot_split" and ev.new_lots is not None:
            task.split_lots = list(ev.new_lots)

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
    base_res = schedule_deterministic(tasks, resources)
    impacted_tasks, impacted_resources = apply_schedule_events(tasks, events, resources)
    impacted_res = schedule_deterministic(impacted_tasks, impacted_resources)

    plans: list[RecoveryPlanComparison] = []
    for plan_id, plan_events in (recovery_options or {}).items():
        rec_tasks, rec_resources = apply_schedule_events(impacted_tasks, plan_events, impacted_resources)
        rec_res = schedule_deterministic(rec_tasks, rec_resources)
        recovered = round(impacted_res.completion_week - rec_res.completion_week, 4)
        plans.append(
            RecoveryPlanComparison(
                plan_id=plan_id,
                description="; ".join(e.description or f"{e.event_type}:{e.target_id}" for e in plan_events),
                completion_week=rec_res.completion_week,
                recovered_weeks=recovered,
                meets_deadline=(rec_res.completion_week <= deadline_week) if deadline_week is not None else None,
            )
        )
    plans.sort(key=lambda p: (-p.recovered_weeks, p.completion_week, p.plan_id))
    best_id = plans[0].plan_id if plans and plans[0].recovered_weeks > 0 else None

    return RecoveryRecalcResult(
        baseline_completion_week=base_res.completion_week,
        impacted_completion_week=impacted_res.completion_week,
        slip_weeks=round(impacted_res.completion_week - base_res.completion_week, 4),
        events_applied=len(events),
        impacted_milestones=impacted_res.milestone_weeks,
        recovery_plans=plans,
        best_recovery_plan_id=best_id,
    )


def sim_tasks_from_normalized(schedule: NormalizedSchedule) -> list[SimTask]:
    """Convert a NormalizedSchedule (from P6/MSP) into SimTask objects."""
    deps_by_succ: dict[str, list[TaskDependency]] = defaultdict(list)
    for dep in schedule.dependencies:
        deps_by_succ[dep.successor_id].append(
            TaskDependency(
                predecessor_id=dep.predecessor_id,
                rel_type=dep.rel_type,
                lag_weeks=round(dep.lag_days / 5.0, 4),
            )
        )
    tasks: list[SimTask] = []
    for item in schedule.items:
        if item.is_summary:
            continue
        cal = schedule.calendars.get(item.calendar_id or "")
        days_per_week = len(cal.working_days) if cal and cal.working_days else 5
        dur_weeks = round(item.duration_days / max(1, days_per_week), 4)
        tasks.append(
            SimTask(
                task_id=item.item_id,
                name=item.name,
                duration_weeks=dur_weeks,
                earliest_start_week=float(item.early_start_week or 0),
                dependencies=deps_by_succ.get(item.item_id, []),
                resource_requirements={rid: 1 for rid in item.resource_ids},
                is_milestone=item.is_milestone,
            )
        )
    return tasks
