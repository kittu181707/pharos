import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from pharos.procurement_commitments import (
    CommitmentBatch,
    CommitmentCase,
    CommitmentRevision,
    read_status,
    record,
    record_batch,
    register,
)


def _baseline(case="A"):
    return CommitmentCase(case_id=case, po_lines=[
        {"line_id": "switchgear", "baseline": {"week": 12, "source": "PO 1"}},
        {"line_id": "cables", "baseline": {"week": 8, "source": "PO 2"}},
    ], post_handoff_weeks={"value": 2, "source": "Planning register"})


def _event(name, day, week, *, status=None, line="switchgear", case="A", conditions=()):
    return CommitmentRevision.model_validate({
        "case_id": case, "line_id": line, "event_id": name, "status": status,
        "observed_at": f"2026-12-{day:02}T09:00:00+02:00",
        "readiness": {"week": week, "source": f"Buyer-reviewed message {name}",
                      "open_conditions": list(conditions)},
    })


def _batch(*revisions):
    return CommitmentBatch(case_id="A", revisions=list(revisions))


def test_as_of_uses_inclusive_utc_cutoff_and_never_backfills_a_withdrawn_date(tmp_path):
    db = tmp_path / "planning.sqlite3"
    register(db, _baseline())
    events = [
        _event("removed", 12, None, status="withdrawn"),
        _event("initial", 10, 7, status="committed"),
        _event("cables", 11, 6, status="committed", line="cables"),
    ]
    result = record_batch(db, _batch(*events))
    assert all(row["inserted"] for row in result["event_results"])
    assert result["active_line_status"]["switchgear"] == "withdrawn"
    assert result["assessment"]["proposed"]["handoff_week"] is None
    earlier = read_status(db, "A", as_of="2026-12-10T07:00:00Z")
    assert earlier["active_line_status"] == {"switchgear": "committed"}
    assert earlier["assessment"]["proposed"]["handoff_week"] == 8
    assert read_status(db, "A", as_of="2026-12-10T06:59:59.999999Z")["active_revisions"] == []
    assert read_status(db, "A", as_of="2026-12-12T12:30:00+05:30")["active_line_status"]["switchgear"] == "withdrawn"
    assert [r["inserted"] for r in record_batch(db, _batch(*events))["event_results"]] == [False, False, False]


def test_conditional_shows_what_if_but_partial_cannot_be_used_as_joint_readiness(tmp_path):
    db = tmp_path / "planning.sqlite3"
    register(db, _baseline())
    candidate = _event("condition", 10, 7, status="conditional", conditions=[
        {"source": "Supplier revision label C", "description": "Pending factory acceptance"},
    ])
    conditional = record(db, candidate)
    assert conditional["active_line_status"]["switchgear"] == "conditional"
    assert conditional["assessment"]["proposed"]["status"] == "conditional_on_open_items"
    partial = record(db, _event("first shipment", 11, 2, status="partial"))
    assert partial["active_revisions"][0]["readiness"]["week"] == 2  # Source fact retained.
    assert partial["active_line_status"]["switchgear"] == "partial"
    assert partial["assessment"]["proposed"]["handoff_week"] is None
    assert partial["assessment"]["proposed"]["status"] == "needs_dates"
    assert partial["assessment"]["potential_recovery_weeks"] is None


def test_batch_rolls_back_already_processed_revisions_on_late_conflict(tmp_path):
    db = tmp_path / "planning.sqlite3"
    register(db, _baseline())
    first = _event("initial", 10, 7)
    record(db, first)
    would_insert = _event("first-in-batch", 11, 6, line="cables")
    changes_existing_event = _event("initial", 10, 6)
    with pytest.raises(ValueError, match="different contents"):
        record_batch(db, _batch(would_insert, changes_existing_event))
    assert [r["event_id"] for r in read_status(db, "A")["active_revisions"]] == ["initial"]
    assert record(db, would_insert)["event_inserted"]
    with pytest.raises(ValueError, match="same case"):
        _batch(_event("case-b", 15, 5, case="B"))


def test_legacy_serialization_and_naive_snapshot_rejection(tmp_path):
    db = tmp_path / "planning.sqlite3"
    register(db, _baseline())
    legacy = _event("initial", 10, 7)
    payload = json.dumps(legacy.model_dump(mode="json", exclude={"status"}), sort_keys=True, separators=(",", ":"))
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO updates VALUES (?,?,?,?,?)", ("A", "initial", "switchgear",
                                                               "2026-12-10T07:00:00.000000+00:00", payload))
    replay = record(db, legacy)
    assert not replay["event_inserted"]
    assert replay["active_line_status"]["switchgear"] == "stated_date"
    with pytest.raises(ValueError, match="explicit UTC offset"):
        read_status(db, "A", as_of=datetime(2026, 12, 11))
    with pytest.raises(ValueError, match="withdrawn commitment"):
        _event("invalid", 11, 8, status="withdrawn")


def test_real_cli_register_record_batch_and_snapshot(tmp_path):
    db = tmp_path / "planning.sqlite3"
    package_root = Path(__file__).resolve().parents[1]
    baseline_file = tmp_path / "baseline.json"
    batch_file = tmp_path / "batch.json"
    baseline_file.write_text(_baseline().model_dump_json())
    batch_file.write_text(_batch(_event("initial", 10, 7, status="committed"),
                                 _event("removed", 11, None, status="withdrawn")).model_dump_json())

    def run(action, target, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, "-m", "pharos.procurement_commitments", action, str(db), str(target), *args],
            cwd=package_root, text=True,
        ))

    assert run("register", baseline_file)["assessment"]["baseline"]["milestone_week"] == 14
    assert run("record-batch", batch_file)["active_line_status"]["switchgear"] == "withdrawn"
    assert run("status", "A", "--as-of", "2026-12-10T07:00:00Z")["assessment"]["proposed"]["milestone_week"] == 10
