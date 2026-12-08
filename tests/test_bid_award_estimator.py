"""Award reasoning for a realistic five-bid package (hidden exclusions, math error, FX, expiring price)."""
from __future__ import annotations

import copy
from decimal import Decimal

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.bids import BidLevelRequest, level_bids

AS_OF = "2026-12-08"
REQS = [("gear", "Switchgear lineup"), ("freight", "Delivery to site"),
        ("comm", "Commissioning and site acceptance testing"), ("training", "Operator training")]


def ev(doc, page, quote, line=None):
    return {"document": doc, "page": page, "quote": quote, **({"line": line} if line else {})}


def line(doc, key, price, quote=None, status="included", ln=None):
    priced = price is not None
    return {"id": key, "status": status, "quantity": "1" if priced else None, "unit": "LS" if priced else None,
            "extended_price": str(price) if priced else None, "evidence": ev(doc, 2, quote or f"{key}: {price}", ln)}


def bid(vendor, currency, stated, lines, valid="2027-01-15", clauses=()):
    doc = f"{vendor} proposal"
    return {"vendor": vendor, "currency": currency, "quoted_subtotal": str(stated),
            "subtotal_evidence": ev(doc, 3, f"Total quoted price {stated} {currency}"),
            "valid_through": valid, "validity_evidence": ev(doc, 1, f"Offer valid through {valid}"),
            "lines": lines, "clauses": [ev(doc, p, q, n) for p, q, n in clauses]}


def package(**over):
    apex, brix, cobalt, delta, echo = (f"{v} proposal" for v in ("Apex", "Brix", "Cobalt", "Delta", "Echo"))
    bids = [
        bid("Apex", "USD", 445000, [line(apex, "gear", 412000), line(apex, "freight", 11000),
                                    line(apex, "comm", 18000), line(apex, "training", 4000)],
            clauses=[(5, "Warranty 24 months from commissioning. Liquidated damages capped at 10% of contract value.", 41)]),
        # freight by others, a hidden startup exclusion inside a priced line, training silent
        bid("Brix", "USD", 455000, [line(brix, "gear", 440000),
                                    line(brix, "freight", None, "Freight by others; buyer arranges collection.", "excluded"),
                                    line(brix, "comm", 15000, "Commissioning: 15,000 USD (excludes startup of protection relays)", ln=17)],
            clauses=[(6, "Warranty 12 months from shipment.", 8)]),
        # EUR bid with escalation, short validity, shorter warranty
        bid("Cobalt", "EUR", 460000, [line(cobalt, "gear", 440000), line(cobalt, "freight", 9000),
                                      line(cobalt, "comm", 7000), line(cobalt, "training", 4000)],
            clauses=[(4, "Prices valid for 15 days from bid date.", 3), (4, "Prices subject to copper index adjustment at PO.", 12),
                     (5, "Warranty 12 months from delivery.", 20)]),
        # math error: lines re-add to 452,000 but the stated subtotal is 446,000
        bid("Delta", "USD", 446000, [line(delta, "gear", 420000), line(delta, "freight", 10000),
                                     line(delta, "comm", 18000), line(delta, "training", 4000)]),
        # expired price
        bid("Echo", "USD", 441000, [line(echo, "gear", 410000), line(echo, "freight", 9000),
                                    line(echo, "comm", 18000), line(echo, "training", 4000)], valid="2026-12-01",
            clauses=[(7, "30% advance payment with order.", 2)]),
    ]
    raw = {"requirements": [{"id": k, "item": item, "quantity": "1", "unit": "lot", "evidence": ev("Buyer scope", 1, item)}
                            for k, item in REQS],
           "bids": bids, "decision_as_of": AS_OF, "currency": "USD",
           "fx_observations": [{"from_currency": "EUR", "to_currency": "USD", "units_per_source_unit": "1.08",
                                "observed_on": "2026-12-05", "source": "ECB reference rate 2026-12-05"}]}
    raw.update(over)
    return raw


def run(raw):
    return level_bids(BidLevelRequest.model_validate(raw)).award


