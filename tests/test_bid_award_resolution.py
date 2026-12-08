"""Award must rest on a complete, firm, buyer-basis delivered cost (judge findings Q5, Q7, Q8)."""
from __future__ import annotations

from pharos.bids import BidLevelRequest, level_bids

AS_OF = "2026-12-08"
BASIS = {"tax": "included", "freight": "included", "duties": "not_applicable"}
REQS = [("pump", "Process pump skid"), ("install", "Installation and erection at site"),
        ("comm", "Commissioning and site acceptance testing")]


def ev(doc, page, quote, line=None):
    return {"document": doc, "page": page, "quote": quote, **({"line": line} if line else {})}


def vendor(name, prices, *, tax="included", valid="2027-02-28", clauses=()):
    doc = f"{name} quotation"
    total = sum(prices.values())
    basis = {**BASIS, "tax": tax}
    return {
        "vendor": name, "currency": "USD", "quoted_subtotal": str(total),
        "subtotal_evidence": ev(doc, 3, f"Total quoted price {total} USD"),
        "valid_through": valid, "validity_evidence": ev(doc, 1, f"Offer valid through {valid}"),
        "lines": [{"id": k, "status": "included", "quantity": "1", "unit": "lot", "extended_price": str(v),
                   "evidence": ev(doc, 2, f"{k}: {v}")} for k, v in prices.items()],
        "clauses": [ev(doc, p, q) for p, q in clauses],
        "terms": {"basis": basis, "basis_evidence": ev(doc, 2, f"Tax {tax}; freight included; no duties."),
                  "pricing": "firm", "pricing_evidence": ev(doc, 2, "Prices are firm."), "payments": []},
    }


def request(bids, **over):
    raw = {"requirements": [{"id": k, "item": i, "quantity": "1", "unit": "lot", "evidence": ev("Buyer scope", 1, i)}
                            for k, i in REQS],
           "bids": bids, "decision_as_of": AS_OF, "currency": "USD", "required_basis": BASIS, **over}
    return BidLevelRequest.model_validate(raw)


def run(bids, **over):
    return level_bids(request(bids, **over)).award


def complete(name, pump, **kw):
    return vendor(name, {"pump": pump, "install": 30000, "comm": 12000}, **kw)


def test_complete_bids_still_award_the_cheapest():
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), complete("Cobalt", 230000)])
    assert a.decision == "award" and a.recommended_vendor == "Alpha"


def test_q5_cheapest_bid_with_tax_excluded_is_not_awarded_over_buyer_basis():
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), complete("Cobalt", 150000, tax="excluded")])
    assert a.decision == "no_award_until_resolved" and a.recommended_vendor is None
    assert any("Cobalt" in c and "Tax" in c for c in a.no_award_conditions)
    assert any(f.category == "basis_mismatch" and f.blocking and f.citations for f in a.findings if f.vendor == "Cobalt")


def test_q5_unresolved_bid_within_band_does_not_block_a_complete_award():
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), complete("Cobalt", 200500, tax="excluded")])
    assert a.decision == "award" and a.recommended_vendor == "Alpha"
    cobalt = next(r for r in a.ranking if r.vendor == "Cobalt")
    assert not cobalt.awardable and cobalt.blockers


def test_q5_freight_by_others_with_delivered_basis_blocks_unmapped_bid():
    cheap = complete("Cobalt", 150000, clauses=[(4, "Freight and delivery by others; buyer arranges collection.")])
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), cheap])
    assert a.decision == "no_award_until_resolved"


def test_q7_installation_and_commissioning_not_included_blocks_the_award():
    cheap = complete("Cobalt", 150000, clauses=[(5, "Installation and commissioning are not included.")])
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), cheap])
    assert a.decision == "no_award_until_resolved"
    hidden = [f for f in a.findings if f.vendor == "Cobalt" and f.category == "hidden_exclusion"]
    assert hidden and hidden[0].blocking and "install" in hidden[0].message and "comm" in hidden[0].message
    assert hidden[0].citations and "not included" in hidden[0].citations[0]
    cell = {c.item_id: c.status for c in next(r for r in a.ranking if r.vendor == "Cobalt").scope}
    assert cell["install"] == "conditional" and cell["comm"] == "conditional"


def test_q7_exclusion_phrasings_are_all_mapped_to_required_scope():
    for text in ("Site installation is by others.", "Commissioning excluded from our price.",
                 "Installation is by owner.", "Erection is not in our scope."):
        a = run([complete("Alpha", 200000), complete("Bravo", 215000),
                 complete("Cobalt", 150000, clauses=[(5, text)])])
        assert a.decision == "no_award_until_resolved", text


def test_q7_unresolved_exclusion_inside_the_band_still_awards_the_complete_bid():
    near = complete("Cobalt", 199000, clauses=[(5, "Installation and commissioning are not included.")])
    a = run([complete("Alpha", 200000), complete("Bravo", 215000), near])
    assert a.decision == "award" and a.recommended_vendor == "Alpha"


def test_q7_negated_exclusion_wording_does_not_block():
    ok = complete("Alpha", 200000, clauses=[(5, "No items are excluded from this price.")])
    a = run([ok, complete("Bravo", 215000)])
    assert a.decision == "award" and a.recommended_vendor == "Alpha"


def test_q8_clause_expiry_before_decision_date_holds_and_cites_the_bid():
    cheap = complete("Cobalt", 150000, clauses=[(2, "Offer expires 2026-12-02")])
    bids = [complete("Alpha", 200000), complete("Bravo", 215000), cheap]
    leveled = level_bids(request(bids))
    a = leveled.award
    assert a.decision == "no_award_until_resolved" and a.needs_human
    expired = [f for f in a.findings if f.vendor == "Cobalt" and f.category == "price_expired"]
    assert expired and expired[0].blocking and "2026-12-02" in expired[0].citations[0]
    assert any("Cobalt" in n and "lapsed" in n for n in leveled.needs_human)
    assert "Cobalt" not in leveled.comparable_vendors_by_price


def test_q8_other_validity_phrasings_are_parsed():
    for text in ("Quotation valid until 1 December 2026.", "Validity: 30 days from 2026-10-01.",
                 "This quote is valid through Nov 20, 2026.", "Offer expires on 05-Dec-2026."):
        a = run([complete("Alpha", 200000), complete("Bravo", 215000),
                 complete("Cobalt", 150000, clauses=[(2, text)])])
        assert a.decision == "no_award_until_resolved", text


def test_q8_unexpired_clause_dates_do_not_block():
    a = run([complete("Alpha", 200000, clauses=[(2, "Offer expires 2027-02-28")]),
             complete("Bravo", 215000, clauses=[(2, "Validity: 90 days from 2026-12-01.")])])
    assert a.decision == "award" and a.recommended_vendor == "Alpha"
