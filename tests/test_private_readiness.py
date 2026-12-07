import hashlib
import json
import sqlite3

from fastapi.testclient import TestClient

from pharos.api import app


def _configure(monkeypatch, state):
    tokens = {"probeA": "a" * 45, "probeB": "b" * 45}
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({
        name: hashlib.sha256(key.encode()).hexdigest() for name, key in tokens.items()
    }))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(state))
    return [{"Authorization": "Bearer " + key} for key in tokens.values()]


def test_readiness_is_authorized_scoped_and_never_provisions(monkeypatch, tmp_path):
    state = tmp_path / "private"
    a, b = _configure(monkeypatch, state)
    client = TestClient(app)
    url = "/api/private/readiness"
    assert client.get("/api/health").status_code == 200
    assert client.get(url).status_code == 401
    assert client.get(url, headers=a).status_code == 503
    assert not state.exists()
    assert client.get("/api/cases", headers=a).status_code == 200
    assert len(list(state.glob("*.sqlite3"))) == 1
    ok = client.get(url, headers=a)
    assert ok.status_code == 200
    assert ok.headers["cache-control"] == "no-store"
    assert ok.json() == {"status": "ready", "storage": "schema_read"}
    assert client.get(url, headers=b).status_code == 503
    assert len(list(state.glob("*.sqlite3"))) == 1
    for db in state.glob("*.sqlite3"):
        db.unlink()
    assert client.get(url, headers=a).status_code == 503
    assert not list(state.glob("*.sqlite3"))


def test_invalid_storage_schema_is_redacted(monkeypatch, tmp_path):
    state = tmp_path / "private"
    state.mkdir(mode=0o700)
    a, _ = _configure(monkeypatch, state)
    filename = hashlib.sha256(b"probeA").hexdigest() + ".sqlite3"
    with sqlite3.connect(state / filename) as conn:
        conn.execute("PRAGMA user_version=999")
    client = TestClient(app)
    for path in ("/api/private/readiness", "/api/cases"):
        result = client.get(path, headers=a)
        assert result.status_code == 503
        assert result.json()["code"] == "private_storage"
        assert filename not in result.text
        assert str(state) not in result.text
    with sqlite3.connect(state / filename) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (999,)


def test_readiness_does_not_expose_demo_runtime(monkeypatch):
    monkeypatch.delenv("PHAROS_API_TOKEN_DIGESTS", raising=False)
    monkeypatch.delenv("PHAROS_API_TENANT_DIR", raising=False)
    assert TestClient(app).get("/api/private/readiness").status_code == 404


def test_database_failure_after_provisioning_is_redacted_without_demo_fallback(monkeypatch, tmp_path):
    state = tmp_path / "private"
    a, _ = _configure(monkeypatch, state)
    client = TestClient(app)
    assert client.get("/api/cases", headers=a).status_code == 200
    (db,) = state.glob("*.sqlite3")
    db.write_bytes(b"unreadable local state")
    for path in ("/api/private/readiness", "/api/cases", "/api/cases/scope-tradeoff"):
        r = client.get(path, headers=a)
        assert r.status_code == 503
        assert r.json()["code"] == "private_storage"
        assert str(db) not in r.text
    assert db.read_bytes() == b"unreadable local state"
