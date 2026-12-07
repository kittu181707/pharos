"""Operator-only SQLite snapshot verification, backup and non-overwriting restore."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sqlite3
from stat import S_ISREG
from tempfile import mkstemp

from .store import SCHEMA_COLUMNS, SCHEMA_VERSION, verify_structure


def _details(conn: sqlite3.Connection) -> dict:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema version {version}.")
    if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check did not pass.")
    verify_structure(conn, version)
    counts = {table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in SCHEMA_COLUMNS}
    result = {"schema_version": version, "row_counts": counts}
    if version >= 2:
        result["job_row_count"] = conn.execute("SELECT count(*) FROM jobs").fetchone()[0]
    return result


def _open_existing(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=5)


def verify_checksum(path: Path, expected: str) -> str:
    """Verify the recorded hash of an offline snapshot (not a live database)."""
    if not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("Expected SHA-256 must contain exactly 64 hex digits.")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected.lower():
        raise ValueError("Snapshot SHA-256 does not match the recorded digest.")
    return actual


def inspect_snapshot(path: Path) -> dict:
    """Verify an existing structure without creating, migrating or rewriting it."""
    with closing(_open_existing(path)) as conn, conn:
        conn.execute("BEGIN")
        return _details(conn)


def copy_snapshot(source: Path, destination: Path) -> dict:
    """Create a consistent SQLite copy without replacing an existing destination.

    Also used to restore a snapshot to a new path for a subsequent service restart.
    """
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("Destination already exists; choose a new path.")
    if source.resolve(strict=True) == destination.resolve():
        raise ValueError("Source and destination must differ.")
    fd, stage_name = mkstemp(prefix=".pharos-snapshot-", dir=destination.parent)
    os.close(fd)
    stage = Path(stage_name)
    try:
        with closing(_open_existing(source)) as src, closing(sqlite3.connect(stage)) as out:
            src.execute("BEGIN")
            _details(src)
            src.backup(out)
            out.commit()
            result = _details(out)
        with stage.open("r+b") as file:
            result["sha256"] = hashlib.file_digest(file, "sha256").hexdigest()
            os.fsync(file.fileno())
        # Publishing by linking prevents a concurrent creator from being overwritten.
        os.link(stage, destination)
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        return result
    finally:
        stage.unlink(missing_ok=True)


def _stat_identity(stat):
    # On Windows st_ctime is the creation time and stat() and fstat() report it with
    # different precision, so it cannot identify a change there.
    ctime = 0 if sys.platform == "win32" else stat.st_ctime_ns
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, ctime


def _has_sqlite_sidecars(path: Path) -> bool:
    return any(os.path.lexists(path.with_name(path.name + suffix)) for suffix in ("-wal", "-shm", "-journal"))


def _inspect_diagnostic_sqlite(path: Path) -> tuple[dict, dict]:
    """Inspect an offline snapshot without opening or writing SQLite sidecars."""
    integrity, schema = {"status": "not_checked"}, {"status": "not_checked"}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=5)) as conn:
            conn.execute("PRAGMA trusted_schema=OFF")
            if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                return {"status": "failed"}, schema
            integrity = {"status": "passed", "check": "sqlite_quick_check"}
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            schema = {"version": version, "current_version": SCHEMA_VERSION}
            if not 0 <= version <= SCHEMA_VERSION:
                schema["status"] = "unsupported_version"
            else:
                try:
                    verify_structure(conn, version)
                except ValueError:
                    schema["status"] = "invalid_structure"
                else:
                    schema["status"] = "current" if version == SCHEMA_VERSION else "migration_required"
    except sqlite3.Error as exc:
        code = getattr(exc, "sqlite_errorcode", 0) & 0xFF
        status = "failed" if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB) else "read_error"
        if integrity["status"] == "passed":
            schema["status"] = status
        else:
            integrity["status"] = status
    return integrity, schema


def diagnose_snapshot(source: Path, *, max_age_hours: int, expected: str | None = None,
                      as_of: datetime | None = None) -> dict:
    """Report local readiness checks with no migration, copy, restore or writes.

    Freshness is a filesystem signal only. This command is for an immutable,
    operator-staged snapshot, never an active database or directory scan.
    """
    if not 1 <= max_age_hours <= 87_600:
        raise ValueError("Use a maximum age of 1 to 87600 hours.")
    if expected is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected):
        raise ValueError("Expected SHA-256 must contain exactly 64 hex digits.")
    checked = as_of if as_of is not None else datetime.now(UTC)
    if checked.utcoffset() is None:
        raise ValueError("as_of must include a UTC offset.")
    try:
        checked = checked.astimezone(UTC)
    except (OverflowError, ValueError) as exc:
        raise ValueError("as_of is outside the supported UTC range.") from exc
    result = {"status": "review_required", "file": {"status": "unavailable"},
              "freshness": {"status": "not_checked", "basis": "filesystem_mtime",
                            "max_age_hours": max_age_hours, "as_of": checked.isoformat()},
              "checksum": {"status": "not_checked"}, "integrity": {"status": "not_checked"},
              "schema": {"status": "not_checked"}}

    def changed():
        result["file"]["status"] = "changed_during_diagnostic"
        result["freshness"]["status"] = "inconclusive"
        for check in ("checksum", "integrity", "schema"):
            result[check] = {"status": "inconclusive"}
        return result

    try:
        path = source.resolve(strict=True)
        before = path.stat()
        if not S_ISREG(before.st_mode):
            result["file"]["status"] = "not_regular"
            return result
        if _has_sqlite_sidecars(path):
            result["file"]["status"] = "sqlite_sidecars_present"
            return result
        result["file"] = {"status": "offline_snapshot", "bytes": before.st_size}
        modified = datetime.fromtimestamp(before.st_mtime, UTC)
        elapsed = checked - modified
        freshness = ("timestamp_in_future" if elapsed < timedelta(0) else
                     "stale" if elapsed > timedelta(hours=max_age_hours) else "within_limit")
        result["freshness"].update(status=freshness, modified_at=modified.isoformat(),
                                   age_seconds=elapsed.total_seconds())
        if expected is None:
            result["checksum"]["status"] = "expected_digest_not_supplied"
        else:
            flags = (os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0))
            with os.fdopen(os.open(path, flags), "rb") as stream:
                stat = os.fstat(stream.fileno())
                if not S_ISREG(stat.st_mode) or _stat_identity(stat) != _stat_identity(before):
                    return changed()
                actual = hashlib.file_digest(stream, "sha256").hexdigest()
            result["checksum"]["status"] = "matched" if actual == expected.lower() else "mismatch"
        if _has_sqlite_sidecars(path):
            return changed()
        result["integrity"], result["schema"] = _inspect_diagnostic_sqlite(path)
        if _stat_identity(path.stat()) != _stat_identity(before) or _has_sqlite_sidecars(path):
            return changed()
    except (OSError, RuntimeError, OverflowError):
        result["file"]["status"] = "unavailable"
        return result
    if (result["freshness"]["status"], result["checksum"]["status"],
            result["integrity"]["status"], result["schema"]["status"]) == (
        "within_limit", "matched", "passed", "current"
    ):
        result["status"] = "checks_passed"
    return result


def _diagnostic_time(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Use an ISO 8601 date-time with a UTC offset.") from None
    if result.utcoffset() is None:
        raise argparse.ArgumentTypeError("Use an ISO 8601 date-time with a UTC offset.")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("backup", "restore", "verify"):
        command = commands.add_parser(operation)
        command.add_argument("source", type=Path)
        if operation != "verify":
            command.add_argument("destination", type=Path, help="A new path, never an existing database.")
        if operation != "backup":
            command.add_argument("--sha256", help="Expected hash of the offline source snapshot.")
    diagnostic = commands.add_parser("diagnose", help="Read-only readiness checks for one offline snapshot.")
    diagnostic.add_argument("source", type=Path)
    diagnostic.add_argument("--sha256", help="Expected hash recorded separately from the offline snapshot.")
    diagnostic.add_argument("--max-age-hours", type=int, required=True, help="Operator-defined age threshold.")
    diagnostic.add_argument("--as-of", type=_diagnostic_time, help="Optional ISO 8601 date-time; default is now UTC.")
    args = parser.parse_args(argv)
    if args.operation == "diagnose":
        try:
            result = diagnose_snapshot(args.source, max_age_hours=args.max_age_hours,
                                       expected=args.sha256, as_of=args.as_of)
        except ValueError as exc:
            diagnostic.error(str(exc))
        print(json.dumps(result, sort_keys=True))
        return 0 if result["status"] == "checks_passed" else 1
    try:
        expected = getattr(args, "sha256", None)
        verified = verify_checksum(args.source, expected) if expected else None
        result = (inspect_snapshot(args.source) if args.operation == "verify"
                  else copy_snapshot(args.source, args.destination))
        if verified:
            result["verified_source_sha256"] = verified
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Snapshot {args.operation} failed: {exc}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
