"""Regressions from the sealed independent-round3 blind evaluation (inputs here are written fresh, not the sealed files)."""
from __future__ import annotations

import pytest

from helpers import BASE_ALT, SCHEDULE, run
from pharos import extract as X
from pharos import ingest as I
from pharos import lead_time_phrases as L
from pharos.vendors import PrequalificationRequest, prequalify_vendor

ALT_NO_LEAD = BASE_ALT.replace("Lead time: 30 weeks ARO\n", "")


def _alt_field(line: str):
    doc = I.parse_bytes("alt.txt", (ALT_NO_LEAD + line + "\n").encode(), "alternate")
    fields = X.extract_document(doc)
    L.rescue_lead_time(doc, fields)
    return fields["lead_time_weeks"], fields["lead_time_start"]


@pytest.mark.parametrize("line,weeks,start,transit", [
    ("Delivery: On-site arrival 44 weeks after order release (includes 2 weeks transit).", 44, "order", True),
    ("Delivery: 40 weeks after PO, including 2 weeks transit.", 40, "order", True),
    ("On-site delivery 36 wks ARO", 36, "order", True),
    ("Delivery 26 weeks after receipt of order.", 26, "order", False),
    ("Delivery: 30 weeks from PO.", 30, "order", False),
    ("Delivery: 28 weeks after contract award.", 28, "order", False),
    ("Delivery: 24 weeks after approved drawings (includes 1 week transit).", 24, "approval", True),
])
def test_onsite_delivery_wording_is_read_with_its_start_event(line, weeks, start, transit):
    lt, st = _alt_field(line)
    assert lt.status == "documented" and lt.value == weeks
    assert st.status == "documented" and st.value == start
    assert bool((lt.detail or {}).get("includes_transit")) is transit
    assert line.split(" (")[0].split(",")[0][:12] in lt.evidence[0].quote


def test_range_uses_upper_bound_and_says_so():
    lt, _ = _alt_field("Delivery: On-site arrival 40-44 weeks after order release (includes 2 weeks transit).")
    assert lt.value == 44 and lt.detail["min"] == 40 and lt.detail["max"] == 44
    assert any("range" in n and "upper bound" in n for n in lt.notes)


def test_transit_only_duration_is_not_taken_as_delivery():
    doc = I.parse_bytes("alt.txt", (ALT_NO_LEAD + "Transit: 2 weeks by road.\n").encode(), "alternate")
    fields = X.extract_document(doc)
    assert L.rescue_lead_time(doc, fields) is False
    assert fields["lead_time_weeks"].status != "documented"


def test_primary_scanner_result_is_not_overridden():
    doc = I.parse_bytes("alt.txt", (ALT_NO_LEAD + "Lead time: 30 weeks ARO\nDelivery: 99 weeks after order release.\n").encode(), "alternate")
    fields = X.extract_document(doc)
    before = fields["lead_time_weeks"]
    L.rescue_lead_time(doc, fields)
    assert fields["lead_time_weeks"] is before


def test_decide_counts_onsite_arrival_once_even_when_schedule_gives_transit():
    alt = ALT_NO_LEAD + "Delivery: On-site arrival 44 weeks after order release (includes 2 weeks transit).\n"
    sched = {**SCHEDULE, "transit_weeks": 2}
    res, _ = run(alt=alt, schedule=sched)
    assert res.answer != "needs_data" or "lead time" not in res.headline.lower()
    arrival = res.model_dump(mode="json")["arrival"]
    assert arrival["onsite_week_range"] == [44, 44]
    assert arrival["start"] == "order"
    assert not any("could not be read" in q for q in res.readable_copy_requests)


# ---------------------------------------------------------------- vendor prequalification

