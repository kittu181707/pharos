import hashlib
import json
import os

import pytest
from fastapi.testclient import TestClient

from pharos.api import app
from pharos.private_audit import PrivateAudit

pytestmark = pytest.mark.skipif(os.name != "posix", reason="The optional audit file is POSIX-only.")
SECRET = "a-private-test-token-" + "x" * 24
PRINCIPAL = "audit-fixture"


def _settings(monkeypatch, tmp_path):
    state = tmp_path / "state"
    log_dir = tmp_path / "audit"
    log_dir.mkdir(mode=0o700)
    audit = log_dir / "access.jsonl"
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({
        PRINCIPAL: hashlib.sha256(SECRET.encode()).hexdigest(),
    }))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(state))
    monkeypatch.setenv("PHAROS_PRIVATE_AUDIT_PATH", str(audit))
    return state, audit, {"Authorization": f"Bearer {SECRET}"}


def test_authenticated_request_persists_only_metadata(monkeypatch, tmp_path):
    _, path, auth = _settings(monkeypatch, tmp_path)
    client = TestClient(app)
    assert client.get("/api/cases").status_code == 401
    assert not path.exists()
    assert client.get("/api/cases/private-case-secret?hint=not-for-log", headers=auth).status_code == 404
    text = path.read_text()
    events = [json.loads(line) for line in text.splitlines()]
    assert [row["phase"] for row in events] == ["admitted", "finished"]
    assert [row["status"] for row in events] == [None, 404]
    assert events[0]["request"] == events[1]["request"]
    assert all(row["operation"] == "cases" and row["method"] == "GET" for row in events)
    assert all(row["principal_sha256"] == hashlib.sha256(PRINCIPAL.encode()).hexdigest() for row in events)
    for secret in (SECRET, PRINCIPAL, "private-case-secret", "not-for-log", str(path)):
        assert secret not in text
    assert path.stat().st_mode & 0o077 == 0


def test_admission_fails_closed_when_audit_path_is_not_private(monkeypatch, tmp_path):
    state, path, auth = _settings(monkeypatch, tmp_path)
    path.touch()
    path.chmod(0o644)
    client = TestClient(app)
    message = client.post("/api/cases/from-sample", headers=auth,
                          data={"case_id": "sensitive", "sample_id": "buyer/scope-tradeoff"})
    assert message.status_code == 503
    assert message.json()["code"] == "private_audit"
    assert str(path) not in message.text
    assert not state.exists()
    assert path.read_bytes() == b""


def test_finish_failure_cannot_reverse_an_already_admitted_result(monkeypatch, tmp_path, caplog):
    _, path, auth = _settings(monkeypatch, tmp_path)
    write = PrivateAudit.append

    def append(self, phase, status=None):
        if phase == "finished":
            raise OSError("sensitive failure path")
        write(self, phase, status)

    monkeypatch.setattr(PrivateAudit, "append", append)
    response = TestClient(app).get("/api/cases", headers=auth)
    assert response.status_code == 200
    assert json.loads(path.read_text())["phase"] == "admitted"
    assert "Private API audit outcome could not be stored." in caplog.text
    assert "sensitive failure path" not in caplog.text


def test_concurrent_local_audit_events_are_complete_and_correlatable(tmp_path):
    from collections import defaultdict
    from concurrent.futures import ThreadPoolExecutor

    directory = tmp_path / "audit"
    directory.mkdir(mode=0o700)
    path = directory / "concurrent.jsonl"

    def dispatch(number):
        audit = PrivateAudit(str(path), PRINCIPAL, "POST", f"/api/cases/secret-{number}")
        audit.append("admitted")
        audit.append("finished", 200)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(dispatch, range(12)))
    grouped = defaultdict(list)
    raw = path.read_text()
    assert "secret-" not in raw
    for line in raw.splitlines():
        row = json.loads(line)
        grouped[row["request"]].append((row["phase"], row["status"]))
    assert len(grouped) == 12
    assert all(value == [("admitted", None), ("finished", 200)] for value in grouped.values())
