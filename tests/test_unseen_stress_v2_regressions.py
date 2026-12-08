"""Regressions from the second unseen stress set: pre-qualification normalization, per-model catalogue records and
single-bid scope review. Inputs here are invented and differ from the frozen stress cases."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from pharos import core
from pharos.api import app
from pharos.bids import BidLevelRequest, level_bids
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store
from pharos.vendors import PrequalificationRequest, prequalify_vendor

AS_OF = "2026-09-15"
VENDOR = "Kestrel Bore Drilling LLC"


def _evidence(document, quote):
    return {"document": document, "page": 1, "quote": quote}


def _packet(*, jurisdiction="CO", legal_quote=None, licenses=(), insurance=(), litigation=None):
    packet = {
        "legal_name": VENDOR, "packet_source": "Buyer intake", "as_of": AS_OF,
        "legal": {
            "legal_name": VENDOR, "registration_id": "CO-55102", "jurisdiction": jurisdiction, "status": "active",
            "evidence": _evidence("sos.txt", legal_quote or f"{VENDOR} | Entity CO-55102 | Colorado | Good standing, active"),
        },
        "licenses": list(licenses), "insurance": list(insurance),
    }
    if litigation is not None:
        packet["litigation"] = litigation
    return packet


def _run(packet, **requirements):
    return prequalify_vendor(PrequalificationRequest.model_validate({"packet": packet, "requirements": requirements}))


def _criterion(result, key):
    return next(c for c in result.criteria if c.key == key)


LEGAL_OK = f"{VENDOR} | Entity CO-55102 | Colorado | Active"


def _insurance(coverage, quote, *, limit=1000000, expires="2027-05-31", holder=VENDOR):
    return {"coverage": coverage, "carrier": "Northgate Mutual", "limit": limit, "currency": "USD",
            "expires_on": expires, "holder": holder, "evidence": _evidence("coi.txt", quote)}


# ---- A. state names and postal codes -------------------------------------------------------------------------

def test_registration_in_state_name_matches_postal_code_jurisdiction():
    result = _run(_packet(legal_quote=LEGAL_OK), require_litigation_disclosure=False, insurance=[])
    assert _criterion(result, "legal").status == "pass"


def test_license_from_other_state_keeps_its_citation_and_never_passes():
    wrong = {"number": "UT-3391", "jurisdiction": "UT", "holder": VENDOR, "expires_on": "2027-03-01",
             "evidence": _evidence("lic.txt", f"Contractor license UT-3391 | Utah | {VENDOR} | Expires 2027-03-01.")}
    result = _run(_packet(legal_quote=LEGAL_OK, licenses=[wrong]), license_jurisdictions=["CO"])
    row = _criterion(result, "license:CO")
    assert row.status == "needs_data"
    assert [e.document for e in row.evidence] == ["lic.txt"]
    assert "UT-3391" in row.finding
    assert result.status == "needs_data"


def test_license_in_required_state_passes_with_name_or_code():
    right = {"number": "CO-9001", "jurisdiction": "Colorado", "holder": VENDOR, "expires_on": "2027-03-01",
             "evidence": _evidence("lic.txt", f"Contractor license CO-9001 | CO | Licensee: {VENDOR} | Expires 2027-03-01.")}
    result = _run(_packet(legal_quote=LEGAL_OK, licenses=[right]), license_jurisdictions=["CO"],
                  require_litigation_disclosure=False)
    assert _criterion(result, "license:CO").status == "pass"
    assert result.status == "pass"


def test_postal_code_alone_does_not_match_a_common_word():
    elsewhere = {"number": "WA-1", "jurisdiction": "WA", "holder": VENDOR, "expires_on": "2027-03-01",
                 "evidence": _evidence("lic.txt", f"License WA-1 | Washington, valid in OR by reciprocity? | {VENDOR} | Expires 2027-03-01.")}
    result = _run(_packet(legal_quote=LEGAL_OK, licenses=[elsewhere]), license_jurisdictions=["Oregon"],
                  require_litigation_disclosure=False)
    assert _criterion(result, "license:Oregon").status == "needs_data"


# ---- A. insurance abbreviations and disqualifiers ------------------------------------------------------------

@pytest.mark.parametrize(("code", "full", "quote"), [
    ("WC", "workers_compensation", f"{VENDOR} | WC-7710 | Northgate Mutual | USD 1,000,000 | expires 2027-05-31."),
    ("Auto", "auto", f"{VENDOR} | Auto liability AL-203 | Northgate Mutual | USD 1,000,000 | expires 2027-05-31."),
    ("CGL", "general_liability", f"{VENDOR} | CGL-88 | Northgate Mutual | USD 1,000,000 | expires 2027-05-31."),
])
def test_insurance_abbreviations_map_to_the_full_line(code, full, quote):
    packet = _packet(legal_quote=LEGAL_OK, insurance=[_insurance(code, quote)])
    result = _run(packet, insurance=[{"coverage": code, "minimum_limit": 500000, "currency": "USD"}],
                  require_litigation_disclosure=False)
    row = _criterion(result, f"insurance:{full}")
    assert row.status == "pass", row.finding


def test_expired_policy_fails_with_its_citation_even_without_a_limit_label():
    quote = f"{VENDOR} | GL-1 | Northgate Mutual | USD 2,000,000 | expired 2026-07-01."
    packet = _packet(legal_quote=LEGAL_OK, insurance=[_insurance("GL", quote, limit=2000000, expires="2026-07-01")])
    result = _run(packet, insurance=[{"coverage": "GL", "minimum_limit": 1000000, "currency": "USD"}],
                  require_litigation_disclosure=False)
    row = _criterion(result, "insurance:general_liability")
    assert row.status == "fail" and result.status == "fail"
    assert row.evidence[0].quote == quote


def test_certificate_for_a_different_insured_fails_even_if_current():
    quote = "Named insured Kestrel Bore Equipment Leasing LLC only. GL USD 3,000,000; expires 2027-08-01."
    packet = _packet(legal_quote=LEGAL_OK, insurance=[
        _insurance("general_liability", quote, limit=3000000, expires="2027-08-01",
                   holder="Kestrel Bore Equipment Leasing LLC")])
    result = _run(packet, insurance=[{"coverage": "general_liability", "minimum_limit": 1000000, "currency": "USD"}],
                  require_litigation_disclosure=False)
    row = _criterion(result, "insurance:general_liability")
    assert row.status == "fail"
    assert "Equipment Leasing" in row.finding and row.evidence[0].quote == quote


def test_valid_certificate_alongside_an_affiliate_certificate_still_passes():
    good = f"{VENDOR} | GL-2 | Northgate Mutual | USD 2,000,000 | expires 2027-05-31."
    other = "Named insured Kestrel Bore Equipment Leasing LLC only. GL USD 3,000,000; expires 2027-08-01."
    packet = _packet(legal_quote=LEGAL_OK, insurance=[
        _insurance("GL", other, limit=3000000, expires="2027-08-01", holder="Kestrel Bore Equipment Leasing LLC"),
        _insurance("GL", good, limit=2000000)])
    result = _run(packet, insurance=[{"coverage": "GL", "minimum_limit": 1000000, "currency": "USD"}],
                  require_litigation_disclosure=False)
    assert _criterion(result, "insurance:general_liability").status == "pass"


def test_two_different_amounts_without_labels_are_not_read_as_a_limit():
    quote = f"{VENDOR} | GL-3 | Northgate Mutual | USD 2,000,000 | USD 4,000,000 | expires 2027-05-31."
    packet = _packet(legal_quote=LEGAL_OK, insurance=[_insurance("GL", quote, limit=4000000)])
    result = _run(packet, insurance=[{"coverage": "GL", "minimum_limit": 1000000, "currency": "USD"}],
                  require_litigation_disclosure=False)
    assert _criterion(result, "insurance:general_liability").status == "needs_data"


# ---- A. litigation is required only when the policy says so ---------------------------------------------------

def test_litigation_not_listed_in_requirements_is_not_demanded():
    result = _run(_packet(legal_quote=LEGAL_OK), license_jurisdictions=[])
    assert all(c.key != "litigation" for c in result.criteria)


def test_litigation_explicitly_required_and_missing_is_a_data_request():
    result = _run(_packet(legal_quote=LEGAL_OK), require_litigation_disclosure=True)
    assert _criterion(result, "litigation").status == "needs_data"


def test_supplied_disclosure_is_flagged_even_when_not_requested():
    packet = _packet(legal_quote=LEGAL_OK, litigation={
        "disclosures": ["Open lien claim 25-LN-77 for USD 90,000."],
        "evidence": _evidence("lit.txt", "Open lien claim 25-LN-77 for USD 90,000.")})
    result = _run(packet, license_jurisdictions=[])
    assert _criterion(result, "litigation").status == "flag"
    assert result.status == "pass_with_flags"


# ---- B. per-model catalogue records ---------------------------------------------------------------------------

SPEC = "Manufacturer: Original Maker\nModel: OM-1\nRated capacity: minimum 750 kVA\n"


def _alternatives(library):
    docs = [DocumentInput(role="spec", text=SPEC, name="spec.txt"),
            DocumentInput(role="library", text=library, name="catalog.txt")]
    return core.find_alternatives(CaseInput(documents=docs), Store(":memory:"))


@pytest.mark.parametrize("separator", ["\n\n", "\f"])
def test_multi_model_catalogue_is_split_so_each_model_keeps_only_its_own_rating(separator):
    library = (f"Manufacturer: Tarn Electric\nModel: TE-300\nRated capacity: 750 kVA{separator}"
               "Manufacturer: Tarn Electric\nModel: TE-310\nRated capacity: 500 kVA")
    result = _alternatives(library)
    by_model = {c.model: c for c in result.candidates}
    assert set(by_model) == {"TE-300", "TE-310"}
    assert by_model["TE-300"].verdict == "supported"
    assert by_model["TE-310"].verdict == "falls_short"
    row = next(r for r in by_model["TE-310"].requirements if r.field == "rated_kva")
    assert row.submittal_value == 500
    assert all("750" not in e.quote for e in row.submittal_evidence)
    assert by_model["TE-310"].manufacturer == "Tarn Electric"


def test_single_model_datasheet_is_not_split():
    result = _alternatives("Manufacturer: Tarn Electric\nModel: TE-300\nRated capacity: 750 kVA\n")
    assert [c.model for c in result.candidates] == ["TE-300"]
    assert result.candidates[0].verdict == "supported"


# ---- C. a single bid gets scope and clause review -------------------------------------------------------------

def _bid(vendor="Orrin Fabrication", *, price=48000, clauses=(), line_quote=None, status="included", item_id="skid"):
    document = "bid.txt"
    line_quote = line_quote or f"Pump skid, USD {price:,.0f}."
    return {
        "vendor": vendor, "currency": "USD", "quoted_subtotal": price,
        "subtotal_evidence": {"document": document, "page": 1, "quote": f"Base bid subtotal USD {price:,.2f}."},
        "valid_through": "2026-10-30",
        "validity_evidence": {"document": document, "page": 1, "quote": "Valid through October 30, 2026."},
        "lines": [{"id": item_id, "status": status, "quantity": 1, "unit": "each", "extended_price": price if status == "included" else 0,
                   "unit_price": None, "evidence": {"document": document, "page": 1, "quote": line_quote}}],
        "clauses": [{"document": document, "page": 2, "quote": text} for text in clauses],
    }


def _levelled(bids, requirement="Supply one pump skid.", item_id="skid", item="pump skid", **extra):
    return level_bids(BidLevelRequest.model_validate({
        "requirements": [{"id": item_id, "item": item, "quantity": 1, "unit": "each",
                          "evidence": {"document": "rfq.txt", "page": 1, "quote": requirement}}],
        "bids": bids, "decision_as_of": "2026-09-15", "currency": "USD", **extra}))


def test_single_clean_bid_is_reviewed_without_any_price_ranking_claim():
    result = _levelled([_bid()])
    award = result.award
    assert award.decision == "noncompetitive_review" and award.needs_human
    assert award.runner_up is None and award.cost_gap is None
    text = " ".join([award.headline, *(reason.text for reason in award.reasons), *award.needs_human_reasons])
    assert "lowest" not in text.casefold().replace("no price ranking or lowest-price claim", "")
    assert any("one bid" in reason.casefold() for reason in award.needs_human_reasons)


def test_single_bid_with_hidden_exclusion_is_held_with_the_clause_cited():
    clause = "Price excludes commissioning of the pump skid."
    result = _levelled([_bid(clauses=[clause], item_id="startup")], item_id="startup", item="startup and commissioning",
                       requirement="Include commissioning of the pump skid in the base price.")
    assert result.award.decision == "no_award_until_resolved"
    assert any(e.quote == clause for f in result.award.findings for e in f.evidence)


def test_single_bid_escalation_against_a_firm_price_requirement_is_held():
    clause = "Steel escalation applies at shipment, uncapped."
    result = _levelled([_bid(clauses=[clause])], requirement="Price must be firm through delivery.")
    assert result.award.decision == "no_award_until_resolved"
    assert any(f.category == "escalation" and f.blocking for f in result.award.findings)


def test_single_bid_with_excluded_scope_is_not_rescued_by_a_budget_allowance():
    allowance = {"item_id": "skid", "amount": 9000,
                 "evidence": {"document": "budget.txt", "page": 1, "quote": "Budget allowance only for skid: USD 9,000."}}
    result = _levelled([_bid(price=0, status="excluded", line_quote="Pump skid excluded from this offer.")],
                       allowances=[allowance])
    assert result.award.decision == "no_award_until_resolved"
    assert result.award.ranking[0].scope[0].plug_amount == 9000


def test_two_bids_still_rank_and_award_normally():
    result = _levelled([_bid("Orrin Fabrication", price=48000), _bid("Pellam Skids", price=51500)])
    assert result.award.decision == "award"
    assert result.award.recommended_vendor == "Orrin Fabrication"
    assert result.award.cost_gap == 3500


def test_escalation_inside_a_buyer_allowed_formula_does_not_block_when_price_need_not_be_firm():
    clause = "Index-linked adjustment per PPI formula, capped at 3 percent."
    result = _levelled([_bid("Orrin Fabrication", clauses=[clause]), _bid("Pellam Skids", price=51500)],
                       requirement="Supply one pump skid.")
    assert result.award.decision == "award"


def test_api_accepts_a_single_bid():
    payload = BidLevelRequest.model_validate({
        "requirements": [{"id": "skid", "item": "pump skid", "quantity": 1, "unit": "each",
                          "evidence": {"document": "rfq.txt", "page": 1, "quote": "Supply one pump skid."}}],
        "bids": [_bid()], "decision_as_of": date(2026, 9, 15), "currency": "USD"}).model_dump(mode="json")
    response = TestClient(app).post("/api/tools/level-bids", json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["award"]["decision"] == "noncompetitive_review"
    assert TestClient(app).post("/api/tools/level-bids", json={**payload, "bids": []}).status_code == 422
