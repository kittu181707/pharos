"""Run a local recovery drill with two real server processes and synthetic cases."""
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx

from pharos.persistence import copy_snapshot, verify_checksum


# A stdin pipe works even when the Windows runner has no shared console.
_WINDOWS_SERVER = """
import _thread
import sys
from threading import Thread

from pharos.server import main

def stop_on_eof():
    sys.stdin.buffer.read()
    _thread.interrupt_main()

Thread(target=stop_on_eof, daemon=True).start()
main()
"""


def _request_shutdown(proc):
    if proc.stdin is not None:
        proc.stdin.close()
    else:
        proc.terminate()


@contextmanager
def _server(state, token):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "PHAROS_MCP_STATE_DIR": str(state),
           "PHAROS_MCP_BEARER_KEYS": json.dumps({"drill-principal": token}),
           "PHAROS_MCP_ALLOWED_HOSTS": f"127.0.0.1:{port}"}
    windows = sys.platform == "win32"
    entrypoint = ["-c", _WINDOWS_SERVER] if windows else ["-m", "pharos.server"]
    with subprocess.Popen(
        [sys.executable, *entrypoint, "--http", "--authenticated", "--port", str(port)],
        stdin=subprocess.PIPE if windows else None,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env,
    ) as proc:
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError(f"MCP drill server exited before readiness ({proc.returncode})")
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.03)
            else:
                raise TimeoutError("MCP drill server did not start.")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10,
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/json, text/event-stream",
                         "MCP-Protocol-Version": "2025-03-26"},
            ) as client:
                yield proc, client
        finally:
            if proc.poll() is None:
                _request_shutdown(proc)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def _call(client, arguments, rpc_id=1):
    response = client.post("/mcp", json={
        "jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
        "params": {"name": "recovery_brief", "arguments": arguments},
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == rpc_id
    result = payload["result"]
    assert not result.get("isError"), result
    return json.loads(result["content"][0]["text"])


def test_authenticated_restore_after_live_backup_and_server_loss(tmp_path):
    starting = tmp_path / "primary"
    restored = tmp_path / "restored"
    restored.mkdir(mode=0o700)
    snapshot = tmp_path / "backup.sqlite3"
    token = secrets.token_urlsafe(36)
    case = {
        "case_id": "uploaded-recovery-drill",
        "expected_version": 0,
        "idempotency_key": "drill-request-0001",
        "documents": [
            {"role": "spec", "name": "drill-buyer.txt", "text": "Transformer\nRated capacity: 1500 kVA\n"},
            {"role": "alternate", "name": "drill-offer.txt", "text": "Transformer\nRated capacity: 1250 kVA\n"},
        ],
    }
    with _server(starting, token) as (primary, client):
        original = _call(client, case)
        backup = copy_snapshot(starting / "drill-principal.sqlite3", snapshot)
        assert backup["row_counts"]["decisions"] == 1
        assert backup["row_counts"]["documents"] == 2
        assert _call(client, {"case_id": case["case_id"], "expected_version": 1,
                              "recovery_target_weeks": 4}, 2)["version"] == 2
        primary.kill()
        assert primary.wait(timeout=5) != 0

    verify_checksum(snapshot, backup["sha256"])
    copy_snapshot(snapshot, restored / "drill-principal.sqlite3")
    with _server(restored, token) as (_, client):
        replayed = _call(client, case, 3)
        assert original == replayed
        decision = _call(client, {"case_id": case["case_id"]}, 4)
        assert decision["version"] == 1
        assert decision["version"] == original["version"]
        assert decision["requirement_checks"] == original["requirement_checks"]
        assert len(decision["history"]) == 1
        assert _call(client, {"case_id": case["case_id"], "expected_version": 1,
                              "recovery_target_weeks": 6}, 5)["version"] == 2