def rank(award, vendor):
    return next(r for r in award.ranking if r.vendor == vendor)


def cats(award, vendor):
    return {f.category for f in award.findings if f.vendor == vendor}


def test_recommends_the_clean_bid():
    a = run(package())
    assert a.decision == "award" and a.recommended_vendor == "Apex"
    assert a.runner_up == "Brix" and "leveled cost" in a.runner_up_reason
    assert rank(a, "Apex").leveled_cost == Decimal("445000")
    assert rank(a, "Apex").awardable and not a.needs_human
    assert 0.3 <= a.confidence <= 0.95 and a.confidence_basis
    assert [r.number for r in a.reasons] == list(range(1, len(a.reasons) + 1))
    assert all(r.evidence and r.citations for r in a.reasons)
    assert any("Delta" in r.text and "not recommended" in r.text for r in a.reasons)


def test_normalizes_scope_and_plugs_only_with_sources():
    a = run(package())
    brix = {c.item_id: c for c in rank(a, "Brix").scope}
    assert brix["gear"].status == "included"
    assert brix["freight"].status == "excluded" and brix["freight"].plug_basis == "sourced_peer"
    assert len(brix["freight"].plug_sources) >= 2
    assert brix["comm"].status == "conditional"
    assert brix["training"].status == "not_stated" and brix["training"].plug_amount is not None
    assert rank(a, "Brix").leveled_cost == Decimal("455000") + brix["freight"].plug_amount + brix["training"].plug_amount
    # no peer and no allowance: needs estimate, never an invented number
    raw = package()
    for b in raw["bids"]:
        b["lines"] = [x for x in b["lines"] if x["id"] != "training"]
    b = rank(run(raw), "Brix")
    assert b.leveled_cost is None and not b.awardable
    assert next(c for c in b.scope if c.item_id == "training").plug_basis == "needs_estimate"
    raw["allowances"] = [{"item_id": "training", "amount": "5000", "evidence": ev("Buyer budget", 4, "Training allowance 5,000")}]
    b = rank(run(raw), "Brix")
    cell = next(c for c in b.scope if c.item_id == "training")
    assert cell.plug_basis == "buyer_allowance" and cell.plug_amount == 5000 and b.leveled_cost is not None


def test_hidden_exclusions_and_conditions_are_cited_to_document_page_line():
    a = run(package())
    hidden = next(f for f in a.findings if f.vendor == "Brix" and f.category == "hidden_exclusion")
    assert hidden.evidence[0].document == "Brix proposal" and hidden.evidence[0].page == 2 and hidden.evidence[0].line == 17
    assert "p. 2, l. 17" in hidden.citations[0]
    assert {"short_validity", "escalation", "fx", "warranty_difference"} <= cats(a, "Cobalt")
    assert {"payment_terms", "price_expired"} <= cats(a, "Echo")
    assert any("capped at 10%" in f.message for f in a.findings if f.vendor == "Apex" and f.category == "liquidated_damages")
    assert all(f.citations for f in a.findings)


def test_math_error_expiry_and_fx_are_checked_and_cited():
    a = run(package())
    delta = rank(a, "Delta")
    assert delta.repriced_subtotal == Decimal("452000") and not delta.awardable
    f = next(f for f in a.findings if f.vendor == "Delta" and f.category == "arithmetic")
    assert "452000" in f.message and "446000" in f.message
    echo = rank(a, "Echo")
    assert not echo.awardable and any("expired" in b for b in echo.blockers)
    cobalt = rank(a, "Cobalt")
    assert cobalt.leveled_cost == Decimal("460000") * Decimal("1.08") and cobalt.awardable
    fx = next(f for f in a.findings if f.vendor == "Cobalt" and f.category == "fx")
    assert any("ECB reference rate" in c for c in fx.citations)


def test_clarifications_are_per_bidder_and_cite_the_source():
    a = run(package())
    assert any("Reconcile the arithmetic" in c for c in a.clarifications["Delta"])
    assert any("new validity date" in c for c in a.clarifications["Echo"])
    assert any("Price the item" in c and "Freight by others" in c for c in a.clarifications["Brix"])
    assert any("escalation" in c for c in a.clarifications["Cobalt"])


