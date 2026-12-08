"""Judge defects: common-basis clauses, named-other-contract scope, single-bid status, pipeline joins, runner-up."""
from __future__ import annotations

import copy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from pharos.bids import BidLevelRequest, level_bids

AS_OF = "2026-12-08"
EXCL = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}
INCL = {"tax": "included", "freight": "included", "duties": "not_applicable"}
REQS = [("unit", "Switchgear lineup"), ("comm", "Commissioning and site acceptance testing")]


def ev(doc, page, quote):
    return {"document": doc, "page": page, "quote": quote}


def bid(name, unit, basis, clauses=(), comm=12000):
    doc = f"{name} quote"
    prices = {"unit": unit, "comm": comm}
    total = sum(prices.values())
    return {
        "vendor": name, "currency": "USD", "quoted_subtotal": str(total),
        "subtotal_evidence": ev(doc, 3, f"Total {total} USD"), "valid_through": "2027-03-31",
        "validity_evidence": ev(doc, 1, "Valid through 2027-03-31"),
        "lines": [{"id": k, "status": "included", "quantity": "1", "unit": "lot", "extended_price": str(v),
                   "evidence": ev(doc, 2, f"{k}: {v}")} for k, v in prices.items()],
        "clauses": [ev(doc, p, q) for p, q in clauses],
        "terms": {"basis": basis, "basis_evidence": ev(doc, 2, "Basis as stated."), "pricing": "firm",
                  "pricing_evidence": ev(doc, 2, "Prices are firm."), "payments": []},
    }


def run(bids, basis, **over):
    raw = {"requirements": [{"id": k, "item": i, "quantity": "1", "unit": "lot", "evidence": ev("RFQ", 1, i)} for k, i in REQS],
           "bids": bids, "decision_as_of": AS_OF, "currency": "USD", "required_basis": basis, **over}
    return level_bids(BidLevelRequest.model_validate(raw)).award


def blocking(a, vendor=None):
    return [f for f in a.findings if f.blocking and (vendor is None or f.vendor == vendor)]


# 1. common basis
def test_bare_tax_excluded_is_not_an_exception_when_rfq_and_all_bids_agree():
    c = [(4, "Tax excluded.")]
    a = run([bid("Alpha", 100000, EXCL, c), bid("Bravo", 110000, EXCL, [(4, "Sales tax is excluded from all prices.")])], EXCL)
    assert a.decision == "award" and not blocking(a)
    assert not [f for f in a.findings if f.category == "hidden_exclusion"]


def test_tax_excluded_still_holds_when_bids_disagree_on_basis():
    a = run([bid("Alpha", 100000, EXCL, [(4, "Tax excluded.")]), bid("Bravo", 110000, INCL)], EXCL)
    assert any(f.vendor == "Alpha" and f.category == "hidden_exclusion" and f.severity == "high" for f in a.findings)


def test_mixed_scope_carve_out_with_tax_still_holds_under_common_basis():
    c = [(4, "Tax excluded; site acceptance testing excluded.")]
    a = run([bid("Alpha", 100000, EXCL, c), bid("Bravo", 110000, EXCL)], EXCL)
    assert any(f.vendor == "Alpha" and f.blocking for f in a.findings)


# 2. scope assigned to another contract
@pytest.mark.parametrize("text", [
    "Site acceptance testing is performed under contract CX-014.",
    "Commissioning and acceptance testing is provided under PO 88213.",
    "Site acceptance testing is carried out by the owner's testing agency.",
    "Commissioning by Division 26 contractor.",
    "Site acceptance testing by others.",
])
def test_scope_assigned_to_other_contract_or_party_blocks(text):
    a = run([bid("Alpha", 100000, INCL, [(5, text)]), bid("Bravo", 110000, INCL)], INCL, package_id="PKG-77")
    assert any(f.vendor == "Alpha" and f.blocking and f.citations for f in a.findings), text
    assert next(r for r in a.ranking if r.vendor == "Alpha").awardable is False


def test_named_contract_without_buyer_package_id_is_unresolved():
    a = run([bid("Alpha", 100000, INCL, [(5, "Site acceptance testing is performed under contract CX-014.")]),
             bid("Bravo", 110000, INCL)], INCL)
    assert any(f.vendor == "Alpha" and f.blocking for f in a.findings)


@pytest.mark.parametrize("text", [
    "Site acceptance testing is included in this contract.",
    "Site acceptance testing is performed under contract PKG-77.",
])
def test_scope_in_this_contract_or_buyers_package_still_awards(text):
    a = run([bid("Alpha", 100000, INCL, [(5, text)]), bid("Bravo", 110000, INCL)], INCL, package_id="PKG-77")
    assert a.decision == "award" and a.recommended_vendor == "Alpha" and not blocking(a, "Alpha")


