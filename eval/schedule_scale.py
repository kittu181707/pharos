"""Benchmark Pharos CPM on a generated procurement DAG, with a workday-index oracle."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import statistics
import time
from datetime import date, timedelta
from itertools import pairwise
from random import Random

from pharos.schedule_network import NetworkRequest, assess_network

START = date(2027, 1, 4)
HOLIDAYS = {date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 17)}
WEEKDAYS = {0, 1, 2, 3, 4}
REQUIRED_FINISH = date(2027, 3, 5)


def fixture(lines: int, seed: int) -> dict:
    """Four activities per PO, interleaved zones, shared gates and equipment."""
    if not 1 <= lines <= 4_000:
        raise ValueError("Use 1 to 4000 procurement lines.")
    rng = Random(seed)
    zones = (lines + 39) // 40
    resources = [
        {"id": f"crew-{zone % 8}", "units": 7, "source": "synthetic shared crew roster"}
        for zone in range(min(zones, 8))
    ] + [{"id": "site-crane", "units": 9, "source": "synthetic site allocation"}]
    activities = []

    def add(key, days, parents=(), demand=None, release=None):
        activities.append({
            "id": key, "duration": days, "source": f"synthetic procurement schedule:{key}",
            "predecessors": list(parents), "resource_demand": demand or {}, "release": release,
        })

    add("engineering", 3)
    crane_shipments = []
    expedited = []
    final_gates = []
    for zone in range(zones):
        gate = f"zone-{zone:03d}"
        add(gate + "-ready", rng.randrange(8, 21))
        installed = []
        for index in range(zone * 40, min((zone + 1) * 40, lines)):
            po = f"po-{index:04d}"
            factory_days = rng.randrange(12, 35)
            heavy = index % 5 == 0
            deadline = START + timedelta(days=rng.randrange(0, 9))
            add(po + "-approval", rng.randrange(2, 7), ["engineering"], release=deadline)
            add(po + "-manufacture", factory_days, [po + "-approval"])
            add(po + "-shipment", rng.randrange(2, 8), [po + "-manufacture"])
            add(po + "-install", rng.randrange(1, 4), [po + "-shipment", gate + "-ready"],
                {f"crew-{zone % 8}": 1, **({"site-crane": 1} if heavy else {})})
            if heavy:
                crane_shipments.append(po + "-shipment")
            if index % 4 == 0:
                expedited.append({"activity": po + "-manufacture", "duration": factory_days - 5,
                                  "source": "synthetic expedite option"})
            installed.append(po + "-install")
        add(gate + "-acceptance", 1, installed)
        final_gates.append(gate + "-acceptance")
    add("turnover", 0, final_gates)
    return {
        "project_start": START, "calendar": {"shutdowns": HOLIDAYS, "weekdays": WEEKDAYS},
        "required_finish": REQUIRED_FINISH, "activities": activities, "resources": resources,
        "plans": [{"id": "expedite", "changes": expedited}],
        "risk_cases": [
            {"id": "normal", "probability": "0.7", "probability_source": "synthetic case weight"},
            {"id": "freight", "probability": "0.3", "probability_source": "synthetic case weight",
             "delays": [{"activities": crane_shipments, "days": 6, "source": "synthetic shared disruption"}]},
        ],
    }


def _require(condition, label):
    if not condition:
        raise ValueError(f"Schedule invariant failed: {label}.")


def _reference(raw, plan):
    # Integer indexes (not repeated date arithmetic): this fixture remains
    # within 240 calendar days, while requests can be arbitrarily larger.
    days = [raw["project_start"] + timedelta(days=n) for n in range(240)]
    workdays = [day for day in days if day.weekday() in raw["calendar"]["weekdays"]
                and day not in raw["calendar"]["shutdowns"]]
    forward = {}
    by_id = {act["id"]: act for act in raw["activities"]}
    changes = {change["activity"]: change["duration"] for change in plan.get("changes", [])}
    delays = {}
    for event in plan.get("delays", []):
        for key in event["activities"]:
            delays[key] = event["days"] + delays.get(key, 0)
    # The fixture is generated topologically; the production input is shuffled.
    for act in raw["activities"]:
        key = act["id"]
        release = next(i for i, day in enumerate(workdays) if day >= (act["release"] or raw["project_start"]))
        start = max([release, *(forward[parent][1] for parent in act["predecessors"])])
        duration = changes.get(key, act["duration"]) + delays.get(key, 0)
        forward[key] = (start, start + duration)
    completion = max(end for _, end in forward.values())
    latest = {key: completion for key in by_id}
    for key in reversed(by_id):
        start, end = forward[key]
        latest[key] -= end - start
        for parent in by_id[key]["predecessors"]:
            latest[parent] = min(latest[parent], latest[key])
    critical = {key for key, (start, _) in forward.items() if latest[key] == start}
    _require(completion < len(workdays), "fixture exceeds oracle horizon")
    capacities = {row["id"]: row["units"] for row in raw["resources"]}
    demand = {key: [0] * (completion + 1) for key in capacities}
    boundaries = {key: set() for key in capacities}
    for key, (start, end) in forward.items():
        if start == end:
            continue
        for resource, units in by_id[key]["resource_demand"].items():
            boundaries[resource].update((start, end))
            for i in range(start, end):
                demand[resource][i] += units
    peak = {key: max(load) for key, load in demand.items()}
    overloads = {(key, workdays[start].isoformat(), workdays[end].isoformat()): demand[key][start]
                 for key, points in boundaries.items() for start, end in pairwise(sorted(points))
                 if demand[key][start] > capacities[key]}
    return forward, latest, workdays, workdays[completion], critical, peak, overloads


def _check_scenario(result, reference, deadline):
    forward, latest, workdays, completion, critical, peak, overloads = reference
    key = result["id"]
    _require(result["finish_boundary"] == completion.isoformat(), f"{key}: finish")
    _require(result["calendar_days_late"] == max(0, (completion - deadline).days), f"{key}: deadline")
    _require(set(result["critical_activity_ids"]) == critical, f"{key}: critical set")
    actual = {row["id"]: row for row in result["activities"]}
    _require(len(actual) == len(result["activities"]) and actual.keys() == forward.keys(), f"{key}: activity roster")
    for ident, (start, end) in forward.items():
        row = actual[ident]
        _require((row["start"], row["finish_boundary"], row["latest_start"], row["working_duration"], row["critical"]) ==
                 (workdays[start].isoformat(), workdays[end].isoformat(), workdays[latest[ident]].isoformat(), end - start,
                  ident in critical), f"{key}: schedule for {ident}")
    capacity = result["resource_capacity"]
    _require({row["id"]: row["peak_demand_units"] for row in capacity["resources"]} == peak, f"{key}: resource peaks")
    _require(capacity["status"] == ("over_capacity" if overloads else "within_declared_capacity"),
             f"{key}: resource status")
    _require(capacity["overloaded_intervals"] == len(overloads), f"{key}: overload interval count")
    observed = {(row["resource_id"], row["start"], row["end_boundary"]): row["demand_units"]
                for row in capacity["conflicts"]}
    _require(len(observed) == len(capacity["conflicts"]) and observed.items() <= overloads.items(),
             f"{key}: overload details")
    _require(capacity["omitted_interval_details"] == len(overloads) - len(observed), f"{key}: omitted overload intervals")


def _check_risks(result, raw):
    distribution = result["risk_distribution"]
    expected = [(_reference(raw, case), case) for case in raw["risk_cases"]]
    expected.sort(key=lambda item: item[0][3])
    _require(len(distribution["cases"]) == len(expected), "risk roster")
    critical_weights = {row["id"]: 0.0 for row in raw["activities"]}
    p50 = p90 = None
    cumulative = late = overload = 0.0
    for actual, (reference, case) in zip(distribution["cases"], expected, strict=True):
        weight = float(case["probability"])
        cumulative += weight
        finish = reference[3]
        overloaded = bool(reference[6])
        _require((actual["id"], actual["finish_boundary"], actual["probability"], actual["resource_capacity_status"]) ==
                 (case["id"], finish.isoformat(), weight, "over_capacity" if overloaded else "within_declared_capacity"),
                 "joint risk case finish, weight and capacity")
        _require(set(actual["critical_activity_ids"]) == reference[4], "risk critical roster")
        for activity in reference[4]:
            critical_weights[activity] += weight
        late += weight if finish > raw["required_finish"] else 0
        overload += weight if overloaded else 0
        p50 = p50 or (finish if cumulative >= 0.5 else None)
        p90 = p90 or (finish if cumulative >= 0.9 else None)
    _require(distribution["activity_critical_probability"] == critical_weights, "criticality weights")
    _require(distribution["finish_p50_boundary"] == p50.isoformat(), "weighted median")
    _require(distribution["finish_p90_boundary"] == p90.isoformat(), "weighted p90")
    _require(math.isclose(distribution["late_probability"], late), "late weight")
    _require(math.isclose(distribution["resource_over_capacity_case_weight"], overload), "overload weight")


def benchmark(lines: int, repeats: int = 5, seed: int = 314159) -> dict:
    if not 1 <= repeats <= 30:
        raise ValueError("Use 1 to 30 repeats.")
    raw = fixture(lines, seed)
    shuffled = list(raw["activities"])
    Random(seed).shuffle(shuffled)
    t0 = time.perf_counter()
    request = NetworkRequest.model_validate({**raw, "activities": shuffled})
    validation_ms = round(1_000 * (time.perf_counter() - t0), 3)
    references = [_reference(raw, {}), _reference(raw, raw["plans"][0])]
    timings, digest, final_size = [], None, None
    for _ in range(repeats):
        t0 = time.perf_counter()
        result = assess_network(request)
        timings.append(round(1_000 * (time.perf_counter() - t0), 3))
        _check_scenario(result["baseline"], references[0], REQUIRED_FINISH)
        _require(len(result["plans"]) == 1, "alternative roster")
        _check_scenario(result["plans"][0], references[1], REQUIRED_FINISH)
        _require(result["plans"][0]["calendar_days_recovered"] == (references[0][3] - references[1][3]).days,
                 "alternative recovery")
        _check_risks(result, raw)
        body = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
        checksum = hashlib.sha256(body).hexdigest()
        _require(digest is None or checksum == digest, "repeat determinism")
        digest, final_size = checksum, len(body)
    return {
        "procurement_lines": lines, "seed": seed, "activities": len(request.activities),
        "dependencies": sum(len(row.predecessors) for row in request.activities),
        "resource_assignments": sum(len(row.resource_demand) for row in request.activities),
        "scenarios": 1 + len(request.plans) + len(request.risk_cases),
        "oracle": "validated all baseline and alternate dates, latest starts, critical paths and resource summaries; "
                  "joint-case finishes, critical weights and capacity",
        "validation_ms": validation_ms, "planner_ms_runs": timings, "planner_ms_median": statistics.median(timings),
        "planner_ms_max": max(timings), "response_bytes": final_size, "response_sha256": digest,
        "baseline": {"finish": result["baseline"]["finish_boundary"],
                     "overloaded_intervals": result["baseline"]["resource_capacity"]["overloaded_intervals"]},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lines", nargs="+", type=int, default=[500, 2_000, 4_000])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--seed", type=int, default=314159)
    args = parser.parse_args(argv)
    try:
        reports = [benchmark(size, args.repeats, args.seed) for size in args.lines]
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({"python": platform.python_version(), "platform": platform.platform(), "results": reports,
                      "scope": "single-process synthetic cold-first and repeated planner calls; "
                               "excludes input I/O, oracle, serialization and deployment load"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
