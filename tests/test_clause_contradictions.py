"""Free-text clauses that contradict structured terms (tax basis, expiry, scope deferral) must block the award."""
from __future__ import annotations

import pytest

from pharos.bids import BidLevelRequest, level_bids
from pharos.pipeline_contracts import SubmittalHold, submittal_input
from pharos.schemas import DocumentInput

AS_OF = "2026-12-08"
ITEMS = [("equip", "Switchgear lineup"), ("install", "Installation and cable termination"),
         ("comm", "Commissioning, start-up and testing"), ("train", "Operator training")]


def ev(doc, quote, page=2, line=None):
    return {"document": doc, "page": page, "quote": quote, **({"line": line} if line else {})}


def make_bid(vendor, prices, clauses=(), valid="2027-06-30", basis="included"):
    doc = f"{vendor} proposal"
    total = sum(prices.values())
    lines = [{"id": k, "status": "included", "quantity": "1", "unit": "lot", "extended_price": str(v),
              "evidence": ev(doc, f"{k}: {v}")} for k, v in prices.items()]
    return {"vendor": vendor, "currency": "USD", "quoted_subtotal": str(total),
            "subtotal_evidence": ev(doc, f"Total quoted price {total} USD", 3),
            "valid_through": valid, "validity_evidence": ev(doc, f"Offer valid through {valid}", 1),
            "lines": lines, "clauses": [ev(doc, c, 7, 11) for c in clauses],
            "terms": {"basis": {"tax": basis, "freight": "included", "duties": "included"},
                      "basis_evidence": ev(doc, "Prices include tax, freight and duties", 4),
                      "pricing": "firm", "pricing_evidence": ev(doc, "Firm pricing", 4)}}


def scenario(clause):
    bids = [
        make_bid("Alpha", {"equip": 400, "install": 50, "comm": 30, "train": 20}),
        make_bid("Bravo", {"equip": 410, "install": 52, "comm": 31, "train": 21}),
        make_bid("Cheap", {"equip": 300, "install": 40, "comm": 20, "train": 10}, clauses=[clause]),
    ]
    return {"requirements": [{"id": k, "item": i, "quantity": "1", "unit": "lot", "evidence": ev("Buyer scope", i, 1)}
                             for k, i in ITEMS],
            "bids": bids, "decision_as_of": AS_OF, "currency": "USD",
            "required_basis": {"tax": "included", "freight": "included", "duties": "included"}}


def run(raw):
    return level_bids(BidLevelRequest.model_validate(raw)).award


TAX = [
    "All prices are exclusive of applicable sales tax",
    "Sales tax not included in the above price",
    "Taxes are additional",
    "Price excludes VAT",
    "GST extra at the prevailing rate.",
    "Prices are net of import duties and customs charges.",
    "Prices are ex-works, buyer arranges collection.",
]
EXPIRY = [
    "Proposal void after 15 November 2026",
    "Pricing holds until 11/30/2026",
    "Quote good for 30 days from 10/15/2026",
    "Offer lapses 30-11-2026",
    "This quotation expired on Nov 20, 2026.",
    "Offer valid until 2026-11-01.",
    "Prices valid for 20 days from 1st November 2026",
    "Pricing valid through 11/10/2026",  # ambiguous: 10 Nov or 11 Oct, both before the decision date
]
SCOPE = [
    "Commissioning to be quoted separately",
    "Start-up and testing of the switchgear at additional cost",
    "Cable termination and energization by buyer's electrical contractor",
    "Operator training is priced separately.",
    "Installation not part of this proposal.",
    "Commissioning is optional.",
    "Installation and cable termination by others.",
    "Start-up and testing at extra cost.",
]


@pytest.mark.parametrize("clause", TAX + EXPIRY + SCOPE)
def test_contradicting_clause_blocks_the_cheapest_bid(clause):
    award = run(scenario(clause))
    assert award.decision != "award" or award.recommended_vendor != "Cheap"
    cheap = next(r for r in award.ranking if r.vendor == "Cheap")
    assert not cheap.awardable
    assert any(clause.rstrip(".") in c for f in award.findings if f.vendor == "Cheap" and f.blocking for c in f.citations), \
        "a blocking finding must cite the clause"
    assert award.decision == "no_award_until_resolved"


@pytest.mark.parametrize("clause", TAX)
def test_tax_or_freight_clause_is_a_blocking_basis_mismatch(clause):
    award = run(scenario(clause))
    assert any(f.category == "basis_mismatch" and f.blocking and clause.rstrip(".") in f.citations[0] for f in award.findings)


@pytest.mark.parametrize("clause", EXPIRY[:5])
def test_lapsed_clause_is_expired_blocking(clause):
    award = run(scenario(clause))
    assert any(f.category in {"price_expired", "evidence_conflict"} and f.blocking for f in award.findings if f.vendor == "Cheap")


def test_clause_date_conflicting_with_structured_valid_through_is_an_evidence_conflict():
    award = run(scenario("Offer valid until 2027-02-01."))
    f = next(f for f in award.findings if f.vendor == "Cheap" and f.category == "evidence_conflict")
    assert f.blocking and "2027-02-01" in f.message and "2027-06-30" in f.message
    assert award.recommended_vendor != "Cheap"


