from decimal import Decimal

import pytest

from pharos.bids import BidLevelRequest, level_bids
from test_bid_award_estimator import bid, ev, line


def evaluate(*bids):
    return level_bids(BidLevelRequest.model_validate({
        "requirements": [{
            "id": "gear", "item": "Switchgear", "quantity": "1", "unit": "LS",
            "evidence": ev("RFQ", 1, "Qty: 1"),
        }],
        "currency": "USD", "decision_as_of": "2026-12-08", "bids": bids,
    }))


@pytest.mark.parametrize("excerpt", ["375,000", "375k", "USD 375,000.00"])
@pytest.mark.parametrize("amount", [205000, 375000])
def test_subtotal_and_line_excerpts_govern_comparison(excerpt, amount):
    lark = bid("Lark", "USD", amount, [line("Lark proposal", "gear", amount, f"Gear: {excerpt}")])
    lark["subtotal_evidence"]["quote"] = f"Subtotal: {excerpt}"
    result = evaluate(lark, bid("Heron", "USD", 310000, [line("Heron proposal", "gear", 310000)]))
    review = result.reviews[0]
    conflicts = [f for f in result.award.findings if f.category == "evidence_conflict"]
    if amount == 375000:
        assert result.comparable_vendors_by_price == ["Heron", "Lark"]
        assert review.comparable_subtotal == Decimal("375000") and not review.holds and not conflicts
    else:
        assert result.comparable_vendors_by_price == ["Heron"]
        assert review.subtotal_difference == 0 and review.comparable_subtotal is None
        assert len(conflicts) == 2
        assert all(f.vendor == "Lark" and f.blocking and "205000" in f.message and excerpt in f.message
                   for f in conflicts)
        assert any("Lark" in reason and excerpt in reason for reason in result.needs_human)
        assert result.award.ranking[-1].leveled_cost is None
        assert result.award.runner_up == "Heron"


@pytest.mark.parametrize(("field", "quote", "structured"), [
    ("quantity", "Qty: 2; gear total 310,000", "1"),
    ("currency", "EUR", "USD"),
    ("expiry", "Offer issued 2026-12-01; valid through January 14, 2027", "2027-01-15"),
    ("unit price", "Qty: 1; unit price 315,000; extended total 310,000", "310000"),
])
def test_field_specific_evidence_conflicts(field, quote, structured):
    lark = bid("Lark", "USD", 310000, [line("Lark proposal", "gear", 310000)])
    if field == "currency":
        lark["subtotal_evidence"]["quote"] = quote
    elif field == "expiry":
        lark["validity_evidence"]["quote"] = quote
    else:
        lark["lines"][0]["unit_price"] = "310000"
        lark["lines"][0]["evidence"]["quote"] = quote
    result = evaluate(lark, bid("Heron", "USD", 315000, [line("Heron proposal", "gear", 315000)]))
    assert result.comparable_vendors_by_price == ["Heron"]
    assert any(f.category == "evidence_conflict" and f.blocking and f.evidence[0].quote == quote
               and f"Structured {field} {structured}" in f.message for f in result.award.findings)


def test_contradicted_bid_cannot_supply_a_peer_plug():
    lark = bid("Lark", "USD", 205000, [line("Lark proposal", "gear", 205000)])
    lark["subtotal_evidence"]["quote"] = "Subtotal 375k"
    result = evaluate(lark, bid("Heron", "USD", 310000, [line("Heron proposal", "gear", 310000)]),
                      bid("Missing", "USD", 0, []))
    missing = next(r for r in result.award.ranking if r.vendor == "Missing")
    assert missing.scope[0].plug_amount == Decimal("310000")
    assert [source.document for source in missing.scope[0].plug_sources] == ["Heron proposal"]
    assert result.reviews[-1].planning_total is None
