"""Expert commercial rules a senior estimator or procurement lead would state, each with an affirmative control.

1. Too close to call: no award when the two lowest leveled totals sit inside the decision band or the open items.
2. Risk-changing commercial terms block an automatic award until a named person accepts them.
3. Accepted add/deduct alternates are leveled in before ranking; unaccepted ones are only listed.
4. A supplier-quoted lead time below the reference P10 or the historical minimum is optimistic and goes to a human.
5. Shipping or installed weight is read from free text with unit conversion; a fully cited screen can clear.
6. Pre-qualification separates a curable disqualifier (hold) from an incurable one (fail).
"""
from __future__ import annotations

import copy
import re
from datetime import date

import pytest
from helpers import docs

from pharos import core
from pharos.bids import BidLevelRequest, level_bids
from pharos.checks import ComparableObservation, ProductionRange, WeekFact, estimate_arrival
from pharos.forecasting import DeliveryRecord, LeadTimePredictionRequest, predict_lead_time
from pharos.schemas import CaseInput
from pharos.store import Store
from pharos.vendors import prequalify_vendor
from test_vendors import prequal_request

AS_OF = "2026-12-08"


# ------------------------------------------------------------------ bid builders (invented data)
def ev(doc, page, quote):
    return {"document": doc, "page": page, "quote": quote}


def _bid(vendor, price, *, clauses=(), extra_lines=(), freight=True):
    doc = f"{vendor} quotation"
    lines = [{"id": "pump", "status": "included", "quantity": "2", "unit": "ea", "extended_price": str(price),
              "evidence": ev(doc, 2, f"Two booster pumps, total {price}")}]
    if freight:
        lines.append({"id": "freight", "status": "included", "quantity": "1", "unit": "lot", "extended_price": "0",
                      "evidence": ev(doc, 2, "Freight to site included")})
    lines += list(extra_lines)
    return {"vendor": vendor, "currency": "USD", "quoted_subtotal": str(price),
            "subtotal_evidence": ev(doc, 3, f"Total price {price} USD"),
            "valid_through": "2027-02-28", "validity_evidence": ev(doc, 1, "Offer valid through 2027-02-28"),
            "lines": lines, "clauses": [ev(doc, 4 + i, text) for i, text in enumerate(clauses)]}


def _request(*bids, **over):
    raw = {"requirements": [
        {"id": "pump", "item": "Booster pumps", "quantity": "2", "unit": "ea", "evidence": ev("Buyer RFQ", 1, "Two booster pumps")},
        {"id": "freight", "item": "Freight to site", "quantity": "1", "unit": "lot", "evidence": ev("Buyer RFQ", 1, "Delivered price")},
    ], "bids": list(bids), "decision_as_of": AS_OF, "currency": "USD"}
    raw.update(over)
    return raw


def _award(raw):
    return level_bids(BidLevelRequest.model_validate(copy.deepcopy(raw))).award


# ------------------------------------------------------------------ 1. too close to call
def test_clear_winner_with_clean_terms_still_awards():
    a = _award(_request(_bid("Aster", 100000), _bid("Birch", 125000)))
    assert a.decision == "award" and a.recommended_vendor == "Aster"
    assert not any("too close to call" in r.lower() for r in a.needs_human_reasons)


def test_gap_inside_the_default_band_is_held_not_awarded():
    a = _award(_request(_bid("Aster", 100000), _bid("Birch", 101000)))
    assert a.decision == "no_award_until_resolved" and a.recommended_vendor is None and a.needs_human
    assert any("too close to call given open items" in r.lower() for r in a.needs_human_reasons)
    assert any("too close to call given open items" in r.text.lower() and r.evidence for r in a.reasons)


def test_buyer_set_tolerance_widens_the_band():
    raw = _request(_bid("Aster", 100000), _bid("Birch", 106000))
    assert _award(raw).decision == "award"  # 6% gap is outside the default 3% band
    raw["award_uncertainty_pct"] = "8"
    held = _award(raw)
    assert held.decision == "no_award_until_resolved"
    assert any("too close to call" in r.lower() for r in held.needs_human_reasons)