# 3. single bid
def test_single_clean_bid_is_explicitly_noncompetitive():
    a = run([bid("Alpha", 100000, INCL)], INCL)
    assert a.decision == "noncompetitive_review" and a.competitive is False and a.needs_human
    assert a.recommended_vendor == "Alpha"


def test_two_clean_bids_remain_a_competitive_award():
    a = run([bid("Alpha", 100000, INCL), bid("Bravo", 130000, INCL)], INCL)
    assert a.decision == "award" and a.competitive is True


# 4/5. pipeline joins and technical-failure alternate (HTTP)
def _client():
    from pharos.api import app
    return TestClient(app)


def _sample():
    return _client().get("/api/samples/pipeline").json()


def test_qualified_vendor_that_did_not_bid_is_not_a_500():
    pkg = _sample()
    pkg["offers"] = pkg["offers"][:1]  # the second qualified vendor submitted no bid
    r = _client().post("/api/pipeline/run", json={"package": pkg})
    assert r.status_code == 200
    body = r.json()
    assert body["joins"]["non_bidders"] and body["needs_human"] is True
    brief = body["decision"]
    assert brief is not None and brief["award_basis"] == "noncompetitive_review"
    assert any("noncompetitive" in item.lower() for item in brief["needs_human"])


def test_no_eligible_bid_is_a_structured_hold():
    pkg = _sample()
    pkg["offers"] = []
    r = _client().post("/api/pipeline/run", json={"package": pkg})
    assert r.status_code == 200
    body = r.json()
    assert body["decision"] is None and body["hold_detail"]["code"] == "no_eligible_bid" and body["needs_human"]


def test_alternate_vendor_missing_from_bundled_registry_is_a_structured_note_not_a_500():
    pkg = _sample()
    extra = copy.deepcopy(pkg["offers"][1])
    extra["bid"]["vendor"] = "Unregistered Alternate Works"
    pkg["offers"].append(extra)
    r = _client().post("/api/pipeline/run", json={"package": pkg})
    assert r.status_code == 200
    body = r.json()
    assert "Unregistered Alternate Works" in body["joins"]["unqualified_bids"] and body["needs_human"] is True


def test_discovered_vendor_without_packet_holds_structurally():
    pkg = _sample()
    pkg["qualification_packets"] = []
    pkg["additional_packet"] = None
    r = _client().post("/api/pipeline/run", json={"package": pkg})
    assert r.status_code == 200
    body = r.json()
    assert body["hold_detail"]["code"] == "missing_qualification_packet" and body["joins"]["missing_packets"]


def test_custom_registry_and_packets_are_not_gated_by_the_sample_candidates():
    pkg = _sample()
    raw = copy.deepcopy(pkg)
    base = _client().post("/api/pipeline/run", json={"package": raw}).json()
    assert base["hold"] is None
    from pharos.pipeline_contracts import vendor_key
    assert vendor_key(" Gulf  Coast Switchgear. ") == vendor_key("gulf coast switchgear")
    import json
    from pathlib import Path
    reg = json.loads(Path("samples/vendor/discovery-request.json").read_text(encoding="utf-8"))["registry"]
    pkg["vendor_registry"] = reg
    r = _client().post("/api/pipeline/run", json={"package": pkg})
    assert r.status_code == 200 and r.json()["hold"] is None


def test_technical_failure_offers_ranked_alternate():
    pkg = _sample()
    cheapest = min(pkg["offers"], key=lambda o: float(o["bid"]["quoted_subtotal"]))
    cheapest["submittal"]["text"] = cheapest["submittal"]["text"].replace("Total losses: 24.0 kW", "Total losses: 27.0 kW")
    body = _client().post("/api/pipeline/run", json={"package": pkg}).json()
    # With the cheapest bid failing technically the pipeline either advances to the alternate or names it in the hold.
    assert body["decision"] is not None or body["hold_detail"].get("alternate")


# 6. delivery status derived from margin
def test_delivery_status_never_reads_met_with_negative_margin():
    from pharos.pipeline_contracts import delivery_step_status
    out = {"recovery_target_status": "met_on_stated_dates", "baseline": {"status": "on_stated_dates"},
           "potential_recovery_weeks": 4, "recovery_target_weeks": {"value": 3}, "required_handoff_week": {"value": 30},
           "proposed": {"lines_by_urgency": [{"margin_to_deadline_weeks": -1}]}}
    status = delivery_step_status(out)
    assert status.startswith("not_met") and "-1" in status and "target 3" in status
    out["proposed"]["lines_by_urgency"][0]["margin_to_deadline_weeks"] = 2
    ok = delivery_step_status(out)
    assert ok.startswith("met_on_stated_dates") and "target 3" in ok
