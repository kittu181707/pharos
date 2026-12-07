import base64
import hashlib
import json
import shutil
import subprocess

import pytest

from pharos.vendor_signatures import TRUST_ENV, verify_detached
from pharos.vendors import VendorDetachedSignature, VendorOriginalDocument, prequalify_vendor
from test_vendors import prequal_request


def b64(value):
    return base64.b64encode(value).decode()


@pytest.fixture
def signed_original(monkeypatch, tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("OpenSSL CLI not installed")
    request = prequal_request()
    evidence = request.packet.legal.evidence
    data = evidence.quote.encode()
    original = tmp_path / "original"
    original.write_bytes(data)
    key = tmp_path / "private.pem"
    subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True)
    der = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER"])
    signature = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-inkey", str(key),
                                         "-rawin", "-in", str(original)])
    monkeypatch.setenv(TRUST_ENV, json.dumps({"operator-vetted": der[-32:].hex()}))
    request.require_trusted_document_signatures = True
    request.original_documents = [VendorOriginalDocument(
        document=evidence.document, content_base64=b64(data),
        detached_signature=VendorDetachedSignature(key_id="operator-vetted", signature_base64=b64(signature)),
    )]
    evidence.page = 1
    evidence.row = None
    evidence.sha256 = hashlib.sha256(data).hexdigest()
    return request, data, der


def _legal(result):
    return next(c for c in result.criteria if c.key == "legal")


def test_signature_verified_but_issuer_not_vetted(signed_original):
    request, data, der = signed_original
    result = prequalify_vendor(request)
    check, = result.document_signatures
    assert check.signature_status == "verified_trusted_key"
    assert check.document_sha256 == hashlib.sha256(data).hexdigest()
    assert check.trusted_key_fingerprint_sha256 == hashlib.sha256(der).hexdigest()
    assert check.issuer_status == "not_independently_vetted"
    assert _legal(result).status == "pass"


def test_caller_cannot_replace_signed_bytes_by_updating_hash(signed_original):
    request, data, _ = signed_original
    changed = data + b"\nSome extra material."
    request.original_documents[0].content_base64 = b64(changed)
    request.packet.legal.evidence.sha256 = hashlib.sha256(changed).hexdigest()
    result = prequalify_vendor(request)
    assert result.document_signatures[0].signature_status == "invalid"
    assert _legal(result).provenance == "original_bytes_checked"
    assert _legal(result).status == "needs_data"


@pytest.mark.parametrize("variant, expected", [
    ("unknown", "untrusted_signer"), ("missing", "not_supplied"), ("no_cli", "verification_unavailable"),
])
def test_required_signature_fails_closed(signed_original, monkeypatch, variant, expected):
    request, _, _ = signed_original
    if variant == "unknown":
        request.original_documents[0].detached_signature.key_id = "not-vetted"
    elif variant == "missing":
        request.original_documents[0].detached_signature = None
    else:
        monkeypatch.setenv("PATH", "")
    result = prequalify_vendor(request)
    assert result.document_signatures[0].signature_status == expected
    assert result.document_signatures[0].trusted_key_fingerprint_sha256 is None
    assert _legal(result).status == "needs_data"


def test_ambiguous_trust_configuration_does_not_load(monkeypatch):
    monkeypatch.setenv(TRUST_ENV, '{"key":"' + "ab" * 32 + '","key":"' + "cd" * 32 + '"}')
    assert verify_detached(b"data", "key", b64(bytes(64))) == ("verification_unavailable", None)