def test_gap_smaller_than_plugged_scope_is_held_and_names_the_open_item():
    cheap_but_silent = _bid("Aster", 90000, freight=False)  # silent on freight: leveled with a buyer allowance
    raw = _request(cheap_but_silent, _bid("Birch", 112000),
                   allowances=[{"item_id": "freight", "amount": "30000", "evidence": ev("Buyer budget", 7, "Freight allowance 30,000")}])
    a = _award(raw)
    assert a.decision == "no_award_until_resolved"
    text = " ".join(a.needs_human_reasons + a.no_award_conditions)
    assert "too close to call" in text.lower() and "freight" in text.lower()


# ------------------------------------------------------------------ 2. risk-changing commercial terms
RISK_CLAUSES = {
    "liability_cap": "Supplier's total liability shall not exceed 10% of the contract price.",
    "consequential_damages": "Supplier shall not be liable for consequential or indirect damages of any kind.",
    "ld_change": "Liquidated damages are waived and shall not apply to this order.",
    "payment_condition": "This offer is subject to credit approval before order acceptance.",
    "buyer_terms_override": "Our standard terms and conditions apply in lieu of the buyer's purchase order terms.",
    "warranty_reduction": "Warranty is limited to parts only; labor and field service are excluded.",
}


@pytest.mark.parametrize("category,clause", RISK_CLAUSES.items())
def test_risk_changing_terms_hold_the_award_with_a_cited_clause(category, clause):
    raw = _request(_bid("Aster", 100000, clauses=[clause]), _bid("Birch", 125000))
    a = _award(raw)
    hit = [f for f in a.findings if f.vendor == "Aster" and f.category == category]
    assert hit and hit[0].blocking and re.split(r"(?<=[.;])\s+", clause)[0] in hit[0].citations[0]
    assert a.decision == "no_award_until_resolved" and a.recommended_vendor is None and a.needs_human
    assert any("Aster" in c for c in a.no_award_conditions)


def test_a_named_person_accepting_a_term_releases_the_hold_but_keeps_human_signoff():
    clause = RISK_CLAUSES["liability_cap"]
    raw = _request(_bid("Aster", 100000, clauses=[clause]), _bid("Birch", 125000),
                   accepted_terms=[{"vendor": "Aster", "category": "liability_cap", "accepted_by": "R. Okafor, Procurement Lead"}])
    a = _award(raw)
    assert a.decision == "award" and a.recommended_vendor == "Aster"
    assert a.needs_human and any("accepted by" in r for r in a.needs_human_reasons)


def test_ordinary_terms_do_not_hold_the_award():
    clauses = ["Liquidated damages capped at 10% of contract value.",
               "Supplier's liability is limited to 150% of the contract price.",
               "Warranty 24 months from commissioning."]
    a = _award(_request(_bid("Aster", 100000, clauses=clauses), _bid("Birch", 125000)))
    assert a.decision == "award" and a.recommended_vendor == "Aster"


# ------------------------------------------------------------------ 3. alternates
def _alt(price, doc="Birch quotation"):
    return {"id": "ALT-1", "status": "alternate", "quantity": "1", "unit": "lot", "extended_price": str(price),
            "evidence": ev(doc, 5, f"Alternate 1: stainless impellers, deduct {price} USD")}


def test_accepted_deduct_alternate_changes_the_ranking():
    base = _request(_bid("Aster", 100000), _bid("Birch", 112000, extra_lines=[_alt(15000)]))
    assert _award(base).recommended_vendor == "Aster"
    raw = copy.deepcopy(base)
    raw["alternates"] = [{"item_id": "ALT-1", "accepted": True, "direction": "deduct", "vendor": "Birch",
                          "evidence": ev("Buyer addendum", 1, "Owner will accept Alternate 1")}]
    a = _award(raw)
    birch = next(r for r in a.ranking if r.vendor == "Birch")
    assert str(birch.leveled_cost) in {"97000", "97000.00"} and birch.alternates_applied
    assert a.recommended_vendor == "Birch"