def test_ambiguous_numeric_date_is_noted_and_us_default_applies():
    award = run(scenario("Pricing valid through 12/03/2026"))  # 3 Dec (US 12 March 2027 is after as-of; EU read is before)
    f = next(f for f in award.findings if f.vendor == "Cheap" and f.category in {"price_expiring", "price_expired"})
    assert "ambiguous" in f.message


@pytest.mark.parametrize("clause", [
    "No exceptions; all taxes included",
    "Commissioning included in lump sum",
    "Prices include all taxes, freight and duties.",
    "Training provided at no additional cost.",
    "No exclusions or exceptions are taken.",
    "Offer valid until 2027-06-30.",
    "Pricing holds until 06/30/2027",
    "Taxes are not excluded and no extra charges apply.",
])
def test_harmless_clause_still_awards_the_cheapest_bid(clause):
    award = run(scenario(clause))
    assert award.decision == "award" and award.recommended_vendor == "Cheap", [f.message for f in award.findings if f.blocking]


def test_deferral_inside_a_priced_line_of_the_leader_is_blocking_not_a_bare_award():
    raw = scenario("Warranty 24 months from commissioning.")
    cheap = raw["bids"][2]
    next(x for x in cheap["lines"] if x["id"] == "install")["evidence"]["quote"] = \
        "install: 40 (cable termination and energization by buyer's electrical contractor)"
    award = run(raw)
    assert award.decision == "no_award_until_resolved"
    assert any(f.category == "hidden_exclusion" and f.blocking for f in award.findings if f.vendor == "Cheap")


def wastewater_quote(clause):
    raw = scenario(clause)
    raw["requirements"] = [{"id": "start", "item": "Startup and commissioning", "quantity": 1,
                            "unit": "EA", "evidence": ev("WWTP RFQ", "Startup and commissioning: 1 EA.", 1)}]
    raw["decision_as_of"] = "2027-01-12"
    raw["bids"] = [
        make_bid("Severn Controls", {"start": 85000}, [clause], valid="2027-03-31"),
        make_bid("Cairn Relay", {"start": 105000}, valid="2027-03-31"),
    ]
    for bid in raw["bids"]:
        line, = bid["lines"]
        line.update(unit="EA", evidence=ev(bid["vendor"],
                                          f"Startup and commissioning: 1 EA, extended price USD {line['extended_price']}.", 1))
    return raw


@pytest.mark.parametrize("clause", [
    "Startup and commissioning are excluded from this offer.",
    "All startup and commissioning services will be furnished under the installing contractor's separate agreement.",
    "Startup and commissioning will be covered by the owner’s independent service contract.",
    "Startup and commissioning will be furnished by a separately contracted third party.",
])
def test_audit_arithmetic_rank_is_separate_from_award_and_handoff(clause):
    raw = wastewater_quote(clause)
    result = level_bids(BidLevelRequest.model_validate(raw))
    assert result.comparable_vendors_by_price == ["Severn Controls", "Cairn Relay"]
    assert result.awardable_vendors_by_price == ["Cairn Relay"]
    award = result.award
    assert award.decision == "no_award_until_resolved" and award.recommended_vendor is None
    assert award.needs_human and award.confidence < 0.95
    assert any(f.blocking and f.item_id == "start" and f.evidence[0].quote == clause for f in award.findings)
    assert any(clause in question for question in award.clarifications["Severn Controls"])
    with pytest.raises(SubmittalHold, match="Resolve award conditions") as exc:
        submittal_input(result.model_dump(mode="json"), [], DocumentInput(role="spec", name="RFQ", text="Buyer requirements"))
    assert exc.value.runner_up.vendor == "Cairn Relay"
    assert any(ev.quote == clause for ev in exc.value.runner_up.evidence)


def test_audit_affirmative_inclusion_in_base_bid():
    result = level_bids(BidLevelRequest.model_validate(wastewater_quote(
        "All startup and commissioning services by our installing contractor are included in this offer. "
        "No separate agreement is required."
    )))
    assert result.awardable_vendors_by_price == result.comparable_vendors_by_price == ["Severn Controls", "Cairn Relay"]
    assert result.award.decision == "award" and result.award.recommended_vendor == "Severn Controls"


@pytest.mark.parametrize("with_allowance", [False, True])
def test_separate_contract_requires_a_buyer_allowance_for_explicitly_unpriced_scope(with_allowance):
    raw = wastewater_quote("Startup and commissioning will be furnished under a separate third-party agreement.")
    cheap = raw["bids"][0]
    cheap["quoted_subtotal"] = 0
    cheap["subtotal_evidence"]["quote"] = "Subtotal USD 0"
    cheap["lines"][0].update(status="excluded", extended_price=None,
                              evidence=ev(cheap["vendor"], "Startup and commissioning are excluded."))
    if with_allowance:
        raw["allowances"] = [{"item_id": "start", "amount": 85000,
                              "evidence": ev("Buyer estimate", "Startup and commissioning allowance USD 85000.")}]
    result = level_bids(BidLevelRequest.model_validate(raw))
    rank = next(rank for rank in result.award.ranking if rank.vendor == cheap["vendor"])
    cell, = rank.scope
    assert rank.awardable is with_allowance
    if with_allowance:
        assert cell.plug_basis == "buyer_allowance" and rank.leveled_cost == 85000
        assert cell.plug_sources[0].document == "Buyer estimate"
    else:
        assert cell.plug_basis == "needs_estimate" and result.award.needs_human
