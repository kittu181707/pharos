"""Operator-only SQLite snapshot verification, backup and non-overwriting restore."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from contextlib import closing
from pathlib import Path
import sqlite3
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
        with stage.open("rb") as file:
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
    args = parser.parse_args(argv)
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
