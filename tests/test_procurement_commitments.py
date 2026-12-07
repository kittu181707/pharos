from datetime import datetime

import pytest

from pharos.procurement_commitments import CommitmentCase, CommitmentRevision, read_status, record, register


def baseline():
    return CommitmentCase(case_id="case", po_lines=[
        {"line_id": "A", "baseline": {"week": 10, "source": "PO A"}},
        {"line_id": "B", "baseline": {"week": 9, "source": "PO B"}},
    ], post_handoff_weeks={"value": 2, "source": "Planner"})


def event(event_id, stamp, week, line="A"):
    return CommitmentRevision(case_id="case", event_id=event_id, observed_at=datetime.fromisoformat(stamp),
                              line_id=line, readiness={"week": week, "source": f"Supplier update {event_id}"})


def test_updates_persist_and_older_event_does_not_replace_withdrawal(tmp_path):
    db = tmp_path / "po.db"
    register(db, baseline())
    withdrawal = event("new", "2026-12-14T09:00:00+02:00", None)
    assert record(db, withdrawal)["event_inserted"]
    assert record(db, event("old", "2026-12-12T07:00:00+00:00", 7))["event_inserted"]
    result = read_status(db, "case")
    assert result["active_revisions"][0]["event_id"] == "new"
    assert result["assessment"]["baseline"]["milestone_week"] == 12
    assert result["assessment"]["proposed"]["status"] == "needs_dates"
    replay = event("new", "2026-12-14T07:00:00+00:00", None)
    assert not record(db, replay)["event_inserted"]


def test_conflicting_replays_and_unknown_lines_do_not_alter_state(tmp_path):
    db = tmp_path / "po.db"
    register(db, baseline())
    record(db, event("1", "2026-12-14T09:00:00+02:00", 7))
    with pytest.raises(ValueError, match="different contents"):
        record(db, event("1", "2026-12-14T09:00:00+02:00", 8))
    with pytest.raises(ValueError, match="at that instant"):
        record(db, event("2", "2026-12-14T07:00:00+00:00", 8))
    with pytest.raises(ValueError, match="unregistered"):
        record(db, event("3", "2026-12-14T07:00:00+00:00", 8, line="C"))
    assert read_status(db, "case")["assessment"]["proposed"]["milestone_week"] == 11
