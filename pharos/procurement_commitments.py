"""Local append-only PO commitment revisions with atomic schedule reassessment."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from .checks import WeekFact
from .schedule import NonBlank, PurchaseOrderLine, ReadyDate, assess_delivery_risk

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS updates(
    case_id TEXT NOT NULL REFERENCES cases(id), id TEXT NOT NULL, line_id TEXT NOT NULL,
    observed_at TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (case_id, id),
    UNIQUE (case_id, line_id, observed_at)
);
CREATE INDEX IF NOT EXISTS po_latest ON updates(case_id, line_id, observed_at DESC);
"""


class CommitmentCase(BaseModel, extra="forbid"):
    case_id: NonBlank
    po_lines: list[PurchaseOrderLine] = Field(min_length=1, max_length=20_000)
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact | None = None
    recovery_target_weeks: WeekFact | None = None


class CommitmentRevision(BaseModel, extra="forbid"):
    case_id: NonBlank
    event_id: NonBlank
    line_id: NonBlank
    observed_at: AwareDatetime
    readiness: ReadyDate

    @field_validator("observed_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


def _payload(value: BaseModel) -> str:
    return json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=10)
    connection.execute("PRAGMA foreign_keys=ON")
    try:
        connection.executescript(_SCHEMA)
    except BaseException:
        connection.close()
        raise
    return connection


def _case(connection: sqlite3.Connection, case_id: str) -> CommitmentCase:
    row = connection.execute("SELECT payload FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        raise ValueError("Unknown commitment case.")
    return CommitmentCase.model_validate_json(row[0])


def _assessment(connection: sqlite3.Connection, case: CommitmentCase) -> dict:
    latest = [CommitmentRevision.model_validate_json(row[0]) for row in connection.execute("""
        SELECT u.payload FROM updates u JOIN (
            SELECT line_id, max(observed_at) AS recent FROM updates WHERE case_id=? GROUP BY line_id
        ) s ON u.line_id=s.line_id AND u.observed_at=s.recent
        WHERE u.case_id=? ORDER BY u.line_id
    """, (case.case_id, case.case_id))]
    by_line = {update.line_id: update for update in latest}
    revised = [line.model_copy(update={"proposed": by_line[line.line_id].readiness})
               if line.line_id in by_line else line for line in case.po_lines]
    score = assess_delivery_risk(revised, case.post_handoff_weeks, case.required_handoff_week,
                                 case.recovery_target_weeks)
    return {"case_id": case.case_id, "active_revisions": [event.model_dump(mode="json") for event in latest],
            "assessment": score.model_dump(mode="json")}


def register(path: Path, case: CommitmentCase) -> dict:
    if len({line.line_id for line in case.po_lines}) != len(case.po_lines):
        raise ValueError("Original PO line IDs must be unique.")
    if any(line.proposed is not None for line in case.po_lines):
        raise ValueError("Register a baseline with no proposed PO rows; revisions are separate events.")
    body = _payload(case)
    with closing(_connection(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT OR IGNORE INTO cases VALUES (?,?)", (case.case_id, body))
        row = connection.execute("SELECT payload FROM cases WHERE id=?", (case.case_id,)).fetchone()
        if row[0] != body:
            raise ValueError("The registered baseline is immutable; use a distinct case for a changed baseline.")
        return _assessment(connection, case)


def record(path: Path, revision: CommitmentRevision) -> dict:
    body = _payload(revision)
    stamp = revision.observed_at.isoformat(timespec="microseconds")
    with closing(_connection(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        case = _case(connection, revision.case_id)
        existing = connection.execute("SELECT payload FROM updates WHERE case_id=? AND id=?",
                                      (revision.case_id, revision.event_id)).fetchone()
        if existing:
            if existing[0] != body:
                raise ValueError("Event ID already recorded with different contents.")
            updated = False
        else:
            if revision.line_id not in {line.line_id for line in case.po_lines}:
                raise ValueError("An update cannot add an unregistered PO line.")
            try:
                connection.execute("INSERT INTO updates VALUES (?,?,?,?,?)", (
                    revision.case_id, revision.event_id, revision.line_id, stamp, body,
                ))
            except sqlite3.IntegrityError as exc:
                raise ValueError("This PO line already has a different event at that instant.") from exc
            updated = True
        return {**_assessment(connection, case), "event_inserted": updated}


def read_status(path: Path, case_id: str) -> dict:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as connection, connection:
        connection.execute("BEGIN")
        return _assessment(connection, _case(connection, case_id))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "record", "status"))
    parser.add_argument("db", type=Path)
    parser.add_argument("input", help="JSON input filename, or a case ID for status.")
    args = parser.parse_args(argv)
    try:
        if args.action == "register":
            result = register(args.db, CommitmentCase.model_validate_json(Path(args.input).read_bytes()))
        elif args.action == "record":
            result = record(args.db, CommitmentRevision.model_validate_json(Path(args.input).read_bytes()))
        else:
            result = read_status(args.db, args.input)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
