"""Exercise legitimate same-tenant competing updates over two loopback MCP servers."""
import json
import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import closing
from threading import Barrier

from test_mcp_disaster_recovery import _request_shutdown, _server


def _request(client, arguments, rpc_id):
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
        "params": {"name": "recovery_brief", "arguments": arguments},
    })
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    message = response.json()
    assert message["id"] == rpc_id
    return message["result"]


def _success(reply):
    assert not reply.get("isError"), reply
    payload = reply["structuredContent"]
    assert json.loads(reply["content"][0]["text"]) == payload
    assert payload["meta"]["model_calls"] == 0
    return payload


def _competing(database, contenders):
    """Keep a brief operator-held write transaction while both clients start."""
    barrier = Barrier(len(contenders) + 1, timeout=5)

    def request(client, arguments, rpc_id):
        barrier.wait()
        return _request(client, arguments, rpc_id)

    with closing(sqlite3.connect(database)) as operator, ThreadPoolExecutor(max_workers=len(contenders)) as executor:
        operator.execute("BEGIN IMMEDIATE")
        futures = [executor.submit(request, *contender) for contender in contenders]
        try:
            barrier.wait()
            # The requests have started on separate clients. Neither can commit
            # while the parent connection owns SQLite's writer reservation.
            assert not wait(futures, timeout=0.1).done
        finally:
            operator.rollback()
        return [future.result(timeout=15) for future in futures]


def _rows(database, case_id):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as observer:
        assert observer.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        versions = observer.execute("SELECT version FROM decisions WHERE case_id=? ORDER BY version", (case_id,))
        names = observer.execute("SELECT name FROM documents WHERE case_id=? ORDER BY seq", (case_id,))
        receipts = observer.execute("SELECT count(*) FROM recovery_receipts WHERE case_id=?", (case_id,))
        return [row[0] for row in versions], [row[0] for row in names], receipts.fetchone()[0]


def test_two_authenticated_workers_share_versioned_case_updates_and_replay(tmp_path, monkeypatch):
    monkeypatch.delenv("PHAROS_LLM_PROVIDER", raising=False)
    state = tmp_path / "shared-private-state"
    database = state / "drill-principal.sqlite3"
    token = secrets.token_urlsafe(36)
    case = "multi-process-recovery"
    create = {
        "case_id": case, "expected_version": 0, "idempotency_key": "shared-process-create",
        "documents": [
            {"role": "spec", "name": "requirements.txt", "text": "Transformer\nRated capacity: 1500 kVA\n"},
            {"role": "alternate", "name": "baseline-offer.txt", "text": "Transformer\nRated capacity: 1250 kVA\n"},
        ],
    }

    def revision(label, rating):
        return {"case_id": case, "expected_version": 1, "idempotency_key": f"shared-process-revision-{label}",
                "revised_documents": [{"role": "alternate", "name": f"offer-{label}.txt", "revision": label,
                                       "text": f"Transformer\nRated capacity: {rating} kVA\n"}]}

    a, b = revision("A", 1350), revision("B", 1450)
    with _server(state, token) as (process_a, client_a):
        with _server(state, token) as (process_b, client_b):
            assert process_a.pid != process_b.pid
            initial_a, initial_b = (_success(reply) for reply in _competing(
                database, [(client_a, create, 11), (client_b, create, 12)]
            ))
            assert initial_a == initial_b and initial_a["version"] == 1
            assert _rows(database, case) == ([1], ["requirements.txt", "baseline-offer.txt"], 1)

            competing = _competing(database, [(client_a, a, 21), (client_b, b, 22)])
            successes = [i for i, reply in enumerate(competing) if not reply.get("isError")]
            assert len(successes) == 1
            winner = successes[0]
            committed = _success(competing[winner])
            failed = competing[1 - winner]
            assert failed.get("structuredContent") is None
            assert failed["_meta"]["pharos/error"]["code"] == "CASE_VERSION_CONFLICT"
            assert failed["_meta"]["pharos/error"]["safeToRetryWithoutRechecking"] is False
            assert committed["version"] == 2
            assert [row["version"] for row in committed["history"]] == [1, 2]
            winner_request = [a, b][winner]
            winning_document = winner_request["revised_documents"][0]["name"]
            assert _rows(database, case) == ([1, 2], ["requirements.txt", "baseline-offer.txt", winning_document], 2)

            # Route retries to the other process; receipts are not worker-local.
            other_client = [client_b, client_a][winner]
            assert _success(_request(other_client, winner_request, 23)) == committed
            assert _success(_request(other_client, create, 24)) == initial_a

            _request_shutdown(process_b)
            process_b.wait(timeout=5)
            assert b"Application shutdown complete" in process_b.log_path.read_bytes()

        # An ordinary local worker stop leaves the other service and state usable.
        assert process_b.poll() is not None and process_a.poll() is None
        assert _success(_request(client_a, winner_request, 31)) == committed

    # This boots a fresh worker on the same file, not from a restored snapshot.
    with _server(state, token) as (_, restarted):
        assert _success(_request(restarted, create, 41)) == initial_a
        assert _success(_request(restarted, winner_request, 42)) == committed
        current = _success(_request(restarted, {"case_id": case}, 43))
        assert current["version"] == 2
        assert _rows(database, case) == ([1, 2], ["requirements.txt", "baseline-offer.txt", winning_document], 2)