def test_accepted_add_alternate_is_added_and_unaccepted_one_is_only_listed():
    base = _request(_bid("Aster", 100000, extra_lines=[_alt(20000, "Aster quotation")]), _bid("Birch", 112000))
    raw = copy.deepcopy(base)
    raw["alternates"] = [{"item_id": "ALT-1", "accepted": True, "direction": "add", "vendor": "Aster"}]
    aster = next(r for r in _award(raw).ranking if r.vendor == "Aster")
    assert str(aster.leveled_cost) in {"120000", "120000.00"}
    not_accepted = _award(base)
    aster = next(r for r in not_accepted.ranking if r.vendor == "Aster")
    assert str(aster.leveled_cost) in {"100000", "100000.00"} and not aster.alternates_applied
    assert any(f.category == "alternate" and "not accepted" in f.message for f in not_accepted.findings)
    assert not_accepted.recommended_vendor == "Aster"


# ------------------------------------------------------------------ 4. optimistic lead time
def test_quote_below_reference_p10_or_history_minimum_goes_to_a_human():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, quoted_production_weeks=10))
    flags = [n for n in p.needs_human if n.startswith("Stated slot")]
    assert flags and "optimistic" in flags[0] and "reference rows" in flags[0] and not p.actionable
    history = [DeliveryRecord(record_id=f"r{i}", supplier_id="S1", quoted_weeks=40 + i, actual_weeks=50 + i, order_week=i,
                              category="power_transformer") for i in range(14)]
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30,
                                                    quoted_production_weeks=20, history=history))
    assert p.method == "history_conformal"
    assert any("below the shortest delivered time" in n and "50" in n for n in p.needs_human)


def test_quote_inside_the_reference_band_passes_the_slot_check():
    p = predict_lead_time(LeadTimePredictionRequest(category="power_transformer", rating_mva=30, quoted_production_weeks=60))
    assert not [n for n in p.needs_human if n.startswith("Stated slot")]


def test_estimate_arrival_flags_a_quote_below_the_comparable_minimum():
    comparables = [ComparableObservation(quoted_weeks=q, actual_weeks=a, source=f"delivery log row {i}")
                   for i, (q, a) in enumerate([(30, 36), (32, 40), (34, 38), (30, 44), (36, 42), (33, 41)])]
    wf = lambda v: WeekFact(value=v, source="schedule row")
    short = estimate_arrival(ProductionRange(minimum=18, maximum=20, source="quote p2"), wf(2), wf(6),
                             comparable_observations=comparables)
    assert any("below the historical minimum of 36" in n for n in short.needs_human)
    normal = estimate_arrival(ProductionRange(minimum=38, maximum=42, source="quote p2"), wf(2), wf(6),
                              comparable_observations=comparables)
    assert not any("optimistic" in n for n in normal.needs_human)


# ------------------------------------------------------------------ 5. free-text weight and the clear path
HEAD = ("Model: TR-1\nRated capacity: 2,500 kVA\nOverall dimensions (L x W x H): 2,100 x 1,500 x 2,200 mm\n"
        "Total losses: 12.0 kW\n")
SITE = ("Freight elevator capacity: 4,000 kg\nFloor loading limit: 2,500 kg/m2\n"
        "Rigging and handling equipment weight per lift: 0 kg\nDoor clear width: 1,800 mm\nDoor clear height: 2,500 mm\n"
        "Ceiling clearance: 2,500 mm\nRoom cooling capacity: 15 kW")


def _screen(alt_extra, site=SITE):
    return core.screen_consequences(CaseInput(documents=docs(alternate=HEAD + alt_extra + "\n", logistics=site)), Store(":memory:"))


def test_fully_cited_weights_in_free_text_clear_the_screen():
    result = _screen("Shipping weight approx. 7,850 lb (3,560 kg)\nWeight: 3.6 t")
    assert result.disposition == "clear" and not result.needs_human
    assert {"weight:elevator", "weight:slab"} <= set(result.cleared_constraints)
    elevator = next(f for f in result.findings if f.key == "weight:elevator")
    assert elevator.label == "cleared" and elevator.supplier_evidence and elevator.requirement_evidence


