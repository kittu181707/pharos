"""Free-text clauses that contradict structured terms (tax basis, expiry, scope deferral) must block the award."""
from __future__ import annotations

import pytest

from pharos.bids import BidLevelRequest, level_bids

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
