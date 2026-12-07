from __future__ import annotations

import base64
from datetime import date
import hashlib
import io
import json
from urllib.parse import parse_qs, urlsplit

from pharos.vendor_public import find_uk_award_leads
from pharos.vendor_sanctions import _extract, check_uk_sanctions
from pharos.vendors import VendorDiscoveryRequest, VendorOriginalDocument, discover_vendors, prequalify_vendor
from test_vendors import discovery_request, prequal_request


def sample_awards():
    return {"links": {"next": "private or untrusted; never followed"}, "releases": [{
        "id": "170001-2026", "date": "2026-12-06T10:00:00Z",
        "tender": {"title": "Switchgear and consultancy", "lots": [
            {"id": "a", "title": "Medium-voltage switchgear"},
            {"id": "b", "title": "Environmental consultancy"},
        ]},
        "parties": [
            {"id": "X", "roles": ["supplier"], "address": {"countryName": "United Kingdom", "locality": "Glasgow"},
             "contactPoint": {"name": "private person's name", "email": "private@example.invalid"}},
            {"id": "Y", "roles": ["supplier"], "address": {"countryName": "United Kingdom"}},
        ],
        "awards": [
            {"id": "AW1", "status": "active", "relatedLots": ["a"], "suppliers": [{"id": "X", "name": "Fixture A Ltd"}]},
            {"id": "AW2", "status": "active", "relatedLots": ["b"], "suppliers": [{"id": "Y", "name": "Fixture B Ltd"}]},
            {"id": "AW3", "status": "pending", "relatedLots": ["a"], "suppliers": [{"id": "Y", "name": "Fixture B Ltd"}]},
        ],
    }]}


def test_public_discovery_sends_only_dates_and_limits_and_keeps_awards_separate(monkeypatch):
    def fetch(url):
        assert urlsplit(url).hostname == "www.find-tender.service.gov.uk"
        assert set(parse_qs(urlsplit(url).query)) == {"stages", "limit", "updatedFrom", "updatedTo"}
        return json.dumps(sample_awards()).encode()

    begin, end = date(2026, 12, 1), date(2026, 12, 7)
    report = find_uk_award_leads("switchgear", begin, end, 5, fetch=fetch)
    result, = report["leads"]
    assert result["display_name"] == "Fixture A Ltd" and result["current_availability"] == "unknown"
    assert result["evidence"]["related_lots"] == ["a"] and len(report["source_sha256"]) == 64
    assert report["more_pages"] and "private" not in json.dumps(report)
    monkeypatch.setattr("pharos.vendor_public._fetch", fetch)
    request = VendorDiscoveryRequest(category="switchgear", location="UK",
                                     public_uk_awards={"from_date": begin, "to_date": end})
    discovery = discover_vendors(request)
    assert discovery.public_award_search.leads and discovery.candidates == []
    assert discovery.status == "needs_data"
    assert discovery.source_verification == "buyer_registry_and_public_award_leads"


def test_registry_rejects_stale_and_duplicate_supplier_records():
    req = discovery_request()
    req.as_of = date(2026, 12, 7)
    req.max_registry_age_days = 30
    main = req.registry[0]
    duplicate = main.model_copy(deep=True, update={"legal_name": "Northline Power Systems LLC"})
    req.registry.append(duplicate)
    out = discover_vendors(req)
    assert [row.legal_name for row in out.candidates] == [main.legal_name]
    assert any("Duplicate" in row.reason for row in out.excluded)
    req.max_registry_age_days = 2
    out = discover_vendors(req)
    assert not out.candidates and any("older" in row.reason for row in out.excluded)


def test_prequalification_verifies_exact_original_bytes_and_page():
    req = prequal_request()
    evidence = req.packet.legal.evidence
    original = evidence.quote.encode()
    req.require_original_documents = True
    req.original_documents = [
        VendorOriginalDocument(document=evidence.document, content_base64=base64.b64encode(original).decode())
    ]
    evidence = req.packet.legal.evidence
    evidence.sha256 = hashlib.sha256(original).hexdigest()
    evidence.page = 1
    evidence.row = None
    result = prequalify_vendor(req)
    legal = next(row for row in result.criteria if row.key == "legal")
    assert legal.status == "pass" and legal.provenance == "original_bytes_checked"
    assert result.source_verification == "buyer_document_bytes_checked"
    evidence.sha256 = "0" * 64
    result = prequalify_vendor(req)
    legal = next(row for row in result.criteria if row.key == "legal")
    assert legal.status == "needs_data" and legal.provenance == "original_missing_or_mismatched"


def test_official_sanctions_requires_requested_list_date_and_flags_name_only():
    body = (
        "Report Date: 07-Dec-2026\n"
        "Unique ID,Designation Type,Name 6,Name 1,Name 2,Name 3,Name 4,Name 5\n"
        "TEST01,Entity,Example Power Limited,,,,,\n"
        "TEST01,Entity,Alternate Power Name,,,,,\n"
        "TEST02,Individual,Example Person,,,,,\n"
    )
    published, indexed = _extract(io.StringIO(body))
    def reader(_):
        return published, hashlib.sha256(body.encode()).hexdigest(), indexed
    assert check_uk_sanctions("Alternate Power Name", published, read=reader)["designation_ids"] == ["TEST01"]
    assert check_uk_sanctions("Example Person", published, read=reader)["status"] == "no_name_match"
    assert check_uk_sanctions("Example Power Limited", date(2026, 12, 6), read=reader)["status"] == "unavailable"
