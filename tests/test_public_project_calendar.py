"""Calendar cases at the public inputs, distinct from a working-day helper test."""
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pharos import schedule_network
from pharos.api import app

ROOT = Path(schedule_network.__file__).resolve().parents[1]


def request():
    return {
        "project_start": "2026-12-03",
        "required_finish": "2026-12-07",
        # Monday through Thursday and Saturday. Friday is not worked.
        "calendar": {"weekdays": [0, 1, 2, 3, 5], "shutdowns": [
            "2026-12-07", "2026-12-05", "2026-12-06",
        ]},
        "activities": [
            {"id": "inspect", "duration": 1, "release": "2026-12-11",
             "predecessors": ["handoff"], "source": "Synthetic inspector release"},
            {"id": "handoff", "duration": 0, "release": "2026-12-07",
             "predecessors": ["stage"], "source": "Synthetic receiving release at blackout endpoint"},
            {"id": "stage", "duration": 2, "source": "Synthetic staging shift plan"},
        ],
    }


def boundaries(result):
    baseline = result["baseline"]
    return {row["id"]: (row["start"], row["finish_boundary"]) for row in baseline["activities"]}


def test_actual_http_and_cli_agree_on_custom_week_and_inclusive_blackout(tmp_path):
    data = request()
    client = TestClient(app)
    result = client.post("/api/planning/network", json=data)
    assert result.status_code == 200
    baseline = result.json()
    expected = {
        "stage": ("2026-12-03", "2026-12-09"),  # Thu + Tue; Sat and Mon are shut.
        "handoff": ("2026-12-09", "2026-12-09"),  # Blackout release cannot bypass staging.
        "inspect": ("2026-12-12", "2026-12-14"),  # The next Saturday really is working.
    }
    assert boundaries(baseline) == expected
    assert baseline["baseline"]["finish_boundary"] == "2026-12-14"
    assert baseline["baseline"]["calendar_days_late"] == 7

    data["calendar"]["shutdowns"].sort()
    data["activities"].reverse()
    path = tmp_path / "network.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "pharos.procurement_planning", "network", str(path)],
                         cwd=ROOT, capture_output=True, text=True, check=True, timeout=12)
    assert boundaries(json.loads(run.stdout)) == expected

    # Remove exactly the first or last date. Both closed endpoints affect
    # staging; list order does not imply an inclusive range.
    for opened in ("2026-12-05", "2026-12-07"):
        changed = request()
        changed["calendar"]["shutdowns"].remove(opened)
        result = client.post("/api/planning/network", json=changed)
        assert result.status_code == 200
        assert boundaries(result.json())["stage"] == ("2026-12-03", "2026-12-08")


@pytest.mark.parametrize("unsupported", [
    {"working_dates": ["2026-12-07"]},
    {"shutdowns": [{"start": "2026-12-05", "end": "2026-12-07"}]},
], ids=["one-off-reopening", "date-range-object"])
def test_unsupported_calendar_formats_fail_closed(unsupported):
    data = request()
    data["calendar"].update(unsupported)
    response = TestClient(app).post("/api/planning/network", json=data)
    assert response.status_code == 422
    assert response.json()["detail"]