def _packet(license_quote: str, expires: str = "2026-10-15", gl_quote: str | None = None, gl_limit: float = 5_000_000):
    name = "Meridian Switchgear Works LLC"
    doc = "packet.pdf"
    return {
        "packet": {
            "legal_name": name, "packet_source": doc, "as_of": "2026-12-01",
            "legal": {"legal_name": name, "registration_id": "TX-80419200", "jurisdiction": "Texas, US", "status": "active",
                      "evidence": {"document": doc, "page": 1, "quote": "Entity status: Active; Texas Secretary of State registration TX-80419200."}},
            "licenses": [{"number": "EL-88412", "jurisdiction": "Texas, US", "expires_on": expires, "holder": name,
                          "evidence": {"document": doc, "page": 2, "quote": license_quote}}],
            "insurance": [{"coverage": "general_liability", "carrier": "Horizon", "limit": gl_limit, "currency": "USD",
                           "expires_on": "2027-06-30", "holder": name,
                           "evidence": {"document": doc, "page": 3,
                                        "quote": gl_quote or f"Commercial General Liability limit USD {gl_limit:,.0f}; policy expires 2027-06-30."}}],
        },
        "requirements": {
            "license_jurisdictions": ["Texas, US"],
            "insurance": [{"coverage": "general_liability", "minimum_limit": 2_000_000, "currency": "USD"}],
            "require_litigation_disclosure": False,
        },
    }


def _criterion(result, key):
    return next(c for c in result.criteria if c.key == key)


def test_expired_license_fails_even_when_the_excerpt_does_not_name_the_holder():
    payload = _packet("Electrical Contractor License EL-88412, jurisdiction Texas, US, expires 2026-10-15.")
    result = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    assert _criterion(result, "license:Texas, US").status == "fail"
    assert _criterion(result, "insurance:general_liability").status == "needs_data"  # unrelated gap stays open
    assert result.status == "fail" and result.needs_human


def test_unexpired_license_without_holder_in_excerpt_still_needs_data():
    payload = _packet("Electrical Contractor License EL-88412, jurisdiction Texas, US, expires 2027-10-15.", "2027-10-15")
    result = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    assert _criterion(result, "license:Texas, US").status == "needs_data"
    assert result.status == "needs_data"


def test_expired_license_with_conflicting_dates_is_not_failed_on_a_guess():
    payload = _packet("Electrical Contractor License EL-88412, jurisdiction Texas, US, expires 2026-10-15.")
    second = dict(payload["packet"]["licenses"][0], expires_on="2027-10-15")
    second["evidence"] = dict(second["evidence"], quote="Electrical Contractor License EL-88412 renewed, expires 2027-10-15.")
    payload["packet"]["licenses"].append(second)
    result = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    assert _criterion(result, "license:Texas, US").status != "fail"


def test_insurance_shortfall_stated_in_the_excerpt_fails_without_holder_in_excerpt():
    payload = _packet("Licensed. Electrical Contractor License EL-88412 for Meridian Switchgear Works LLC, expires 2027-10-15.",
                      "2027-10-15", gl_quote="General Liability each occurrence USD 1,500,000 expiring 2027-05-01.", gl_limit=1_500_000)
    result = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    gl = _criterion(result, "insurance:general_liability")
    assert gl.status == "fail" and "below the required" in gl.finding
    assert result.status == "fail"


def test_omitted_mandatory_item_is_needs_data_by_default_and_fail_by_policy():
    payload = _packet("Electrical Contractor License EL-88412 for Meridian Switchgear Works LLC, expires 2027-10-15.", "2027-10-15")
    payload["requirements"]["insurance"].append({"coverage": "workers_compensation", "minimum_limit": 1_000_000, "currency": "USD"})
    default = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    assert _criterion(default, "insurance:workers_compensation").status == "needs_data"
    payload["requirements"]["missing_mandatory_item_policy"] = "fail"
    strict = prequalify_vendor(PrequalificationRequest.model_validate(payload))
    wc = _criterion(strict, "insurance:workers_compensation")
    assert wc.status == "fail" and "policy" in wc.finding
