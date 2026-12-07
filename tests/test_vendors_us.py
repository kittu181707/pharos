from datetime import date
import json

import pytest
from pydantic import ValidationError

from pharos.vendor_us import find_us_award_leads
from pharos.vendors import VendorDiscoveryRequest, discover_vendors


APRIL = date(2026, 4, 1)
MAY = date(2026, 5, 1)


def award(ref, *, psc="5950", state="CT", started="2026-04-17"):
    return {
        "Award ID": ref, "generated_internal_id": f"CONT_AWD_{ref}_9700_-NONE-_-NONE-",
        "Recipient Name": f"Fixture {ref} Ltd", "Recipient UEI": "000000000000",
        "Description": "Order for power transformers", "Start Date": started,
        "Place of Performance State Code": state, "Place of Performance Country Code": "USA",
        "Awarding Agency": "Fixture agency", "PSC": {"code": psc, "description": "COILS AND TRANSFORMERS"},
    }


def response(rows):
    return json.dumps({"spending_level": "awards", "results": rows, "page_metadata": {"hasNext": True}}).encode()


def test_us_search_requires_explicit_publisher_psc_and_exact_dated_prime_awards():
    def fetch(payload):
        assert set(payload["filters"]) == {"time_period", "award_type_codes", "psc_codes"}
        assert payload["filters"]["psc_codes"] == ["5950"]
        assert payload["filters"]["award_type_codes"] == ["A", "B", "C", "D"]
        assert payload["subawards"] is False and payload["page"] == 1
        return response([
            award("YES"), award("YES"), award("BADPSC", psc="5940"),
            award("TOOLD", started="2026-03-01"), award("BADSTATE", state="NY"),
            {**award("FAKEURL"), "generated_internal_id": "https://malicious.example/"},
        ])

    r = find_us_award_leads("5950", APRIL, MAY, 15, "CT", fetch=fetch)
    lead, = r["leads"]
    assert r["source_status"] == "queried" and r["more_pages"]
    assert r["withheld_count"] == 5 and len(r["source_sha256"]) == 64
    assert lead["availability"] == "unknown" and lead["current_capacity"] == "unknown"
    assert lead["reported_performance_state"] == "CT"
    assert lead["evidence"]["psc_code"] == "5950"
    assert lead["evidence"]["source_url"] == "https://www.usaspending.gov/award/CONT_AWD_YES_9700_-NONE-_-NONE-"


def test_us_source_integrates_without_promoting_awards_to_verified_suppliers(monkeypatch):
    seen = []
    def fetch(payload):
        seen.append(payload)
        return response([award("YES")])
    monkeypatch.setattr("pharos.vendor_us._fetch", fetch)
    request = VendorDiscoveryRequest(
        category="Confidential buyer project label", location="Seattle",
        public_us_awards={"psc_code": "5950", "from_date": APRIL, "to_date": MAY},
    )
    r = discover_vendors(request)
    assert r.status == "needs_data" and r.candidates == []
    assert r.public_award_search is None and len(r.public_us_award_search.leads) == 1
    assert "Confidential buyer project label" not in json.dumps(seen)
    assert "Seattle" not in json.dumps(seen)

    def unavailable(_):
        raise TimeoutError
    monkeypatch.setattr("pharos.vendor_us._fetch", unavailable)
    out = discover_vendors(request)
    assert out.public_us_award_search.source_status == "unavailable"
    assert out.public_us_award_search.leads == []


def test_us_model_rejects_as_of_leakage_invalid_code_and_excessive_lookback():
    kwargs = {
        "category": "Transformers",
        "public_us_awards": {"psc_code": "5950", "from_date": APRIL, "to_date": MAY},
    }
    with pytest.raises(ValidationError, match="as_of"):
        VendorDiscoveryRequest(**kwargs, as_of=APRIL)
    for changes in ({"psc_code": "'5950'"}, {"performance_state": "Connecticut"},
                    {"from_date": date(1900, 1, 1), "to_date": date(1900, 1, 3)}):
        with pytest.raises(ValidationError):
            VendorDiscoveryRequest(**{**kwargs, "public_us_awards": {**kwargs["public_us_awards"], **changes}})
