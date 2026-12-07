import asyncio
import base64
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from pharos.api import app
from pharos.public_catalog import discover
from pharos.vendors import PrequalificationRequirements, VendorOriginalDocument
from test_mcp_authenticated_http import protected_endpoint  # noqa: F401
from test_mcp_handoff_matrix import _wire
from test_vendors import prequal_request
from test_vendors_public import sample_awards

DOCS = [
    {"role": "spec", "name": "spec.txt", "text": "Transformer\nRated power (ONAN): not less than 1,500 kVA"},
    {"role": "alternate", "name": "offer.txt", "text": "Transformer\nRated power (ONAN): 1,250 kVA"},
    {"role": "library", "name": "library.txt", "text":
     "Transformer\nRated power (ONAN): 1,800 kVA\nModel: FIXTURE-1800\nManufacturer: Fixture Works"},
]
CANCELLED = "Policy GL-4398 · Status: Cancelled"


def _insurance_input(other, *, same_document=True):
    request = prequal_request()
    request.requirements = PrequalificationRequirements(
        insurance=request.requirements.insurance[:1], require_litigation_disclosure=False,
    )
    request.require_original_documents = same_document
    insurance = request.packet.insurance[0]
    insurance.evidence.quote = "Policy GL-4398 · " + insurance.evidence.quote
    if not same_document:
        counter = insurance.model_copy(deep=True)
        counter.evidence.document = "Policy status notice"
        counter.evidence.quote = other
        request.packet.insurance.append(counter)
    else:
        for evidence, suffix in [(request.packet.legal.evidence, ""), (insurance.evidence, "\f" + other + "\nInsurance policy status notes for the project records")]:
            original = (evidence.quote + suffix).encode()
            evidence.sha256, evidence.row = hashlib.sha256(original).hexdigest(), 1
            request.original_documents.append(VendorOriginalDocument(
                document=evidence.document, content_base64=base64.b64encode(original).decode(),
            ))
    return request.model_dump(mode="json")


def _assert_cancelled(body, *, original=True):
    # A cancelled policy must never pass. Depending on the path it holds for data or fails outright.
    assert body["status"] in ("needs_data", "fail")
    insurance = next(row for row in body["criteria"] if row["key"] == "insurance:general_liability")
    assert insurance["status"] in ("needs_data", "fail")
    if insurance["status"] == "needs_data":
        assert insurance["confidence"] == 0 and "exact" in insurance["finding"]
    else:
        assert "cancel" in insurance["finding"].lower()
        assert any(row["quote"] == CANCELLED for row in insurance["evidence"])
        return
    anchor, cancellation = insurance["evidence"]
    assert cancellation["quote"] == CANCELLED
    if original:
        assert insurance["provenance"] == "original_bytes_checked"
        assert cancellation["sha256"] == anchor["sha256"] and (cancellation["page"], cancellation["row"]) == (2, 1)


@pytest.mark.parametrize("other,expected", [
    (CANCELLED, "needs_data"),
    ("Policy GL-4398 · Expires 2026-11-01", "needs_data"),
    ("Policy GL-4398-B · Status: Cancelled", "pass"),
    ("Policy GL-4398 is not cancelled", "pass"),
    ("Policy GL-4398 · General liability · Policy GL-8888 · Status: Cancelled", "pass"),
])
def test_numbered_insurance_counterevidence_via_public_rest(other, expected):
    with TestClient(app) as client:
        response = client.post("/api/tools/prequalify-vendor", json=_insurance_input(other))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == expected
    if other == CANCELLED:
        _assert_cancelled(response.json())


def test_cancelled_policy_excerpt_cannot_be_outvoted_by_expiry():
    with TestClient(app) as client:
        response = client.post("/api/tools/prequalify-vendor", json=_insurance_input(CANCELLED, same_document=False))
    assert response.status_code == 200, response.text
    _assert_cancelled(response.json(), original=False)


def _assert_product(result):
    match, = result["candidates"]
    assert match["model"] == "FIXTURE-1800" and match["library_document"] == "library.txt"
    assert match["verdict"] == "supported"
    requirement, = match["requirements"]
    quote, = requirement["submittal_evidence"]
    assert quote["quote"] == "Rated power (ONAN): 1,800 kVA"
    assert quote["page"] == 1 and quote["sha256"] == hashlib.sha256(DOCS[-1]["text"].encode()).hexdigest()
    assert any("only the library supplied" in item for item in result["limitations"])


def _catalogue_fixture():
    record = {"@type": "Product", "sku": "FIXTURE-1800", "name": "Dry type Transformer",
              "brand": {"name": "Fixture Works"}}
    frame = ('<script type="application/ld+json">' + json.dumps(record) + "</script>").encode()
    report = discover("transformer", start_model="FIXTURE-1800", fetch=lambda url: (url, frame))
    listing, = report["products"]
    assert listing["availability"] == "unknown" and listing["engineering_status"] == "not_evaluated"
    assert listing["source_sha256"] == hashlib.sha256(frame).hexdigest()
    model_line = f'Model: {listing["model"]}'
    assert model_line in DOCS[-1]["text"]  # a catalogue listing is not a substitute for this exact-model datasheet
    return DOCS


def test_product_library_and_public_vendor_source_via_rest(monkeypatch):
    body = json.dumps(sample_awards()).encode()

    def fetch(url):
        assert url.startswith("https://www.find-tender.service.gov.uk/")
        return body

    monkeypatch.setattr("pharos.vendor_public._fetch", fetch)
    with TestClient(app) as client:
        result = client.post("/api/tools/find-alternatives", json={"documents": _catalogue_fixture()})
        assert result.status_code == 200, result.text
        _assert_product(result.json())
        awards = client.post("/api/tools/discover-vendors", json={
            "category": "switchgear", "location": "UK",
            "public_uk_awards": {"from_date": "2026-12-01", "to_date": "2026-12-07"},
        })
    assert awards.status_code == 200, awards.text
    result = awards.json()
    assert result["status"] == "needs_data" and result["candidates"] == []
    search = result["public_award_search"]
    lead, = search["leads"]
    assert lead["display_name"] == "Fixture A Ltd" and lead["current_availability"] == "unknown"
    assert lead["evidence"]["related_lots"] == ["a"]
    assert search["source_sha256"] == hashlib.sha256(body).hexdigest()


def test_product_and_prequal_evidence_over_authenticated_mcp(protected_endpoint):  # noqa: F811
    async def run():
        async with _wire(protected_endpoint) as (call, calls):
            _assert_product(await call("find_alternatives", {"documents": _catalogue_fixture()}))
            body = await call("prequalify_vendor", _insurance_input(CANCELLED))
            _assert_cancelled(body)
            assert calls == ["find_alternatives", "prequalify_vendor"]

    asyncio.run(run())
