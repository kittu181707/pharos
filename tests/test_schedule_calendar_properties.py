"""Calendar and deadline contract checks for actual procurement network paths."""
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from random import Random

import pytest
from pydantic import ValidationError

from pharos import schedule_network
from pharos.schedule_network import NetworkRequest, assess_network

ROOT = Path(schedule_network.__file__).resolve().parents[1]


def test_actual_calendar_cli_exposes_exclusive_cutoff_and_does_not_snap_due_date(tmp_path):
    request = tmp_path / "handoff.json"
    request.write_text(json.dumps({
        "project_start": "2026-12-04",
        "calendar": {"shutdowns": ["2026-12-07"]},
        "activities": [
            {"id": "shop-day", "duration": 1, "source": "Synthetic production slot Friday"},
            {"id": "handoff-point", "duration": 0, "release": "2026-12-06", "predecessors": ["shop-day"],
             "source": "Synthetic receiving gate Sunday, adjusted to working dates"},
        ],
        "required_finish": "2026-12-07",
    }), encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "pharos.procurement_planning", "network", str(request)],
        cwd=ROOT, capture_output=True, text=True, check=False, timeout=12,
    )
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)["baseline"]
    assert result["finish_boundary"] == "2026-12-08"
    assert result["calendar_days_late"] == 1
    shop, marker = result["activities"]
    assert (shop["start"], shop["finish_boundary"]) == ("2026-12-04", "2026-12-08")
    assert (marker["start"], marker["finish_boundary"], marker["working_duration"]) == ("2026-12-08", "2026-12-08", 0)


def test_request_schema_states_deadline_release_and_zero_duration_boundary():
    schema = NetworkRequest.model_json_schema()
    due = schema["properties"]["required_finish"]["description"]
    assert "exclusive" in due and "not an inclusive" in due and "without snapping" in due and "calendar days" in due
    activity = schema["$defs"]["Activity"]["properties"]
    assert "next working day" in activity["release"]["description"]
    assert "zero is a milestone" in activity["duration"]["description"]


def _dates(start, weekdays, holidays):
    candidates = (start + timedelta(days=offset) for offset in range(200))
    return [day for day in candidates if day.weekday() in weekdays and day not in holidays]


def _earliest(activities, timeline, forced_id=None, forced_index=0):
    # Input rows here are known to be topological (unlike the planner input).
    results = {}
    for row in activities:
        release = row.get("release")
        earliest_release = 0 if release is None else next(i for i, day in enumerate(timeline) if day >= release)
        starts = [earliest_release, *(results[previous][1] for previous in row.get("predecessors", []))]
        if row["id"] == forced_id:
            starts.append(forced_index)
        actual_start = max(starts)
        results[row["id"]] = (actual_start, actual_start + row["duration"])
    return results


def _latest_by_exhaustive_postponement(activities, timeline, completion):
    # Independent forward counterfactual: postpone just one activity and
    # test if any downstream finish crosses the original completion.
    return {row["id"]: max(
        index for index in range(completion + 1)
        if max(value[1] for value in _earliest(activities, timeline, row["id"], index).values()) <= completion
    ) for row in activities}


def test_seeded_calendars_match_independent_forward_and_latest_start_oracle():
    rng = Random(7029)
    for index in range(32):
        origin = (date(2026, 12, 24), date(2028, 2, 26), date(2029, 1, 1), date(2030, 6, 1))[index % 4]
        start = origin + timedelta(days=rng.randrange(0, 7))
        weekdays = set(rng.sample(range(7), rng.randint(2, 7)))
        holidays = {start + timedelta(days=shift) for shift in rng.sample(range(0, 17), 5)}
        arrival = [start + timedelta(days=rng.randint(-5, 20)) for _ in range(8)]
        activities = []
        for j in range(8):
            activities.append({
                "id": f"po-{j}", "duration": rng.randint(0, 5),
                "release": arrival[j], "source": f"Synthetic planning line {j}",
                "predecessors": [f"po-{k}" for k in range(j) if rng.random() < 0.4],
            })
        working_days = _dates(start, weekdays, holidays)
        earliest = _earliest(activities, working_days)
        completion = max(pair[1] for pair in earliest.values())
        latest = _latest_by_exhaustive_postponement(activities, working_days, completion)
        deadline = working_days[completion] + timedelta(days=rng.randrange(-4, 5))
        moved_release = arrival[3] + timedelta(days=8)
        alternate = [{**row, "release": moved_release} if row["id"] == "po-3" else row for row in activities]
        alternate_expected = _earliest(alternate, working_days)
        alternate_completion = max(pair[1] for pair in alternate_expected.values())

        shuffled = activities[:]
        rng.shuffle(shuffled)
        request = NetworkRequest.model_validate({
            "project_start": start, "calendar": {"weekdays": weekdays, "shutdowns": holidays},
            "activities": shuffled, "required_finish": deadline,
            "plans": [{"id": "move-receiving", "changes": [
                {"activity": "po-3", "release": moved_release, "source": "Synthetic delayed receiving date"},
            ]}],
        })
        report = assess_network(request)
        baseline = report["baseline"]
        assert baseline["finish_boundary"] == working_days[completion].isoformat()
        assert baseline["calendar_days_late"] == max(0, (working_days[completion] - deadline).days)
        by_id = {row["id"]: row for row in baseline["activities"]}
        for key, (begins, ends) in earliest.items():
            observed = by_id[key]
            assert observed["start"] == working_days[begins].isoformat()
            assert observed["finish_boundary"] == working_days[ends].isoformat()
            assert observed["latest_start"] == working_days[latest[key]].isoformat()
            assert observed["critical"] == (begins == latest[key])
        plan = report["plans"][0]
        assert alternate_completion >= completion
        assert plan["finish_boundary"] == working_days[alternate_completion].isoformat()
        assert plan["calendar_days_recovered"] == (working_days[completion] - working_days[alternate_completion]).days
        assert plan["calendar_days_late"] >= baseline["calendar_days_late"]


def test_zero_duration_release_snaps_and_negative_inputs_are_never_clamped():
    data = {"project_start": "2028-02-27", "calendar": {"shutdowns": ["2028-02-28"]},
            "activities": [{"id": "review", "duration": 0, "source": "Synthetic release", "release": "2028-02-27"}],
            "required_finish": "2028-02-29"}
    result = assess_network(NetworkRequest.model_validate(data))["baseline"]
    row, = result["activities"]
    assert row["start"] == row["finish_boundary"] == row["latest_start"] == "2028-02-29"
    assert row["critical"] and result["calendar_days_late"] == 0
    data["activities"][0]["duration"] = -1
    with pytest.raises(ValidationError):
        NetworkRequest.model_validate(data)
