import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import JOB_SCHEMA, SCHEMA, Store

KEY = "recovery-key-001"
DOCS = [
    DocumentInput(role="spec", name="spec.txt", text="Transformer\nRated capacity: 1500 kVA\n"),
    DocumentInput(role="alternate", name="alternate.txt", text="Transformer\nRated capacity: 1250 kVA\n"),
]


def test_version_two_migration_and_replay_after_restart_and_revision(tmp_path):
    path = tmp_path / "project.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA + JOB_SCHEMA + "PRAGMA user_version = 2;")
    inp = CaseInput(case_id="review", expected_version=0, documents=DOCS)
    initial = core.decide_and_ask(inp, Store(str(path)), idempotency_key=KEY)
    store = Store(str(path))
    revised = core.decide_and_ask(CaseInput(case_id="review", expected_version=1, recovery_target_weeks=4), store)
    assert revised.version == 2
    assert core.decide_and_ask(inp, store, idempotency_key=KEY) == initial
    with pytest.raises(core.RecoveryKeyConflict):
        core.decide_and_ask(inp.model_copy(update={"recovery_target_weeks": 3}), store, idempotency_key=KEY)
    assert [row["version"] for row in store.history("review")] == [1, 2]
    assert store.delete_case("review", store.case_deletion_fingerprint("review")) == "deleted"
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3
        assert connection.execute("SELECT count(*) FROM recovery_receipts").fetchone()[0] == 0


def test_same_key_concurrent_across_independent_store_connections(tmp_path, monkeypatch):
    path = str(tmp_path / "parallel.sqlite3")
    stores = [Store(path), Store(path)]
    original = core._docs_from_inputs
    barrier = Barrier(len(stores))

    def parse(docs, base, root):
        if docs:
            barrier.wait(timeout=5)
        return original(docs, base, root)

    monkeypatch.setattr(core, "_docs_from_inputs", parse)
    inp = CaseInput(case_id="parallel", expected_version=0, documents=DOCS)
    with ThreadPoolExecutor(max_workers=len(stores)) as pool:
        results = list(pool.map(lambda st: core.decide_and_ask(inp, st, idempotency_key=KEY), stores))
    assert results[0] == results[1]
    assert len(stores[0].history("parallel")) == 1
    assert len(stores[0].document_revisions("parallel")) == len(DOCS)


def test_receipt_write_failure_rolls_back_case_and_allows_retry(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "failed.sqlite3"))
    inp = CaseInput(case_id="rollback", expected_version=0, documents=DOCS)

    def unavailable(*_args):
        raise sqlite3.OperationalError("simulated unavailable write")

    with monkeypatch.context() as patch:
        patch.setattr(store, "save_recovery_receipt", unavailable)
        with pytest.raises(sqlite3.OperationalError):
            core.decide_and_ask(inp, store, idempotency_key=KEY)
    assert not store.case_exists("rollback")
    assert core.decide_and_ask(inp, store, idempotency_key=KEY).version == 1


def test_receipt_cap_keeps_existing_replays_and_rejects_new_keys(tmp_path, monkeypatch):
    from pharos import store as storage

    monkeypatch.setattr(storage, "MAX_RECOVERY_RECEIPTS", 1)
    store = Store(str(tmp_path / "cap.sqlite3"))
    inp = CaseInput(case_id="cap", expected_version=0, documents=DOCS)
    initial = core.decide_and_ask(inp, store, idempotency_key=KEY)
    update = CaseInput(case_id="cap", expected_version=1, recovery_target_weeks=4)
    with pytest.raises(storage.RecoveryReceiptLimit):
        core.decide_and_ask(update, store, idempotency_key="recovery-key-002")
    assert core.decide_and_ask(inp, store, idempotency_key=KEY) == initial
    assert [row["version"] for row in store.history("cap")] == [1]
    assert store.case_inputs("cap")[1] is None
