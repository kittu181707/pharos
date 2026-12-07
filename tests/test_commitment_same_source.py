import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "qualification,conditions,expected_status,expected_week",
    [
        ("partial", [], "needs_dates", None),
        ("conditional", [{"source": "Mail-256 line 8", "description": "Pending factory release"}],
         "conditional_on_open_items", 8),
    ],
)
def test_reviewed_same_source_cannot_clear_an_explicit_qualification(
    tmp_path, qualification, conditions, expected_status, expected_week,
):
    db = tmp_path / "planning.db"
    root = Path(__file__).resolve().parents[1]
    input_file = tmp_path / "input.json"

    def run(action, data, *args):
        if isinstance(data, dict):
            input_file.write_text(json.dumps(data))
            data = str(input_file)
        return json.loads(subprocess.check_output(
            [sys.executable, "-m", "pharos.procurement_commitments", action, str(db), data, *args],
            cwd=root, text=True,
        ))

    run("register", {"case_id": "case", "po_lines": [
        {"line_id": "SW", "baseline": {"week": 15, "source": "PO baseline"}},
    ], "post_handoff_weeks": {"value": 2, "source": "Planning register"}})

    def event(event_id, day, status, source, week, open_conditions=()):
        return {"case_id": "case", "line_id": "SW", "event_id": event_id,
                "observed_at": f"2026-12-{day:02}T09:00:00Z", "status": status,
                "readiness": {"week": week, "source": source, "open_conditions": open_conditions}}

    # The qualified observation may arrive late. Its recorded observation time
    # still predates the buyer's unqualified transcription of the same record.
    run("record", event("summarized", 12, "committed", "Mail-256", 8))
    result = run("record", event("qualified", 11, qualification, "Mail-256", 8, conditions))
    assert result["active_revisions"][0]["event_id"] == "summarized"
    assert result["active_revisions"][0]["status"] == "committed"
    assert result["active_line_status"]["SW"] == qualification
    assert result["retained_source_qualifications"] == {"SW": ["qualified"]}
    assert result["assessment"]["proposed"]["status"] == expected_status
    assert result["assessment"]["proposed"]["handoff_week"] == expected_week
    assert result["assessment"]["proposed"]["lines_by_urgency"][0]["ready"]["open_conditions"] == conditions

    distinct = run("record", event("new-release", 13, "committed", "Mail-258", 9))
    assert distinct["active_line_status"]["SW"] == "committed"
    assert distinct["retained_source_qualifications"] == {}
    assert distinct["assessment"]["proposed"]["handoff_week"] == 9

    historical = run("status", "case", "--as-of", "2026-12-12T09:00:00Z")
    assert historical["assessment"]["proposed"]["status"] == expected_status
    assert historical["retained_source_qualifications"] == {"SW": ["qualified"]}
