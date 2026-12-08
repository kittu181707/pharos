"""Use the actual backup and diagnostics CLI on staged local SQLite fixtures."""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pharos import persistence
from pharos.store import SCHEMA, SCHEMA_VERSION, Store

CHECKED = datetime(2027, 1, 3, 10, tzinfo=UTC)
REPO = Path(persistence.__file__).resolve().parents[1]


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _set_modified(path, when):
    timespec = int(when.timestamp()) * 1_000_000_000
    os.utime(path, ns=(timespec, timespec))


def _cli(snapshot, digest=None, age="12", when=CHECKED.isoformat()):
    args = [sys.executable, "-m", "pharos.persistence", "diagnose", str(snapshot),
            "--max-age-hours", age, "--as-of", when]
    if digest is not None:
        args += ["--sha256", digest]
    return subprocess.run(args, capture_output=True, text=True, cwd=REPO, timeout=10, check=False)


@pytest.fixture
def offline_backup(tmp_path):
    source = tmp_path / "live.sqlite3"
    store = Store(str(source))
    store.ensure_case("test-case")
    snapshot = tmp_path / "one.snapshot.sqlite3"
    result = persistence.copy_snapshot(source, snapshot)
    _set_modified(snapshot, CHECKED - timedelta(hours=12))
    return snapshot, result["sha256"]


def test_actual_cli_checks_fresh_backup_without_changing_contents_or_modification_time(offline_backup):
    snapshot, digest = offline_backup
    before = snapshot.stat()
    directory = sorted(snapshot.parent.iterdir())
    process = _cli(snapshot, digest.upper())
    assert process.returncode == 0, process.stderr
    result = json.loads(process.stdout)
    assert result["status"] == "checks_passed"
    assert result["freshness"]["status"] == "within_limit" and result["freshness"]["age_seconds"] == 43_200
    assert result["checksum"]["status"] == "matched"
    assert result["integrity"] == {"status": "passed", "check": "sqlite_quick_check"}
    assert result["schema"]["status"] == "current" and result["schema"]["version"] == SCHEMA_VERSION
    after = snapshot.stat()
    assert after.st_mtime_ns == before.st_mtime_ns and after.st_ctime_ns == before.st_ctime_ns
    assert _digest(snapshot) == digest and sorted(snapshot.parent.iterdir()) == directory


@pytest.mark.parametrize("case, expected", [("stale", "stale"), ("future", "timestamp_in_future")])
def test_freshness_is_reported_independently_from_known_good_digest_and_structure(offline_backup, case, expected):
    snapshot, digest = offline_backup
    age = timedelta(hours=-1) if case == "future" else timedelta(hours=12, seconds=1)
    _set_modified(snapshot, CHECKED - age)
    process = _cli(snapshot, digest)
    result = json.loads(process.stdout)
    assert process.returncode == 1
    assert result["freshness"]["status"] == expected
    assert result["checksum"]["status"] == "matched" and result["integrity"]["status"] == "passed"


@pytest.mark.parametrize("use_wrong_digest", [False, True])
def test_missing_or_wrong_digest_does_not_impersonate_integrity_failure(offline_backup, use_wrong_digest):
    snapshot, _ = offline_backup
    process = _cli(snapshot, "0" * 64 if use_wrong_digest else None)
    result = json.loads(process.stdout)
    assert process.returncode == 1
    assert result["checksum"]["status"] == ("mismatch" if use_wrong_digest else "expected_digest_not_supplied")
    assert result["integrity"]["status"] == "passed"


@pytest.mark.parametrize("variant, label", [
    ("old", "migration_required"), ("future", "unsupported_version"), ("structure", "invalid_structure"),
])
def test_schema_diagnostics_distinguish_old_unsupported_and_invalid(tmp_path, variant, label):
    path = tmp_path / "other.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.execute("PRAGMA user_version=" + str(1 if variant == "old" else SCHEMA_VERSION + 1 if variant == "future"
                                                  else SCHEMA_VERSION))
    _set_modified(path, CHECKED)
    result = persistence.diagnose_snapshot(path, max_age_hours=1, expected=_digest(path), as_of=CHECKED)
    assert result["status"] == "review_required"
    assert result["integrity"]["status"] == "passed"
    assert result["schema"]["status"] == label


def test_corrupt_database_distinct_even_when_operator_digest_matches(tmp_path):
    path = tmp_path / "corrupt.sqlite3"
    path.write_bytes(b"not an SQLite file" * 100)
    _set_modified(path, CHECKED)
    process = _cli(path, _digest(path))
    result = json.loads(process.stdout)
    assert process.returncode == 1
    assert result["checksum"]["status"] == "matched"
    assert result["integrity"]["status"] == "failed" and result["schema"]["status"] == "not_checked"


def test_sidecars_and_absent_files_are_never_opened_for_diagnostic(offline_backup, tmp_path):
    snapshot, digest = offline_backup
    sidecar = snapshot.with_name(snapshot.name + "-wal")
    sidecar.write_bytes(b"operator must stop and create a standalone snapshot")
    before = sidecar.read_bytes()
    result = persistence.diagnose_snapshot(snapshot, max_age_hours=24, expected=digest, as_of=CHECKED)
    assert result["file"]["status"] == "sqlite_sidecars_present"
    assert result["integrity"]["status"] == result["checksum"]["status"] == "not_checked"
    assert sidecar.read_bytes() == before
    source = tmp_path / "absent.sqlite3"
    result = persistence.diagnose_snapshot(source, max_age_hours=24, as_of=CHECKED)
    assert result["file"]["status"] == "unavailable" and not source.exists()
    result = persistence.diagnose_snapshot(tmp_path, max_age_hours=24, as_of=CHECKED)
    assert result["file"]["status"] == "not_regular"


def test_race_preserves_review_required_when_snapshot_changes(tmp_path, offline_backup, monkeypatch):
    snapshot, digest = offline_backup
    incoming = tmp_path / "replacement.sqlite3"
    incoming.write_bytes(snapshot.read_bytes())
    original = persistence._inspect_diagnostic_sqlite

    def changed(path):
        incoming.replace(path)
        return original(path)

    monkeypatch.setattr(persistence, "_inspect_diagnostic_sqlite", changed)
    result = persistence.diagnose_snapshot(snapshot, max_age_hours=12, expected=digest, as_of=CHECKED)
    assert result["file"]["status"] == "changed_during_diagnostic"
    assert result["status"] == "review_required"
    assert all(result[key]["status"] == "inconclusive" for key in ("freshness", "checksum", "integrity", "schema"))


def test_invalid_cli_policy_is_usage_error(offline_backup):
    snapshot, _ = offline_backup
    assert _cli(snapshot, "bad-hash").returncode == 2
    assert _cli(snapshot, age="0").returncode == 2
    assert _cli(snapshot, when="2027-01-03T10:00").returncode == 2
