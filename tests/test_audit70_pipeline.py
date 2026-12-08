"""Pipeline join ambiguity, required-handoff status and buyer decision date (invented inputs, positive controls)."""
from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from pharos.api import app
from pharos.bids import BidRequirement
from pharos.checks import WeekFact
from pharos.pipeline_contracts import AmbiguousRecordHold, OfferRecord, bid_input, delivery_step_status
from pharos.review import derive_review
from pharos.schedule import PurchaseOrderLine, assess_delivery_risk
from pharos.vendors import (
    PrequalificationRequest,
    PrequalificationRequirements,
    VendorPacket,
    prequalify_vendor,
)

client = TestClient(app)
BASIS = {"tax": "included", "freight": "included", "duties": "not_applicable"}
SPEC = "Transformer\nMinimum rated power: 2750 kVA\nPrimary voltage: 12.47 kV line-to-line\nBIL: 95 kV"
OFFER = "Model: MB-2750\nRated power: 2750 kVA\nPrimary voltage: 12.47 kV line-to-line\nBIL: 95 kV"
CATEGORY = "Medium-voltage dry-type transformer"
NAMES = ["Salt Mesa Magnetics LLC", "Juniper Basin Transformer Inc."]


def cite(quote, document="buyer-rfq.txt"):
    return {"document": document, "page": 1, "quote": quote}


def week(value, source):
    return {"value": value, "source": source}


def make_bid(name, price):
    f = name + "-Q7.txt"
    return {"vendor": name, "currency": "USD", "quoted_subtotal": price,
            "subtotal_evidence": cite(f"Quoted subtotal: {price} USD", f), "valid_through": "2027-06-30",
            "validity_evidence": cite("Valid through 2027-06-30", f),
            "lines": [{"id": "SAT", "status": "included", "quantity": 1, "unit": "lot", "extended_price": price,
                       "evidence": cite(f"Transformer supply: {price} USD", f)}],
            "terms": {"basis": BASIS, "basis_evidence": cite("Tax included; freight included; duties not applicable.", f),
                      "pricing": "firm", "pricing_evidence": cite("Prices are firm.", f)},
            "clauses": []}


def packet(name, reg, as_of="2027-03-01"):
    return {"legal_name": name, "packet_source": name + " vendor file", "as_of": as_of,
            "legal": {"legal_name": name, "registration_id": reg, "jurisdiction": "Texas", "status": "active",
                      "evidence": cite(f"{name}; Status: Active; Texas; Registration {reg}", name + " registration")},
            "capacity": [{"category": CATEGORY, "largest_unit": 3.5, "unit": "MVA",
                          "evidence": cite("Largest medium-voltage dry-type transformer manufactured: 3.5 MVA",
                                           name + " capacity statement")}]}


def package(**over):
    offers = []
    for i, (name, price) in enumerate(zip(NAMES, (326000, 361000))):
        model = ("SM", "JB")[i] + "-2750"
        offers.append({"bid": make_bid(name, price), "offered_model": model,
                       "submittal": {"role": "alternate", "text": OFFER.replace("MB-2750", model), "name": "alt.txt"},
                       "proposed": {"week": 22 + i, "source": name + " quote p3"}})
    pkg = {"scenario": "Salt mine transformer procurement", "discovery_capabilities": [],
           "vendor_registry": [{"legal_name": n, "categories": [CATEGORY], "location": "Lubbock, Texas, US",
                                "source_url": f"https://example.invalid/{i}", "retrieved_at": "2027-02-22"}
                               for i, n in enumerate(NAMES)],
           "qualification_packets": [packet(n, f"TX-MG{730 + i}") for i, n in enumerate(NAMES)],
           "discovery_category": CATEGORY, "discovery_location": "Texas",
           "qualification_policy": {"require_litigation_disclosure": False},
           "package_id": "EL-72", "currency": "USD", "required_basis": BASIS,
           "bid_requirements": [{"id": "SAT", "item": "Transformer supply", "quantity": 1, "unit": "lot",
                                 "evidence": cite("Transformer supply")}],
           "spec": {"role": "spec", "text": SPEC, "name": "spec.txt"}, "offers": offers,
           "baseline": {"week": 30, "source": "original PO"}, "post_handoff_weeks": week(3, "logic"),
           "required_handoff_week": week(24, "owner schedule"), "recovery_target_weeks": week(5, "owner letter")}
    return {"package": pkg | over}


def run(body):
    response = client.post("/api/pipeline/run", json=body)
    assert response.status_code == 200
    return response.json()


def code(body):
    return (body.get("hold_detail") or {}).get("code") or ("brief" if body.get("decision") else "empty")


def conflicting_offer(body):
    offers = body["package"]["offers"]
    twin = deepcopy(offers[0])
    twin["bid"]["vendor"] = offers[0]["bid"]["vendor"].lower() + "."
    twin["bid"]["quoted_subtotal"] = 200000
    twin["bid"]["subtotal_evidence"] = cite("Quoted subtotal: 200000 USD", "twin.txt")
    return twin


