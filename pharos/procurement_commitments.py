"""Local append-only PO commitment revisions with atomic schedule reassessment."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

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
    status: Literal["committed", "conditional", "partial", "withdrawn"] | None = None

    @field_validator("observed_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


    @model_validator(mode="after")
    def check_readiness(self):
        if self.status == "committed" and (self.readiness.week is None or self.readiness.open_conditions):
            raise ValueError("A stated commitment needs a dated week and no unresolved conditions.")
        if self.status == "conditional" and (self.readiness.week is None or not self.readiness.open_conditions):
            raise ValueError("A conditional update needs a candidate week and sourced open conditions.")
        if self.status == "withdrawn" and self.readiness.week is not None:
            raise ValueError("A withdrawn commitment cannot contain a handoff week.")
        return self

    @property
    def status_label(self) -> str:
        if self.status is not None:
            return self.status
        if self.readiness.week is None:
            return "undated"
        return "conditional" if self.readiness.open_conditions else "stated_date"

    @property
    def whole_line_readiness(self) -> ReadyDate:
        # A date for part of the shipment cannot serve as the readiness date
        # for the whole line at a joint, all-items-required handoff.
        if self.status == "partial":
            return self.readiness.model_copy(update={"week": None})
        return self.readiness


class CommitmentBatch(BaseModel, extra="forbid"):
    case_id: NonBlank
    revisions: list[CommitmentRevision] = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def one_case(self):
        if any(revision.case_id != self.case_id for revision in self.revisions):
            raise ValueError("All batch revisions must belong to the same case.")
        return self


def _payload(value: BaseModel) -> str:
    # Preserve the exact encoding used by pre-status databases, including
    # other null values, so old event IDs still replay idempotently.
    exclude = {"status"} if isinstance(value, CommitmentRevision) and value.status is None else None
    return json.dumps(value.model_dump(mode="json", exclude=exclude), sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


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


def _assessment(connection: sqlite3.Connection, case: CommitmentCase, *, as_of: datetime | None = None) -> dict:
    stamp = as_of.isoformat(timespec="microseconds") if as_of is not None else None
    latest = [CommitmentRevision.model_validate_json(row[0]) for row in connection.execute("""
        SELECT u.payload FROM updates u JOIN (
            SELECT line_id, max(observed_at) AS recent FROM updates
            WHERE case_id=? AND observed_at<=? GROUP BY line_id
        ) s ON u.line_id=s.line_id AND u.observed_at=s.recent
        WHERE u.case_id=? ORDER BY u.line_id
    """, (case.case_id, stamp or "9999-12-31T23:59:59.999999+00:00", case.case_id))]
    by_line: dict[str, ReadyDate] = {}
    statuses: dict[str, str] = {}
    retained: dict[str, list[str]] = {}
    for update in latest:
        readiness = update.whole_line_readiness
        status = update.status_label
        if readiness.week is not None:
            # The newer observation time identifies the latest transcription, not
            # a new release of restrictions stated in the same originating record.
            prior_rows = connection.execute("""
                SELECT payload FROM updates
                WHERE case_id=? AND line_id=? AND observed_at<?
                ORDER BY observed_at DESC
            """, (case.case_id, update.line_id, update.observed_at.isoformat(timespec="microseconds")))
            conditions = {(item.description, item.source): item for item in readiness.open_conditions}
            partial = False
            for (payload,) in prior_rows:
                prior = CommitmentRevision.model_validate_json(payload)
                if prior.readiness.source != readiness.source:
                    continue
                if prior.status != "partial" and not prior.readiness.open_conditions:
                    continue
                retained.setdefault(update.line_id, []).append(prior.event_id)
                partial |= prior.status == "partial"
                for item in prior.readiness.open_conditions:
                    conditions.setdefault((item.description, item.source), item)
            if update.line_id in retained:
                readiness = readiness.model_copy(update={
                    "week": None if partial else readiness.week,
                    "open_conditions": list(conditions.values()),
                })
                status = "partial" if partial else "conditional"
        by_line[update.line_id] = readiness
        statuses[update.line_id] = status
    revised = [line.model_copy(update={"proposed": by_line[line.line_id]})
               if line.line_id in by_line else line for line in case.po_lines]
    score = assess_delivery_risk(revised, case.post_handoff_weeks, case.required_handoff_week,
                                 case.recovery_target_weeks)
    return {"case_id": case.case_id, "as_of": stamp,
            "active_revisions": [event.model_dump(mode="json", exclude={"status"} if event.status is None else None)
                                 for event in latest],
            "active_line_status": statuses,
            "retained_source_qualifications": retained,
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


def _record_one(connection: sqlite3.Connection, revision: CommitmentRevision, line_ids: set[str]) -> bool:
    body = _payload(revision)
    stamp = revision.observed_at.isoformat(timespec="microseconds")
    existing = connection.execute("SELECT payload FROM updates WHERE case_id=? AND id=?",
                                  (revision.case_id, revision.event_id)).fetchone()
    if existing:
        if existing[0] != body:
            raise ValueError("Event ID already recorded with different contents.")
        return False
    if revision.line_id not in line_ids:
        raise ValueError("An update cannot add an unregistered PO line.")
    try:
        connection.execute("INSERT INTO updates VALUES (?,?,?,?,?)", (
            revision.case_id, revision.event_id, revision.line_id, stamp, body,
        ))
    except sqlite3.IntegrityError as exc:
        raise ValueError("This PO line already has a different event at that instant.") from exc
    return True


def record_batch(path: Path, batch: CommitmentBatch) -> dict:
    """Apply one reviewed case batch and return one post-batch assessment or roll all writes back."""
    with closing(_connection(path)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        case = _case(connection, batch.case_id)
        line_ids = {line.line_id for line in case.po_lines}
        events = [{"event_id": event.event_id, "inserted": _record_one(connection, event, line_ids)}
                  for event in batch.revisions]
        return {**_assessment(connection, case), "event_results": events}


def record(path: Path, revision: CommitmentRevision) -> dict:
    result = record_batch(path, CommitmentBatch(case_id=revision.case_id, revisions=[revision]))
    result["event_inserted"] = result.pop("event_results")[0]["inserted"]
    return result


def read_status(path: Path, case_id: str, *, as_of: datetime | str | None = None) -> dict:
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff is not None:
        if cutoff.utcoffset() is None:
            raise ValueError("An as-of cutoff requires an explicit UTC offset.")
        cutoff = cutoff.astimezone(UTC)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as connection, connection:
        connection.execute("BEGIN")
        return _assessment(connection, _case(connection, case_id), as_of=cutoff)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "record", "record-batch", "status"))
    parser.add_argument("db", type=Path)
    parser.add_argument("input", help="JSON input filename, or a case ID for status.")
    parser.add_argument("--as-of", help="Inclusive observation cutoff with UTC offset (status only).")
    args = parser.parse_args(argv)
    if args.as_of is not None and args.action != "status":
        parser.error("--as-of is only valid for status.")
    try:
        if args.action == "register":
            result = register(args.db, CommitmentCase.model_validate_json(Path(args.input).read_bytes()))
        elif args.action == "record":
            result = record(args.db, CommitmentRevision.model_validate_json(Path(args.input).read_bytes()))
        elif args.action == "record-batch":
            result = record_batch(args.db, CommitmentBatch.model_validate_json(Path(args.input).read_bytes()))
        else:
            result = read_status(args.db, args.input, as_of=args.as_of)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
