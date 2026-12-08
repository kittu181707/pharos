import hashlib
import json

from fastapi.testclient import TestClient

from pharos.api import app

_KEY = "private-rpc-key-0001"
_ROUTE = "/api/tools/decide"
_CASE = {"case_id": "idempotent-http", "expected_version": 0, "documents": [
    {"role": "alternate", "name": "offer.txt", "text": "Transformer\nRated capacity: 1250 kVA\n"},
]}


def _private(monkeypatch, state):
    tokens = {f"keyed-{tag}": tag * 43 for tag in ("A", "B")}
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({
        name: hashlib.sha256(key.encode()).hexdigest() for name, key in tokens.items()
    }))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(state))
    return [{"Authorization": f"Bearer {key}", "Idempotency-Key": _KEY} for key in tokens.values()]


def test_private_http_retry_has_original_metadata_and_is_tenant_scoped(monkeypatch, tmp_path):
    a, b = _private(monkeypatch, tmp_path / "state")
    client = TestClient(app)
    first = client.post(_ROUTE, headers=a, json=_CASE)
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    update = client.post(_ROUTE, headers={"Authorization": a["Authorization"]}, json={
        "case_id": _CASE["case_id"], "expected_version": 1, "recovery_target_weeks": 4,
    })
    assert update.status_code == 200, update.text
    assert update.json()["version"] == 2
    assert client.post(_ROUTE, headers=a, json=_CASE).json() == first.json()
    conflict = client.post(_ROUTE, headers=a, json={**_CASE, "recovery_target_weeks": 5})
    assert conflict.status_code == 409
    body = conflict.json()
    assert body.pop("review")["required"] is True  # tool errors also hand the case to a person
    assert body == {"detail": {"code": "idempotency_conflict"}}
    assert _KEY not in conflict.text
    peer = client.post(_ROUTE, headers=b, json={**_CASE, "recovery_target_weeks": 5})
    assert peer.status_code == 200
    assert peer.json()["version"] == 1
    assert peer.json()["inputs_hash"] != first.json()["inputs_hash"]


def test_duplicate_key_header_and_missing_version_never_create_case(monkeypatch, tmp_path):
    a, _ = _private(monkeypatch, tmp_path / "state")
    client = TestClient(app)
    duplicate = client.post(_ROUTE, headers=[*a.items(), ("Idempotency-Key", "different-key-001")], json=_CASE)
    assert duplicate.status_code == 400
    assert duplicate.json()["detail"]["code"] == "invalid_idempotency_key"
    missing = client.post(_ROUTE, headers=a, json={**_CASE, "expected_version": None})
    assert missing.status_code == 400
    assert missing.json()["detail"]["code"] == "missing_case_version_for_idempotency"
    assert client.get("/api/cases", headers=a).json() == []


def test_idempotency_is_not_offered_by_the_public_demo(monkeypatch):
    monkeypatch.delenv("PHAROS_API_TOKEN_DIGESTS", raising=False)
    monkeypatch.delenv("PHAROS_API_TENANT_DIR", raising=False)
    response = TestClient(app).post(_ROUTE, headers={"Idempotency-Key": _KEY}, json=_CASE)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "private_idempotency_required"
