from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess

import pytest

from pharos.vendor_signatures import TRUST_ENV
from pharos.vendors import (PacketEvidence, PrequalificationRequirements, VendorDetachedSignature,
                            VendorOriginalDocument, prequalify_vendor)
from test_vendors import prequal_request


def _request():
    request = prequal_request()
    request.requirements = PrequalificationRequirements(
        license_jurisdictions=["Texas"], require_litigation_disclosure=False,
    )
    return request


def _criterion(result, key="license:Texas"):
    return next(item for item in result.criteria if item.key == key)


def _upload(evidence, body, signer=None):
    evidence.sha256 = hashlib.sha256(body).hexdigest()
    evidence.page = 1
    evidence.row = 1
    return VendorOriginalDocument(
        document=evidence.document, content_base64=base64.b64encode(body).decode(),
        detached_signature=signer(body) if signer else None,
    )


def _counter_row(request, text, document="Status notice"):
    record = request.packet.licenses[0].model_copy(deep=True)
    record.evidence = PacketEvidence(document=document, quote=text)
    request.packet.licenses.append(record)


def test_same_number_revoked_in_packet_blocks_apparently_current_license():
    request = _request()
    active = request.packet.licenses[0].evidence.quote
    revoked = "License TX-EL-771204 · Texas · Status: Revoked · Expires 03/31/2027"
    _counter_row(request, revoked)
    result = prequalify_vendor(request)
    license = _criterion(result)
    assert result.status == license.status == "needs_data"
    assert license.confidence == 0.0
    assert [citation.quote for citation in license.evidence] == [active, revoked]
    assert license.provenance == "buyer_excerpt_only"


@pytest.mark.parametrize("archived", [
    "License TX-EL-771204-SUB was revoked in an unrelated case.",
    "License TX-EL-771204 is not revoked according to the separate note.",
    "License TX-EL-771204 · Texas · License TX-EL-999999 · Status: Revoked",
])
def test_other_identifiers_and_negation_do_not_block_the_current_license(archived):
    request = _request()
    evidence = request.packet.licenses[0].evidence
    request.original_documents = [
        _upload(request.packet.legal.evidence, request.packet.legal.evidence.quote.encode()),
        _upload(evidence, (evidence.quote + "\n" + archived).encode()),
    ]
    result = prequalify_vendor(request)
    assert result.status == "pass"
    assert _criterion(result).status == "pass"
    assert result.original_document_checks == "complete"
    assert result.document_signatures[1].issuer_status == "not_independently_vetted"


@pytest.mark.parametrize("other", [
    "License TX-EL-771204 was revoked by the authority.",
    "License TX-EL-771204 · Texas · Expires 2025-03-31",
])
def test_numbered_contradiction_on_another_page_blocks_exact_quote(other):
    request = _request()
    evidence = request.packet.licenses[0].evidence
    body = (evidence.quote + "\fStatus review for the identified credential\n" + other).encode()
    request.original_documents = [
        _upload(request.packet.legal.evidence, request.packet.legal.evidence.quote.encode()),
        _upload(evidence, body),
    ]
    result = prequalify_vendor(request)
    criterion = _criterion(result)
    assert result.status == criterion.status == "needs_data"
    assert result.original_document_checks == "complete"
    assert criterion.provenance == "original_bytes_checked"
    anchor, contradiction = criterion.evidence
    assert anchor.page == 1 and anchor.row == 1
    assert contradiction.page == 2 and contradiction.row == 2
    assert contradiction.document == anchor.document and contradiction.sha256 == anchor.sha256
    assert contradiction.quote == other


def test_a_signature_on_conflicting_bytes_does_not_clear_revocation(tmp_path, monkeypatch):
    if not shutil.which("openssl"):
        pytest.skip("OpenSSL CLI not installed")
    private_key = tmp_path / "private.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(private_key)], check=True)
    der = subprocess.check_output(["openssl", "pkey", "-in", str(private_key), "-pubout", "-outform", "DER"])
    monkeypatch.setenv(TRUST_ENV, json.dumps({"operator-only": der[-32:].hex()}))

    def signer(body):
        original = tmp_path / "data"
        original.write_bytes(body)
        signature = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-inkey", str(private_key),
                                             "-rawin", "-in", str(original)])
        return VendorDetachedSignature(key_id="operator-only", signature_base64=base64.b64encode(signature).decode())

    request = _request()
    request.require_trusted_document_signatures = True
    legal = request.packet.legal.evidence
    evidence = request.packet.licenses[0].evidence
    body = (evidence.quote + "\nLicense TX-EL-771204 · Status: Suspended").encode()
    request.original_documents = [_upload(legal, legal.quote.encode(), signer), _upload(evidence, body, signer)]
    result = prequalify_vendor(request)
    assert {data.signature_status for data in result.document_signatures} == {"verified_trusted_key"}
    assert {data.issuer_status for data in result.document_signatures} == {"not_independently_vetted"}
    assert _criterion(result).status == "needs_data"


def test_missing_original_check_is_explicit_even_if_other_cites_match():
    request = _request()
    evidence = request.packet.legal.evidence
    request.original_documents = [_upload(evidence, evidence.quote.encode())]
    result = prequalify_vendor(request)
    assert result.original_document_checks == "incomplete"
    assert _criterion(result, "legal").provenance == "original_bytes_checked"
    assert _criterion(result).provenance == "original_missing_or_mismatched"


def test_certification_uses_explicit_certificate_number_to_bind_conflict():
    request = _request()
    request.requirements.license_jurisdictions = []
    request.requirements.required_certifications = ["ISO 9001"]
    legal = request.packet.legal.evidence
    certificate = request.packet.certifications[0]
    certificate.certificate_id = "24-1187"
    evidence = certificate.evidence
    body = (evidence.quote + "\nCertificate 24-1187 · Status: Withdrawn").encode()
    request.original_documents = [_upload(legal, legal.quote.encode()), _upload(evidence, body)]
    result = prequalify_vendor(request)
    criterion = _criterion(result, "certification:ISO 9001")
    assert criterion.status == "needs_data"
    assert criterion.evidence[-1].quote == "Certificate 24-1187 · Status: Withdrawn"


def test_http_prequalification_returns_counterevidence_lineage():
    from fastapi.testclient import TestClient

    from pharos.api import app

    request = _request()
    legal = request.packet.legal.evidence
    evidence = request.packet.licenses[0].evidence
    hold = "License TX-EL-771204 · Status: Cancelled"
    body = (evidence.quote + "\n" + hold).encode()
    request.original_documents = [_upload(legal, legal.quote.encode()), _upload(evidence, body)]
    response = TestClient(app).post("/api/tools/prequalify-vendor", json=request.model_dump(mode="json"))
    assert response.status_code == 200
    assert response.json()["original_document_checks"] == "complete"
    license_row = next(row for row in response.json()["criteria"] if row["key"] == "license:Texas")
    assert license_row["status"] == "needs_data"
    assert license_row["evidence"][-1] == {
        "document": evidence.document, "quote": hold, "page": 1, "row": 2, "sha256": hashlib.sha256(body).hexdigest(),
    }
