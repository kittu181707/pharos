"""Conservative legal-identity pre-screen; never an issuer verification."""
import base64
import hashlib

import pytest

from pharos.vendors import (
    LegalRecord, PacketEvidence, PrequalificationRequirements,
    VendorOriginalDocument, prequalify_vendor,
)
from test_vendors import prequal_request

ENTITY = "Harbor Switchgear LLC"
ID = "REG-1856"
VALID = f"{ENTITY} · Status: Active · Washington · Registration {ID}"


def _request(quote=VALID, *, status="active", original=False):
    request = prequal_request()
    request.requirements = PrequalificationRequirements(require_litigation_disclosure=False)
    request.packet.legal_name = ENTITY
    request.packet.legal = LegalRecord(
        legal_name=ENTITY, registration_id=ID, jurisdiction="Washington", status=status,
        evidence=PacketEvidence(document="Domestic registration record.txt", quote=quote),
    )
    if original:
        evidence = request.packet.legal.evidence
        data = quote.encode()
        evidence.sha256 = hashlib.sha256(data).hexdigest()
        evidence.page = 1
        evidence.row = 1
        request.original_documents = [VendorOriginalDocument(
            document=evidence.document, content_base64=base64.b64encode(data).decode(),
        )]
    return request


@pytest.mark.parametrize("quote", [
    VALID.replace(ID, ID + "-BRANCH"),
    VALID.replace(ID, "SUB-" + ID),
    VALID.replace("Washington", "Washington County"),
    VALID.replace("Washington", "Jurisdiction: Oregon; previous jurisdiction: Washington"),
    VALID + "; Registration REG-7777",
    VALID.replace(f"Registration {ID}", f"Parent registration: {ID}; Registration REG-7777"),
    VALID.replace("Status: Active", "Status: Active pending reinstatement"),
    VALID.replace("Status: Active", "Prior status: Active"),
    VALID.replace("Status: Active", "Status: Active; Status: Dissolved"),
    VALID.replace("LLC", "Inc"),
])
def test_ambiguous_or_mismatched_record_cannot_pass(quote):
    result = prequalify_vendor(_request(quote))
    criterion, = result.criteria
    assert result.status == criterion.status == "needs_data"
    assert criterion.confidence == 0
    assert criterion.evidence[0].quote == quote


def test_matching_original_bytes_do_not_make_wrong_branch_the_right_entity():
    result = prequalify_vendor(_request(VALID.replace(ID, ID + "-BRANCH"), original=True))
    criterion, = result.criteria
    assert result.original_document_checks == "complete"
    assert criterion.provenance == "original_bytes_checked"
    assert result.status == criterion.status == "needs_data"
    assert result.document_signatures[0].issuer_status == "not_independently_vetted"


@pytest.mark.parametrize(("status", "expected"), [("active", "pass"), ("inactive", "fail"), ("unknown", "needs_data")])
def test_exact_labelled_fields_are_screened_without_confirming_issuer(status, expected):
    quote = f"{ENTITY}; Registration no. {ID}; Jurisdiction: Washington; Status: {status}"
    result = prequalify_vendor(_request(quote, status=status))
    assert result.status == expected
    assert result.source_verification == "buyer_excerpts_only"
