"""Reopen a stored workbench case through actual restarted HTTP processes."""
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = "acceptance/harbor-transformer"
CASE = "harbor-runtime-rehearsal"


@contextmanager
def server(db, logs):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        k: v for k, v in os.environ.items()
        if k in {"PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR", "TMPDIR"}
    }
    env.update(PHAROS_DB=str(db), PHAROS_LLM_PROVIDER="")
    base = f"http://127.0.0.1:{port}"
    with logs.open("ab") as log, httpx.Client(base_url=base, trust_env=False, timeout=60.0) as client:
        p = subprocess.Popen(
            [sys.executable, "-m", "pharos.api", "--port", str(port)], cwd=ROOT,
            env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(300):
                if p.poll() is not None:
                    raise RuntimeError(logs.read_text()[-2000:])
                try:
                    ready = client.get("/api/health", timeout=0.5)
                    if ready.is_success:
                        break
                except (httpx.ConnectError, httpx.TimeoutException):
                    pass
                time.sleep(0.1)
            else:
                raise TimeoutError("health check timed out")
            yield client
        finally:
            p.terminate()
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


def body(r):
    r.raise_for_status()
    return r.json()


def test_workbench_harbor_survives_two_cold_restarts(tmp_path):
    db, logs = tmp_path / "state.sqlite", tmp_path / "api.log"
    with server(db, logs) as c:
        home = c.get("/")
        assert home.is_success and "<title>Pharos" in home.text, home.text[:160]
        assert any(row["id"] == SAMPLE for row in body(c.get("/api/samples")))
        a = body(c.post("/api/cases/from-sample", data={"sample_id": SAMPLE, "case_id": CASE}))
        queue_a = body(c.get(f"/api/cases/{CASE}/clarifications"))
        cooling = next(row for row in queue_a if "17 kW" in row["question"])
        assert body(c.post(f"/api/cases/{CASE}/clarifications", json={**cooling, "sent": True}))["sent"]
        assert a["buyer_action"] == "ask"
    with server(db, logs) as c:
        queue_reloaded = body(c.get(f"/api/cases/{CASE}/clarifications"))
        assert next(row for row in queue_reloaded if row["qkey"] == cooling["qkey"])["sent"]
        b = body(c.post(f"/api/cases/{CASE}/apply-sample-revision", data={
            "sample_id": SAMPLE, "label": "B", "expected_version": a["version"],
        }))
        assert b["version"] > a["version"] and b["schedule_answer"] == "met"
        assert b["buyer_action"] == "ask" and b["buyer_plan_id"] is None
        assert c.post(f"/api/cases/{CASE}/apply-sample-revision", data={
            "sample_id": SAMPLE, "label": "B", "expected_version": a["version"],
        }).status_code == 409
        queue_b_after = body(c.get(f"/api/cases/{CASE}/clarifications"))
        assert next(row for row in queue_b_after if row["qkey"] == cooling["qkey"])["sent"]
    with server(db, logs) as c:
        replay_a = body(c.get(f"/api/cases/{CASE}/versions/{a['version']}"))
        replay_b = body(c.get(f"/api/cases/{CASE}/versions/{b['version']}"))
        assert replay_a["inputs_hash"] == a["inputs_hash"] != b["inputs_hash"] == replay_b["inputs_hash"]
        assert replay_b["buyer_action"] == "ask"
        evidence = next(e for f in replay_b["findings"] if f["key"] == "heat:cooling"
                        for e in f["requirement_evidence"])
        assert evidence["quote"] == "Cooling capacity available for this unit: 17 kW"
        page = body(c.get(f"/api/cases/{CASE}/page", params={
            "sha": evidence["sha256"], "page": evidence["page"], "document": evidence["document"],
            "role": evidence["role"], "revision": evidence["revision"] or "",
        }))
        assert evidence["quote"] in page["text"]
