from datetime import date, timedelta

import pytest

from pharos import schedule_leveling as leveling


def task(key, duration, demand=None, predecessors=None, **kw):
    return dict(id=key, duration=duration, source=f"scope {key}", resource_demand=demand or {},
                predecessors=predecessors or [], **kw)


def request(tasks, **kw):
    return leveling.LevelingRequest(project_start="2026-12-04", activities=tasks,
                                    resources=[dict(id="crew", units=2, source="crew roster")], **kw)


def test_capacity_precedence_calendar_and_input_order_invariance():
    tasks = [task("A", 3, {"crew": 2}), task("B", 2, {"crew": 1}), task("C", 2, {"crew": 1}, ["A"]),
             task("D", 0, {"crew": 9}, ["B", "C"]), task("E", 1, {"crew": 2}, release="2026-12-12")]
    calendar = {"shutdowns": ["2026-12-07"]}
    result = leveling.level_resources(request(tasks, calendar=calendar))
    assert result == leveling.level_resources(request(list(reversed(tasks)), calendar=calendar))
    assert result["status"] == "scheduled"
    by_id = {row["id"]: row for row in result["activities"]}
    assert by_id["A"]["finish_boundary"] == "2026-12-10"
    assert by_id["B"]["start"] == by_id["C"]["start"] == "2026-12-10"
    assert by_id["D"]["start"] >= max(by_id["B"]["finish_boundary"], by_id["C"]["finish_boundary"])
    assert by_id["E"]["start"] == "2026-12-14"
    load = {}
    for spec in tasks:
        row = by_id[spec["id"]]
        d = date.fromisoformat(row["start"])
        count = 0
        while d < date.fromisoformat(row["finish_boundary"]):
            if d.weekday() < 5 and d.isoformat() not in calendar["shutdowns"]:
                load[d] = load.get(d, 0) + spec["resource_demand"]["crew"]
                count += 1
            d += timedelta(days=1)
        assert count == spec["duration"]
    assert max(load.values()) == 2


def test_lower_bound_exposes_nonoptimal_priority():
    result = leveling.level_resources(request([
        task("A", 2, {"crew": 2}), task("B", 2, {"crew": 2}), task("C", 5, predecessors=["B"]),
    ]))
    assert result["heuristic_gap_workdays"] == 2
    assert result["cpm_lower_bound_workdays"] == result["lower_bound_workdays"] == 7


def test_impossible_and_budget_abstention_do_not_return_partial_dates(monkeypatch):
    impossible = leveling.level_resources(request([task("A", 1, {"crew": 3})]))
    assert impossible["status"] == "impossible_declared_demand"
    assert "activities" not in impossible
    monkeypatch.setattr(leveling, "MAX_CELL_CHECKS", 1)
    bounded = leveling.level_resources(request([task("A", 2, {"crew": 2})]))
    assert bounded["status"] == "not_scheduled"
    assert bounded["reason"] == "capacity_checks"
    assert "activities" not in bounded


def test_rejects_unknown_resource_cycles_and_unsupported_scenarios():
    with pytest.raises(ValueError, match="no capacity"):
        leveling.level_resources(request([task("A", 1, {"unknown": 1})]))
    with pytest.raises(ValueError, match="cycle"):
        leveling.level_resources(request([task("A", 1, predecessors=["A"])]))
    with pytest.raises(ValueError, match="plans"):
        request([task("A", 1)], plans=[])
    with pytest.raises(ValueError, match="lag"):
        request([task("A", 1, lag=2)])


def test_date_range_and_release_horizon_abstain():
    req = request([task("A", 1)])
    req.project_start = date.max
    assert leveling.level_resources(req)["reason"] == "date_range"
    result = leveling.level_resources(request([task("A", 1, release="9999-12-31")]))
    assert result["status"] == "not_scheduled"
    assert result["reason"] == "calendar_span"


def test_load_bound_dominates_cpm_and_disjoint_resources_can_overlap():
    req = request([task("A", 2, {"crew": 2}), task("B", 2, {"crew": 2}),
                   task("C", 2, {"lift": 1}), task("D", 1, {"lift": 1, "crew": 1}, ["C"])])
    req.resources.append(leveling.ResourceCapacity(id="lift", units=1, source="equipment roster"))
    result = leveling.level_resources(req)
    rows = {row["id"]: row for row in result["activities"]}
    assert rows["C"]["start"] == rows["A"]["start"]
    assert rows["D"]["start"] == rows["B"]["finish_boundary"]
    assert result["cpm_lower_bound_workdays"] == 3
    assert result["lower_bound_workdays"] == 5
    assert result["heuristic_gap_workdays"] == 0
