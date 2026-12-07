import hashlib
import json

from fastapi.testclient import TestClient

from pharos.api import app
from pharos import http_boundary


def token(seed):
    return hashlib.sha256(seed.encode()).hexdigest()


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def test_private_api_isolates_cases_and_evidence_before_reading_them(monkeypatch, tmp_path):
    a, b = token("fixture-alpha"), token("fixture-beta")
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({"fixtureA": digest(a), "fixtureB": digest(b)}))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path))
    ah, bh = {"Authorization": f"Bearer {a}"}, {"Authorization": f"Bearer {b}"}
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    missing = client.get("/api/cases")
    assert missing.status_code == 401 and missing.headers["www-authenticate"] == "Bearer"
    data = {"sample_id": "buyer/scope-tradeoff", "case_id": "fixture-isolated"}
    created = client.post("/api/cases/from-sample", data=data, headers=ah)
    assert created.status_code == 200, created.text
    good = client.get("/api/cases/fixture-isolated", headers=ah)
    assert good.status_code == 200
    assert good.headers["cache-control"] == "no-store"
    assert good.headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/cases/fixture-isolated", headers=bh).status_code == 404
    docs = good.json()["document_revisions"]
    item = docs[0]
    address = f"/api/cases/fixture-isolated/page?sha={item['sha256']}&page=1"
    assert client.get(address, headers=ah).status_code == 200
    assert client.get(address, headers=bh).status_code == 404
    assert len(list(tmp_path.glob("*.sqlite3"))) == 2


def test_private_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", "{}")
    r = TestClient(app).get("/api/cases")
    assert r.status_code == 503 and r.json()["code"] == "private_configuration"


def test_aggregate_limits_cover_framed_and_streamed_api_requests(monkeypatch):
    monkeypatch.setattr(http_boundary, "MAX_REQUEST_BYTES", 64)
    client = TestClient(app)
    body = bytes(65)
    assert client.post("/api/tools/estimate-arrival", content=body).status_code == 413
    stream = iter((bytes(35), bytes(35)))
    response = client.post("/api/tools/estimate-arrival", content=stream, headers={"content-type": "application/json"})
    assert response.status_code == 413, response.text


def test_private_rate_limiter_reports_a_retry_window(monkeypatch, tmp_path):
    key = token("fixture-rate")
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({"fixtureRate": digest(key)}))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path))
    client = TestClient(app)
    h = {"Authorization": f"Bearer {key}"}
    for _ in range(60):
        assert client.get("/api/cases", headers=h).status_code == 200
    response = client.get("/api/cases", headers=h)
    assert response.status_code == 429 and response.headers["retry-after"] == "60"


def test_private_case_deletion_needs_preview_and_removes_evidence(monkeypatch, tmp_path):
    key = token("fixture-deletion")
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({"fixtureDelete": digest(key)}))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path))
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {key}"}
    cid = "fixture-delete"
    path = f"/api/cases/{cid}"
    made = client.post("/api/cases/from-sample", data={"case_id": cid, "sample_id": "buyer/scope-tradeoff"}, headers=headers)
    assert made.status_code == 200
    doc = client.get(path, headers=headers).json()["document_revisions"][0]
    evidence = f"{path}/page?sha={doc['sha256']}&page=1"
    old = client.get(path + "/deletion-preview", headers=headers).headers["etag"]
    assert client.post(path + "/clarifications", json={"question": "Fixture?", "party": "Vendor", "sent": False},
                       headers=headers).status_code == 200
    assert client.delete(path, headers={**headers, "If-Match": old}).status_code == 412
    assert client.delete(path, headers=headers).status_code == 428
    current = client.get(path + "/deletion-preview", headers=headers).headers["etag"]
    assert client.delete(path, headers={**headers, "If-Match": current}).status_code == 204
    assert client.get(path, headers=headers).status_code == 404
    assert client.get(evidence, headers=headers).status_code == 404