def test_free_text_installed_weight_is_converted_and_can_violate_the_floor_limit():
    site = SITE.replace("Floor loading limit: 2,500 kg/m2", "Floor loading limit: 1,000 kg/m2")
    result = _screen("Installed weight 7,850 lbs incl. oil", site)
    slab = next(f for f in result.findings if f.key == "weight:slab")
    assert slab.label == "conclusive" and result.disposition == "not_clear"


def test_units_that_disagree_on_one_line_are_not_trusted_and_do_not_clear():
    result = _screen("Shipping weight approx. 7,850 lb (3,000 kg)\nWeight: 3.6 t")
    assert result.disposition == "needs_review"
    assert any("units that disagree" in m for m in result.missing_project_facts)


def test_a_missing_constraint_keeps_the_screen_open():
    result = _screen("Weight: 3.6 t", "Freight elevator capacity: 4,000 kg\nRigging and handling equipment weight per lift: 0 kg")
    assert result.disposition == "needs_review" and result.missing_project_facts


# ------------------------------------------------------------------ 6. fail versus hold in pre-qualification
SEP = " · "
GL = SEP.join(["General liability", "Each occurrence USD 2,000,000", "Expires 06/30/2027", "Holder: Northline Power Systems LLC"])
LIC = SEP.join(["License TX-EL-771204", "Texas", "Expires 03/31/2026", "Holder: Northline Power Systems LLC"])


def _prequal(mutate):
    request = prequal_request()
    mutate(request)
    result = prequalify_vendor(request)
    return {c.key: c for c in result.criteria}, result


def _gl(text):
    def mutate(request):
        request.packet.insurance[0].evidence.quote = text
    return mutate


def test_cancelled_policy_with_replacement_binder_pending_is_a_hold_with_the_cure_stated():
    criteria, result = _prequal(_gl(GL + SEP + "Policy GL-4471 cancelled effective 11/01/2026; replacement binder pending."))
    c = criteria["insurance:general_liability"]
    assert c.status == "needs_data" and "replacement binder pending" in c.finding and "Cure path stated" in c.finding
    assert result.status == "needs_data"


def test_cancelled_policy_without_a_cure_is_a_fail():
    criteria, result = _prequal(_gl(GL + SEP + "Policy GL-4471 cancelled effective 11/01/2026."))
    assert criteria["insurance:general_liability"].status == "fail" and result.status == "fail"


def test_replacement_that_will_not_happen_is_not_a_cure():
    criteria, _ = _prequal(_gl(GL + SEP + "Policy GL-4471 cancelled effective 11/01/2026; no replacement policy will be bound."))
    assert criteria["insurance:general_liability"].status == "fail"


def _license(text):
    def mutate(request):
        request.packet.licenses[0].expires_on = date(2026, 3, 31)
        request.packet.licenses[0].evidence.quote = text
    return mutate


def test_expired_license_with_renewal_in_progress_is_a_hold_and_without_renewal_a_fail():
    held, _ = _prequal(_license(LIC + SEP + "Renewal application submitted 03/15/2026"))
    assert held["license:Texas"].status == "needs_data" and "Renewal application submitted" in held["license:Texas"].finding
    failed, result = _prequal(_license(LIC))
    assert failed["license:Texas"].status == "fail" and result.status == "fail"


def test_wrong_insured_is_a_fail_even_if_a_renewal_is_mentioned():
    wrong = SEP.join(["General liability", "Each occurrence USD 2,000,000", "Expires 06/30/2027",
                      "Named insured: Harbor Fabrication Inc", "renewal pending"])
    criteria, _ = _prequal(_gl(wrong))
    assert criteria["insurance:general_liability"].status != "pass"
    assert "Cure path stated" not in criteria["insurance:general_liability"].finding


def test_clean_packet_still_passes_the_credentials():
    criteria, _ = _prequal(lambda request: None)
    assert criteria["license:Texas"].status == "pass" and criteria["insurance:general_liability"].status == "pass"
