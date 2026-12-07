from datetime import date
import json

from pharos.vendors import VendorDiscoveryRequest, discover_vendors
from test_vendors_us import award, response


def _row(notice_no, party_ids):
    notice = f"{notice_no:06}-2026"
    parties, suppliers = [], []
    for party_id, name, scheme, identifier in party_ids:
        parties.append({"id": party_id, "roles": ["supplier"], "identifier": {
            "scheme": scheme, "id": identifier, "legalName": name + " (legal label)",
        }})
        suppliers.append({"id": party_id, "name": name})
    return {
        "id": notice, "date": "2026-04-01T10:00:00Z", "tender": {"title": "Switchgear supply"},
        "parties": parties, "awards": [{"id": "same-local-id", "status": "active", "suppliers": suppliers}],
    }


def test_identifiers_not_names_or_local_party_ids_define_uk_award_groups(monkeypatch):
    body = {"releases": [
        _row(1000, [("X", "Grid Parts", "GB-COH", "00000012"),
                    ("Y", "Grid Parts Trading", "GB-COH", "00000012"),
                    ("Z", "Grid Parts", "GB-COH", "00000034")]),
        _row(2000, [("X", "Other Name", "GB-COH", "00000012"),
                    ("W", "Grid Parts", "OTHER", "00000012")]),
        _row(3000, [("X", "Grid Parts", "GB-COH", "12"), ("W", "Zero", "GB-COH", "00000000")]),
    ]}
    monkeypatch.setattr("pharos.vendor_public._fetch", lambda _: json.dumps(body).encode())
    result = discover_vendors(VendorDiscoveryRequest(
        category="switchgear", public_uk_awards={"from_date": date(2026, 4, 1), "to_date": date(2026, 4, 2)},
    ))
    source = result.public_award_search
    report = source.award_identity
    assert not result.candidates and len(source.leads) == 7
    assert report.leads_without_supported_identifier == 3
    assert report.identified_award_entity_pairs == 3
    assert report.highest_share_of_identified_pairs == 2 / 3
    first, second = report.groups
    assert first.publisher_identifier == "00000012" and second.publisher_identifier == "00000034"
    assert first.distinct_award_count == 2 and second.distinct_award_count == 1
    assert first.reported_names == ["Grid Parts", "Grid Parts Trading", "Other Name"]
    assert second.reported_names == ["Grid Parts"]
    assert len(first.evidence) == 3 and len(first.reported_legal_names) == 3
    assert {citation.notice_id for citation in first.evidence} == {"001000-2026", "002000-2026"}


def test_us_award_report_treats_missing_invalid_and_placeholder_ids_as_unresolved(monkeypatch):
    rows = [
        {**award("FIRST"), "Recipient Name": "Grid Parts", "Recipient UEI": "12ABCD3456EF"},
        {**award("SECOND"), "Recipient Name": "Different Label", "Recipient UEI": "12ABCD3456EF"},
        {**award("THIRD"), "Recipient Name": "Grid Parts", "Recipient UEI": "99ABCD3456EF"},
        {**award("FOURTH"), "Recipient Name": "Grid Parts", "Recipient UEI": None},
        {**award("FIFTH"), "Recipient Name": "Grid Parts", "Recipient UEI": "abbrev"},
        {**award("SIXTH"), "Recipient Name": "Grid Parts", "Recipient UEI": "000000000000"},
        {**award("FIRST"), "Recipient Name": "Grid Parts", "Recipient UEI": "12ABCD3456EF"},
    ]
    monkeypatch.setattr("pharos.vendor_us._fetch", lambda _: response(rows))
    result = discover_vendors(VendorDiscoveryRequest(
        category="transformer", public_us_awards={
            "psc_code": "5950", "from_date": date(2026, 4, 1), "to_date": date(2026, 5, 1),
        },
    ))
    report = result.public_us_award_search.award_identity
    assert report.returned_lead_count == 6 and report.leads_without_supported_identifier == 3
    assert report.identified_award_entity_pairs == 3 and report.distinct_publisher_identifiers == 2
    assert report.highest_award_count_for_one_identifier == 2
    assert report.highest_share_of_identified_pairs == 2 / 3
    assert report.groups[0].reported_names == ["Different Label", "Grid Parts"]
    assert report.groups[0].evidence[0].source_url.startswith("https://www.usaspending.gov/award/")


def test_no_stable_identifier_yields_no_concentration_share(monkeypatch):
    monkeypatch.setattr("pharos.vendor_us._fetch", lambda _: response([award("NOID")]))
    result = discover_vendors(VendorDiscoveryRequest(
        category="transformer", public_us_awards={
            "psc_code": "5950", "from_date": date(2026, 4, 1), "to_date": date(2026, 5, 1),
        },
    ))
    report = result.public_us_award_search.award_identity
    assert report.leads_without_supported_identifier == 1
    assert report.groups == [] and report.highest_share_of_identified_pairs is None


def test_uk_missing_award_key_does_not_inflate_concentration(monkeypatch):
    release = _row(1000, [("X", "Known Recipient", "GB-COH", "12000000")])
    release["awards"][0].pop("id")
    monkeypatch.setattr("pharos.vendor_public._fetch", lambda _: json.dumps({"releases": [release]}).encode())
    result = discover_vendors(VendorDiscoveryRequest(
        category="switchgear", public_uk_awards={"from_date": date(2026, 4, 1), "to_date": date(2026, 4, 2)},
    ))
    report = result.public_award_search.award_identity
    assert report.leads_without_award_key == 1
    assert report.distinct_publisher_identifiers == 1 and report.groups[0].distinct_award_count == 0
    assert report.highest_share_of_identified_pairs is None
