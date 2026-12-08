import hashlib
import json

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.ingest import parse_bytes
from pharos.store import Store


BODY = b"The required rated power of this transformer is 2500 kVA."
SHA = hashlib.sha256(BODY).hexdigest()


def auth(monkeypatch, tmp_path):
    keys = {name: hashlib.sha256(name.encode()).hexdigest() for name in ("evidenceA", "evidenceB")}
    monkeypatch.setenv("PHAROS_API_TOKEN_DIGESTS", json.dumps({
        name: hashlib.sha256(key.encode()).hexdigest() for name, key in keys.items()
    }))
    monkeypatch.setenv("PHAROS_API_TENANT_DIR", str(tmp_path))
    return [{"Authorization": f"Bearer {key}"} for key in keys.values()]


def test_page_requires_exact_citation_for_shared_digest(monkeypatch, tmp_path):
    tenant, peer = auth(monkeypatch, tmp_path)
    client = TestClient(app)
    case = "shared-source-bytes"
    upload = client.post(
        "/api/upload", headers=tenant, data={"case_id": case, "roles": "spec,alternate", "revisions": ",A"},
        files=[("files", ("buyer + plan.txt", BODY)), ("files", ("vendor offer.txt", BODY))],
    )
    assert upload.status_code == 200, upload.text
    assert client.post(
        f"/api/cases/{case}/revise", headers=tenant, data={"role": "alternate", "revision": "B"},
        files={"file": ("vendor offer.txt", BODY)},
    ).status_code == 200
    address = f"/api/cases/{case}/page"
    base = {"sha": SHA, "page": 1}
    legacy = client.get(address, headers=tenant, params=base)
    assert legacy.status_code == 409
    assert "full citation identity" in legacy.json()["detail"]
    assert "vendor offer" not in legacy.text
    for document, role, revision in [
        ("buyer + plan.txt", "spec", ""), ("vendor offer.txt", "alternate", "A"), ("vendor offer.txt", "alternate", "B"),
    ]:
        selector = {**base, "document": document, "role": role, "revision": revision}
        result = client.get(address, headers=tenant, params=selector)
        assert result.status_code == 200
        page = result.json()
        assert (page["document"], page["role"], page["revision"]) == (document, role, revision or None)
        assert page["text"].encode() == BODY
        assert client.get(address, headers=peer, params=selector).status_code == 404
    assert client.get(address, headers=peer, params=base).status_code == 404
    assert client.get(address, headers=tenant, params={**base, "role": "alternate", "document": "vendor offer.txt"}).status_code == 400
    assert client.get(address, headers=tenant, params={
        **base, "role": "alternate", "document": "vendor offer.txt", "revision": "",
    }).status_code == 404


def test_single_original_remains_accessible_without_citation_parameters(monkeypatch, tmp_path):
    tenant, _ = auth(monkeypatch, tmp_path)
    client = TestClient(app)
    case = "unique-original"
    upload = client.post(
        "/api/upload", headers=tenant, data={"case_id": case, "roles": "spec,alternate"},
        files=[("files", ("buyer.txt", BODY)), ("files", ("vendor.txt", BODY + b" Supplier confirms this."))],
    )
    assert upload.status_code == 200, upload.text
    response = client.get(f"/api/cases/{case}/page", headers=tenant, params={"sha": SHA, "page": 1})
    assert response.status_code == 200
    assert response.json()["document"] == "buyer.txt"


def test_reprocessing_exact_document_identity_does_not_make_legacy_selector_ambiguous():
    store = Store(":memory:")
    store.ensure_case("reprocessed")
    doc = parse_bytes("buyer.txt", BODY, "spec")
    assert store.add_document("reprocessed", doc.model_copy(update={"parse_generation": 1}))
    assert store.add_document("reprocessed", doc.model_copy(update={"parse_generation": 2}))
    assert store.get_page("reprocessed", SHA, 1)["text"].encode() == BODY
