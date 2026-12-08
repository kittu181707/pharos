import hashlib
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from pharos.ingest import parse_bytes
from pharos.persistence import copy_snapshot, inspect_snapshot
from pharos.store import SCHEMA, SCHEMA_VERSION, Store


def test_unversioned_database_migrates_without_discarding_existing_rows(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as c:
        c.executescript(SCHEMA)
        c.execute("INSERT INTO cases(id,created,title) VALUES('existing','2026-01-01','Preserved')")
        assert c.execute("PRAGMA user_version").fetchone() == (0,)

    store = Store(str(path))
    assert store.list_cases()[0]["title"] == "Preserved"
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone() == (SCHEMA_VERSION,)
        c.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    with pytest.raises(ValueError, match="newer"):
        Store(str(path))


def test_backup_and_restore_preserve_real_revisions_and_decisions(tmp_path):
    live, archive, restored = [tmp_path / filename for filename in ("live.db", "archive.db", "restored.db")]
    store = Store(str(live))
    with sqlite3.connect(live) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    store.ensure_case("site")
    store.set_case_inputs("site", {"area": "plant"}, 3)
    first = parse_bytes("offer.txt", b"Technical submittal\n\nRated power: 75 kVA. Product number XM75P.", "alternate", "A")
    second = parse_bytes("offer.txt", b"Technical submittal\n\nRated power: 90 kVA. Product number XM90P.", "alternate", "B")
    for document in (first, second):
        assert store.add_document("site", document)
    store.save_decision("site", 1, "test-hash", "no", 1.0, {"version": 1, "answer": "no"})
    question = store.set_clarification("site", "Can you confirm the lead time?", "vendor", True)

    snapshot = copy_snapshot(live, archive)
    assert snapshot["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert snapshot["row_counts"] == {"cases": 1, "documents": 2, "decisions": 1, "clarifications": 1}
    store.ensure_case("not-in-snapshot")
    assert inspect_snapshot(archive)["row_counts"]["cases"] == 1
    copy_snapshot(archive, restored)
    if os.name == "posix":
        assert restored.stat().st_mode & 0o077 == 0
    reopened = Store(str(restored))
    assert reopened.case_inputs("site") == ({"area": "plant"}, 3)
    assert [doc["revision"] for doc in reopened.document_revisions("site")] == ["A", "B"]
    assert reopened.get_page("site", first.sha256, 1)["text"].endswith("Product number XM75P.")
    assert reopened.latest_decision("site") == {"version": 1, "answer": "no"}
    assert reopened.clarification_state("site") == {question["qkey"]: True}
    assert not reopened.case_exists("not-in-snapshot")


def test_snapshot_does_not_overwrite_or_create_missing_source(tmp_path):
    path = tmp_path / "live.db"
    Store(str(path))
    dest = tmp_path / "occupied.db"
    dest.write_bytes(b"don't touch")
    with pytest.raises(FileExistsError):
        copy_snapshot(path, dest)
    assert dest.read_bytes() == b"don't touch"
    missing = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        inspect_snapshot(missing)
    assert not missing.exists()
    with pytest.raises(sqlite3.DatabaseError):
        copy_snapshot(dest, missing)
    assert not missing.exists()
    assert not list(tmp_path.glob(".pharos-snapshot-*"))


def test_concurrent_create_update_and_revision_dedup_across_instances(tmp_path):
    database = str(tmp_path / "concurrent.db")
    document = parse_bytes("offer.txt", b"Technical submittal. Rated power: 75 kVA. Product model PP75P.", "alternate", "A")

    def worker(n):
        store = Store(database)
        store.ensure_case("site")
        store.set_case_inputs("site", {f"field-{n}": n}, None)
        return store.add_document("site", document)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(worker, range(20))) == 1
    store = Store(database)
    assert store.case_inputs("site")[0] == {f"field-{n}": n for n in range(20)}
    assert len(store.document_revisions("site")) == 1


def test_failed_case_transaction_does_not_publish_partial_revision(tmp_path):
    store = Store(str(tmp_path / "case.db"))
    document = parse_bytes("offer.txt", b"Technical submittal. Rated power: 75 kVA. Product model PP75P.", "alternate", "A")
    with pytest.raises(RuntimeError):
        with store.transaction():
            store.ensure_case("site")
            store.add_document("site", document)
            raise RuntimeError("worker failed before commit")
    assert not store.case_exists("site")
    assert store.document_revisions("site") == []


def test_snapshot_does_not_include_uncommitted_wal_writer(tmp_path):
    path = tmp_path / "live.db"
    destination = tmp_path / "archive.db"
    store = Store(str(path))
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    store.ensure_case("committed")
    with sqlite3.connect(path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("INSERT INTO cases(id,created) VALUES('uncommitted','2026-01-01')")
        assert copy_snapshot(path, destination)["row_counts"]["cases"] == 1
        writer.rollback()
    assert Store(str(destination)).case_exists("committed")
    assert not Store(str(destination)).case_exists("uncommitted")


def test_invalid_legacy_layout_fails_without_stamping_or_partial_migration(tmp_path):
    path = tmp_path / "not-pharos.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE cases(id TEXT PRIMARY KEY)")
    with pytest.raises(ValueError, match="Missing Pharos"):
        Store(str(path))
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (0,)
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("cases",)]


def test_process_termination_leaves_no_partial_case_update(tmp_path):
    import subprocess
    import sys

    path = str(tmp_path / "interrupted.db")
    store = Store(path)
    store.ensure_case("original")
    script = """
import os
import sys
from pharos.store import Store

store = Store(sys.argv[1])
with store.transaction():
    store.set_case_inputs("original", {"partial": 1}, 9)
    store.ensure_case("incomplete")
    os._exit(17)
"""
    child = subprocess.run([sys.executable, "-c", script, path], timeout=15, check=False)
    assert child.returncode == 17
    recovered = Store(path)
    assert recovered.case_inputs("original") == ({}, None)
    assert not recovered.case_exists("incomplete")


def test_cli_restore_with_wrong_checksum_fails_before_creating_destination(tmp_path):
    from pharos.persistence import main

    live, backup, restore = [tmp_path / filename for filename in ("live", "backup", "restore")]
    Store(str(live))
    snapshot = copy_snapshot(live, backup)
    assert main(["verify", str(backup), "--sha256", snapshot["sha256"]]) == 0
    with pytest.raises(SystemExit) as failure:
        main(["restore", str(backup), str(restore), "--sha256", "0" * 64])
    assert failure.value.code == 1
    assert not restore.exists()