def test_cheaper_blocked_bid_means_no_award_until_clarified():
    raw = package()
    echo = raw["bids"][4]
    for item, price in zip(echo["lines"], (380000, 9000, 18000, 4000)):
        item["extended_price"] = str(price)
        item["evidence"]["quote"] = f"{item['id']}: {price}"
    echo["quoted_subtotal"] = "411000"
    echo["subtotal_evidence"]["quote"] = "Total quoted price 411000 USD"
    a = run(raw)
    assert a.decision == "no_award_until_resolved" and a.recommended_vendor is None
    assert a.runner_up == "Apex" and any(c.startswith("Echo:") for c in a.no_award_conditions)
    assert a.needs_human and any("Echo" in r.text for r in a.reasons)
    assert all(r.citations for r in a.reasons)


def test_gap_within_uncertainty_needs_human():
    raw = package()
    cobalt = raw["bids"][2]
    cobalt["clauses"] = []
    cobalt["quoted_subtotal"] = "413000"  # 413,000 EUR x 1.08 = 446,040 USD vs Apex 445,000
    cobalt["subtotal_evidence"]["quote"] = "Total quoted price 413000 EUR"
    for item, price in zip(cobalt["lines"], (395000, 9000, 5000, 4000)):
        item["extended_price"] = str(price)
        item["evidence"]["quote"] = f"{item['id']}: {price}"
    a = run(raw)
    # Inside the decision band the award is held, not recommended with a caveat.
    assert a.decision == "no_award_until_resolved" and a.recommended_vendor is None
    assert a.needs_human and any("too close to call given open items" in r.lower() for r in a.needs_human_reasons)
    assert a.cost_gap is not None and abs(a.cost_gap) <= a.uncertainty_band


def test_tool_output_is_backward_compatible_and_adds_award():
    client = TestClient(app)
    data = client.post("/api/tools/level-bids", json=copy.deepcopy(package())).json()
    for key in ("requirements", "reviews", "comparable_vendors_by_price", "confidence", "confidence_basis", "needs_human", "limitations"):
        assert key in data
    assert data["award"]["decision"] == "award" and data["award"]["recommended_vendor"] == "Apex"
    old = client.post("/api/tools/level-bids", json=client.get("/api/samples/commercial-bids").json()).json()
    assert old["comparable_vendors_by_price"] == ["Barton", "Cinder"] and old["award"]["ranking"]


def test_tco_and_npv_reuse_existing_calculators():
    basis = {"tax": "excluded", "freight": "included", "duties": "included"}
    raw = package(lifecycle_years=10, lifecycle_usage_basis="8000 h/yr", required_basis=basis,
                  planning_discount={"annual_rate": "0.08", "evidence": ev("Buyer finance", 1, "WACC 8%")})
    for b, energy in zip(raw["bids"], (10000, 30000, 10000, 10000, 10000)):
        d = b["vendor"] + " proposal"
        cost = lambda label, amount: {"amount": str(amount), "evidence": ev(d, 9, f"{label} {amount}")}
        b["terms"] = {"basis": basis, "basis_evidence": ev(d, 2, "Taxes excluded; freight and duties included"),
                      "pricing": "firm", "pricing_evidence": ev(d, 2, "Prices are firm"),
                      "payments": [{"due_date": "2027-02-01", "percent": "50", "evidence": ev(d, 4, "50% at order")},
                                   {"due_date": "2027-08-01", "percent": "50", "evidence": ev(d, 4, "50% at delivery")}],
                      "lifecycle": {"annual_energy": cost("Energy", energy), "annual_maintenance": cost("Maintenance", 5000),
                                    "annual_other_operation": cost("Other", 0), "end_of_life": cost("Disposal", 0),
                                    "usage_basis": "8000 h/yr"}}
    a = run(raw)
    apex = rank(a, "Apex")
    assert a.comparison_basis == "tco" and apex.tco_total > apex.leveled_cost and apex.npv_total is not None
