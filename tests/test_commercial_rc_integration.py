"""Held-out synthetic procurement packets: payment timing and registry contradictions."""

import asyncio
from copy import deepcopy
from decimal import Decimal
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from pharos.bids import BidLevelRequest, level_bids
from pharos.vendors import VendorDiscoveryRequest, discover_vendors


BASIS = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}


def _cite(quote, page=3, doc="Synthetic condenser tender HX-202"):
    return {"document": doc, "page": page, "quote": quote}


def _commercial():
    bid = {
        "vendor": "Fixture Harbor", "currency": "USD", "quoted_subtotal": "1210.00",
        "subtotal_evidence": _cite("Firm package subtotal USD 1210.00", 2),
        "valid_through": "2027-11-01", "validity_evidence": _cite("Firm through 2027-11-01", 4),
        "lines": [{"id": "condenser", "status": "included", "quantity": 1, "unit": "lot",
                   "extended_price": "1210.00", "evidence": _cite("One lot, USD 1210.00", 2)}],
        "terms": {
            "basis": BASIS, "basis_evidence": _cite("Freight included, tax excluded, no duties."),
            "pricing": "firm", "pricing_evidence": _cite("Firm unconditional price"),
            "payments": [
                {"due_date": "2027-04-09", "percent": "50",
                 "evidence": _cite("50% at release 2027-04-09", 7)},
                {"due_date": "2028-04-08", "percent": "50",
                 "evidence": _cite("50% at acceptance 2028-04-08", 7)},
            ],
            "lifecycle": {
                "annual_energy": {"amount": "44", "evidence": _cite("Annual energy $44", 11)},
                "annual_maintenance": {"amount": "55", "evidence": _cite("Annual maintenance $55", 11)},
                "annual_other_operation": {"amount": "11", "evidence": _cite("Annual fluid cost $11", 11)},
                "end_of_life": {"amount": "121", "evidence": _cite("Disposal fee $121", 12)},
                "usage_basis": "operator duty cycle 75%",
            },
        },
    }
    peer = deepcopy(bid)
    peer["vendor"] = "Fixture Valley"
    peer["terms"]["payments"] = []
    return {
        "requirements": [{"id": "condenser", "item": "Condenser package", "quantity": 1, "unit": "lot",
                          "evidence": _cite("One condenser package.", 1, "Synthetic buyer scope")}],
        "bids": [bid, peer], "currency": "USD", "decision_as_of": "2027-04-09",
        "required_basis": BASIS, "lifecycle_years": 2, "lifecycle_usage_basis": "operator duty cycle 75%",
        "planning_discount": {"annual_rate": "0.10", "evidence": _cite("10% annual discount rate", 1, "Synthetic buyer assumptions")},
    }


def _registry():
    entry = {"legal_name": "Fixture Rhine Cooling GmbH", "location": "Germany",
             "categories": ["Uninterruptible Power Supply"], "retrieved_at": "2027-09-10",
             "source_url": "https://fixture.example/equipment"}
    conflicting = {**entry, "categories": ["does not supply UPS"]}
    peer = {**entry, "legal_name": "Fixture Elbe Supply GmbH",
            "source_url": "https://second-fixture.example/equipment"}
    return {"category": "UPS", "as_of": "2027-10-01", "registry": [entry, conflicting, peer]}


def test_discounted_lifecycle_uses_exact_dates_and_provenance_without_changing_award_order():
    result = level_bids(BidLevelRequest.model_validate(_commercial()))
    review, peer = result.reviews
    assert review.discounted_cash_flow.amount == Decimal("1155.00")
    # 605 now, 605/1.1 in 365 days; 110/1.1 and 110/1.1**2; 121/1.1**2.
    assert review.discounted_lifecycle.amount == Decimal("1445.91")
    assert review.discounted_lifecycle.operating_cost_present_value == Decimal("190.91")
    assert review.discounted_lifecycle.end_of_life_present_value == Decimal("100.00")
    assert {e.page for e in review.discounted_lifecycle.sources} >= {2, 7, 11, 12}
    assert peer.discounted_cash_flow is None and peer.discounted_lifecycle is None
    assert result.comparable_vendors_by_price == ["Fixture Harbor", "Fixture Valley"]


@pytest.mark.parametrize("condition", ["past_due", "missing_share", "conditional", "unlike_utilization"])
def test_discounted_commercial_evidence_holds_missing_or_incomparable_inputs(condition):
    payload = _commercial()
    bid = payload["bids"][0]
    if condition == "past_due":
        bid["terms"]["payments"][0]["due_date"] = "2027-04-08"
    elif condition == "missing_share":
        bid["terms"]["payments"][0]["percent"] = "49.99"
    elif condition == "conditional":
        bid["terms"]["pricing_evidence"] = _cite("Firm pricing subject to factory approval")
    else:
        bid["terms"]["lifecycle"]["usage_basis"] = "continuous operation"
    review = level_bids(BidLevelRequest.model_validate(payload)).reviews[0]
    assert review.discounted_lifecycle is None
    assert review.discounted_cash_flow is None if condition != "unlike_utilization" else review.discounted_cash_flow is not None
    assert review.commercial_notes


def test_discovery_refuses_latest_conflicts_in_both_input_orders_and_does_not_broaden_qualifiers():
    raw = _registry()
    first = discover_vendors(VendorDiscoveryRequest.model_validate(raw))
    second = discover_vendors(VendorDiscoveryRequest.model_validate({**raw, "registry": list(reversed(raw["registry"]))}))
    for result in (first, second):
        assert [(x.legal_name, x.source_url) for x in result.candidates] == [("Fixture Elbe Supply GmbH", "https://second-fixture.example/equipment")]
        assert len(result.excluded) == 2 and all("Conflicting latest same-date" in x.reason for x in result.excluded)
    assert not discover_vendors(VendorDiscoveryRequest.model_validate({**raw, "category": "modular UPS"})).candidates


def test_commercial_and_discovery_through_actual_mcp_stdio():
    async def run():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=["-m", "pharos.server"])) as (r, w):
            async with ClientSession(r, w) as client:
                await client.initialize()
                bids = await client.call_tool("level_bids", {"request": _commercial()})
                vendors = await client.call_tool("discover_vendors", _registry())
                assert not bids.isError, bids.content
                assert not vendors.isError, vendors.content
                assert bids.structuredContent["reviews"][0]["discounted_lifecycle"]["amount"] == "1445.91"
                assert bids.structuredContent["reviews"][0]["discounted_cash_flow"]["sources"][0]["page"] == 2
                assert bids.structuredContent["reviews"][1]["discounted_lifecycle"] is None
                assert [c["legal_name"] for c in vendors.structuredContent["candidates"]] == ["Fixture Elbe Supply GmbH"]
                assert len(vendors.structuredContent["excluded"]) == 2

    asyncio.run(run())