def test_positive_control_brief():
    assert code(run(package())) == "brief"


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_offers_hold_in_both_orders(reverse):
    body = package()
    body["package"]["offers"].insert(0, conflicting_offer(body))
    if reverse:
        body["package"]["offers"].reverse()
    out = run(body)
    assert code(out) == "ambiguous_offer"
    assert out["needs_human"] is True and out["decision"] is None
    assert len(out["hold_detail"]["records"]) == 2


def test_identical_duplicate_offer_is_not_ambiguous():
    body = package()
    body["package"]["offers"].append(deepcopy(body["package"]["offers"][0]))
    assert code(run(body)) == "brief"


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_packets_hold_in_both_orders(reverse):
    body = package()
    packets = body["package"]["qualification_packets"]
    packets.insert(0, packet(NAMES[0].upper(), "TX-OTHER"))
    if reverse:
        packets.reverse()
    out = run(body)
    assert code(out) == "ambiguous_packet"
    assert len({r["source"] for r in out["hold_detail"]["records"]}) == 2


def test_bid_input_rejects_conflicting_offers_directly():
    body = package()
    offers = [OfferRecord.model_validate(o) for o in [body["package"]["offers"][0], conflicting_offer(body)]]
    with pytest.raises(AmbiguousRecordHold):
        bid_input([], offers, [], "USD")


def risk(required, proposed_week=25, target=4):
    lines = [PurchaseOrderLine.model_validate({"line_id": "a", "baseline": {"week": 30, "source": "PO"},
                                                "proposed": {"week": proposed_week, "source": "bid"}})]
    return assess_delivery_risk(lines, WeekFact(value=3, source="logic"), WeekFact(value=required, source="owner"),
                                WeekFact(value=target, source="letter"))


def test_handoff_missed_despite_recovery_routes_to_review():
    result = risk(24)
    assert result.recovery_target_status == "met_on_stated_dates"
    assert (result.handoff_status, result.handoff_margin_weeks, result.handoff_deadline_week) == ("missed", -1, 24)
    assert result.needs_human and derive_review(result).required
    text = delivery_step_status(result.model_dump(mode="json"))
    assert text.startswith("not_met") and "-1" in text


def test_handoff_met_and_unknown_controls():
    met = risk(26)
    assert (met.handoff_status, met.handoff_margin_weeks) == ("met", 1)
    assert delivery_step_status(met.model_dump(mode="json")).startswith("met_on_stated_dates")
    lines = [PurchaseOrderLine.model_validate({"line_id": "a", "baseline": {"week": 30, "source": "PO"}})]
    assert assess_delivery_risk(lines, WeekFact(value=3, source="x")).handoff_status == "unknown"


def test_pipeline_brief_carries_handoff_status():
    out = run(package(required_handoff_week=week(21, "owner schedule")))
    assert code(out) == "brief"
    brief = out["decision"]
    assert brief["handoff_status"] == "missed" and brief["handoff_margin_weeks"] < 0
    assert brief["status"] == "schedule_hold" and out["needs_human"] is True
    met = run(package(required_handoff_week=week(40, "owner schedule")))
    assert code(met) == "brief" and met["decision"]["handoff_status"] == "met"


def test_buyer_decision_date_applied_to_packets_and_bids():
    ok = run(package(buyer_decision_date="2027-03-01"))
    assert code(ok) == "brief"
    assert not any("No buyer decision date" in item for item in ok["decision"]["needs_human"])
    # the bids lapse 2027-06-30; a later decision date must not be masked by the packets' earlier dates
    late = run(package(buyer_decision_date="2027-08-01"))
    assert code(late) != "brief" or late["decision"]["status"] != "review_required" or late["needs_human"]
    assert code(late) != "brief" or any("2027-06-30" in item or "lapse" in item.lower()
                                       for item in late["steps"][3]["output"]["needs_human"])
    # a packet dated after the decision did not exist at the decision
    assert code(run(package(buyer_decision_date="2027-02-01"))) == "packet_after_decision_date"
    legacy = run(package())
    assert any("No buyer decision date" in item for item in legacy["decision"]["needs_human"])


def test_bid_input_uses_explicit_decision_date_not_max_packet_date():
    body = package()
    outs = [prequalify_vendor(PrequalificationRequest(
        packet=VendorPacket.model_validate(packet(n, f"TX-1{i}")),
        requirements=PrequalificationRequirements(require_litigation_disclosure=False))).model_dump(mode="json")
        for i, n in enumerate(NAMES)]
    offers = [OfferRecord.model_validate(o) for o in body["package"]["offers"]]
    reqs = [BidRequirement.model_validate(body["package"]["bid_requirements"][0])]
    assert bid_input(outs, offers, reqs, "USD", decision_date=date(2027, 5, 1)).decision_as_of == date(2027, 5, 1)
    assert bid_input(outs, offers, reqs, "USD").decision_as_of == date(2027, 3, 1)
