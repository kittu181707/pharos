from decimal import Decimal

import pytest

from pharos.bids import BidLevelRequest, level_bids
from pharos.vendors import PrequalificationRequest, prequalify_vendor


def evidence(document, quote):
    return {"document": document, "page": 1, "quote": quote}


def bid_request():
    basis = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}
    bids = []
    for vendor, equipment in (("Juniper Machinery", 12_700), ("Hemlock Drives", 14_200)):
        total = equipment + 800
        bids.append({
            "vendor": vendor, "currency": "USD", "quoted_subtotal": total,
            "subtotal_evidence": evidence(vendor, f"Subtotal: USD {total}"),
            "valid_through": "2028-02-20", "validity_evidence": evidence(vendor, "Valid through 2028-02-20"),
            "lines": [
                {"id": "motor", "status": "included", "quantity": 1, "unit": "ea",
                 "extended_price": equipment, "evidence": evidence(vendor, f"Fan motor | 1 | ea | {equipment}")},
                {"id": "delivery", "status": "included", "quantity": 1, "unit": "lot",
                 "extended_price": 800, "evidence": evidence(vendor, "Shipping and rigging | 1 | lot | 800")},
            ],
            "terms": {"basis": basis.copy(),
                      "basis_evidence": evidence(vendor, "Prices include shipping and exclude use tax."),
                      "pricing": "firm", "pricing_evidence": evidence(vendor, "Firm pricing.")},
        })
    return {
        "decision_as_of": "2028-01-10", "currency": "USD", "required_basis": basis,
        "requirements": [
            {"id": "motor", "item": "Fan motor", "quantity": 1, "unit": "ea",
             "evidence": evidence("buyer", "motor | Fan motor | Quantity 1 ea")},
            {"id": "delivery", "item": "Shipping and rigging", "quantity": 1, "unit": "lot",
             "evidence": evidence("buyer", "delivery | Shipping and rigging | Quantity 1 lot")},
        ],
        "bids": bids,
    }


@pytest.mark.parametrize("clause", [
    "Prices include shipping and rigging, but exclude use tax.",
    "Prices exclude use tax but include shipping and rigging.",
])
def test_mixed_basis_terms_keep_clean_bids_awardable(clause):
    request = bid_request()
    for bid in request["bids"]:
        bid["terms"]["basis_evidence"]["quote"] = clause
    result = level_bids(BidLevelRequest.model_validate(request))
    assert result.award.decision == "award"
    assert result.award.recommended_vendor == "Juniper Machinery"
    assert all(r.awardable for r in result.award.ranking)
    assert not any(f.category == "hidden_exclusion" for f in result.award.findings)
    assert any("sign off" in reason for reason in result.needs_human)


def test_true_exclusion_still_holds_with_quoted_gap():
    request = bid_request()
    clause = "Prices include shipping but exclude rigging and use tax."
    request["bids"][0]["terms"]["basis_evidence"]["quote"] = clause
    result = level_bids(BidLevelRequest.model_validate(request))
    award = result.award
    assert award.decision == "no_award_until_resolved"
    assert award.recommended_vendor is None
    assert result.decision_as_of.isoformat() == "2028-01-10"
    assert award.quoted_subtotal_gap == Decimal("1500")
    assert award.quoted_subtotal_gap_pct == Decimal("10.0")
    assert award.quoted_subtotal_gap_pct_of_low == Decimal("11.1")
    finding = next(f for f in award.findings if f.category == "hidden_exclusion" and f.blocking)
    assert finding.item_id == "delivery"
    assert finding.evidence[0].quote == clause


@pytest.mark.parametrize(("buyer_label", "accept", "decision", "cost"), [
    ("Optional: Vibration monitor", False, "award", Decimal("13500")),
    ("Optional: Vibration monitor", True, "award", Decimal("13900")),
    ("Vibration monitor", False, "no_award_until_resolved", None),
])
def test_only_buyer_labeled_alternates_are_optional(buyer_label, accept, decision, cost):
    request = bid_request()
    request["requirements"].append({
        "id": "monitor", "item": buyer_label, "quantity": 1, "unit": "ea",
        "evidence": evidence("buyer", f"monitor | {buyer_label} | Quantity 1 ea"),
    })
    for bid in request["bids"]:
        bid["lines"].append({
            "id": "monitor", "status": "alternate", "extended_price": 400,
            "evidence": evidence(bid["vendor"], "Alternate monitor, extended price USD 400"),
        })
    if accept:
        request["alternates"] = [{"item_id": "monitor", "accepted": True}]
    award = level_bids(BidLevelRequest.model_validate(request)).award
    assert award.decision == decision
    assert award.ranking[0].leveled_cost == cost


VENDOR = "Silver Birch Mechanical Ltd"
ISSUER = "Cedar Mutual Assurance"
POLICY = "CM-4817"
EXPIRES = "2029-01-19"


def license_evidence(jurisdiction):
    return evidence("trade-license", f"Contractor license\nLicense number: TC-7184\nLicensee: {VENDOR}\n"
                    f"Jurisdiction: {jurisdiction}\nExpiration date: 2029-09-07")


def packet_request():
    return {
        "packet": {
            "legal_name": VENDOR, "packet_source": "Supplier qualification packet", "as_of": "2028-06-14",
            "legal": {"legal_name": VENDOR, "registration_id": "F-783041", "jurisdiction": "Oregon",
                      "status": "active", "evidence": evidence(
                          "state-filing", f"Registry record\nCompany name: {VENDOR}\nFiling number: F-783041\n"
                          "State of formation: Oregon\nStatus: In existence and active")},
            "licenses": [{"number": "TC-7184", "jurisdiction": "OR", "expires_on": "2029-09-07",
                          "holder": VENDOR, "evidence": license_evidence("Oregon")}],
            "insurance": [{
                "coverage": "general_liability", "carrier": ISSUER, "holder": VENDOR, "policy_id": POLICY,
                "limit": 3_400_000, "limit_basis": "per_occurrence", "currency": "USD", "expires_on": EXPIRES,
                "evidence": evidence("policy", f"Liability certificate\nInsured: {VENDOR}\nInsurer: {ISSUER}\n"
                                     f"CGL policy {POLICY}; policy period: 2028-01-19 to {EXPIRES}\n"
                                     "Each occurrence: $3,400,000\nGeneral aggregate: $6,800,000"),
            }],
            "financial": {"annual_revenue": 27_200_000, "bonding_capacity": 9_700_000, "currency": "USD",
                          "fiscal_year": 2027, "evidence": evidence(
                              "financial-report", "Audited accounts FY 2027\nRevenue: $27,200,000\n"
                              "Surety bonding capacity: $9,700,000 single project")},
            "certifications": [{
                "name": "ISO 14001:2015", "certificate_id": "QN-762A", "holder": VENDOR, "expires_on": "2030-08-11",
                "evidence": evidence("certificate", f"ISO 14001:2015 ENVIRONMENTAL MANAGEMENT CERTIFICATE\n"
                                     f"Certificate number: QN-762A\nCertified organization: {VENDOR}\n"
                                     "Expiry date: 2030-08-11"),
            }],
            "litigation": {"disclosures": [], "evidence": evidence(
                "disclosure", "No pending claims against the firm above the reporting threshold.")},
        },
        "requirements": {
            "license_jurisdictions": ["Oregon"],
            "insurance": [{"coverage": "general_liability", "minimum_limit": 1_500_000,
                           "currency": "USD", "limit_basis": "per_occurrence"}],
            "min_annual_revenue": 20_000_000, "min_bonding_capacity": 8_000_000,
            "required_certifications": ["ISO 14001"], "require_litigation_disclosure": True,
        },
    }


@pytest.mark.parametrize(("notice", "expected"), [
    ("", "pass"),
    (f"Policy {POLICY} was cancelled effective 2028-04-20.", "fail"),
    (f"Policy {POLICY} was cancelled effective 2028-04-20. Replacement binder is pending.", "needs_data"),
    ("Current status is not known.", "needs_data"),
    (f"Notice of cancellation dated 2028-04-03 was rescinded; policy {POLICY} is not cancelled "
     f"and remains in force through {EXPIRES}.", "pass"),
])
def test_itemized_certificate_and_packet_require_bound_evidence(notice, expected):
    request = packet_request()
    source = request["packet"]["insurance"][0]["evidence"]
    if notice:
        source["quote"] += "\n" + notice
    result = prequalify_vendor(PrequalificationRequest.model_validate(request))
    insurance = next(c for c in result.criteria if c.key == "insurance:general_liability")
    assert result.status == insurance.status == expected
    assert insurance.evidence[0].quote == source["quote"]
    assert all(c.status == "pass" for c in result.criteria if c != insurance)
    assert result.needs_human
    if "binder" in notice:
        assert "Cure path stated" in insurance.finding


@pytest.mark.parametrize(("quote", "expected"), [
    (license_evidence("Idaho")["quote"], "fail"),
    ("License number: TC-7184", "needs_data"),
])
def test_other_jurisdiction_fails_when_license_excerpt_establishes_it(quote, expected):
    request = packet_request()
    record = request["packet"]["licenses"][0]
    record.update(jurisdiction="Idaho", evidence=evidence("trade-license", quote))
    result = prequalify_vendor(PrequalificationRequest.model_validate(request))
    assert result.status == expected
    assert next(c for c in result.criteria if c.key.startswith("license:")).evidence[0].quote == quote


def test_amount_only_insurance_excerpt_cannot_clear_policy_status():
    request = packet_request()
    request["packet"]["insurance"][0]["evidence"]["quote"] = "Each occurrence: $3,400,000"
    result = prequalify_vendor(PrequalificationRequest.model_validate(request))
    assert result.status == "needs_data"


def test_named_insured_in_source_overrides_conflicting_structured_holder():
    request = packet_request()
    packet = request["packet"]
    packet["documents"] = ["policy"]
    source = packet["insurance"][0]["evidence"]
    source["quote"] = source["quote"].replace(f"Insured: {VENDOR}", "Insured: Glass Heath Properties")
    result = prequalify_vendor(PrequalificationRequest.model_validate(request))
    assert result.status == "fail"
    insurance = next(c for c in result.criteria if c.key == "insurance:general_liability")
    assert insurance.evidence[0].quote == source["quote"]


def test_bonding_cannot_borrow_a_value_from_the_neighboring_revenue_line():
    request = packet_request()
    request["packet"]["financial"]["bonding_capacity"] = 27_200_000
    result = prequalify_vendor(PrequalificationRequest.model_validate(request))
    assert result.status == "needs_data"
    assert next(c for c in result.criteria if c.key == "financial:bonding").status == "needs_data"
