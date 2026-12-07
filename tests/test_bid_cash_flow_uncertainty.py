from decimal import Decimal

from pharos.bids import BidLevelRequest, level_bids


BASIS = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}


def evidence(quote, page=2):
    return {"document": "Synthetic supply quotation Q117 revision B", "page": page, "quote": quote}


def milestone(due, share, quote, page=2):
    return {"due_date": due, "percent": share, "evidence": evidence(quote, page)}


def review(payments, subtotal="185403.61"):
    item = {
        "id": "pumps", "item": "Pump skid lot", "quantity": 1, "unit": "lot",
        "evidence": evidence("One completed pump skid lot", 1),
    }
    bid = {
        "vendor": "Fixture Vendor", "currency": "USD", "quoted_subtotal": subtotal,
        "subtotal_evidence": evidence(f"Subtotal before tax: {subtotal}", 1),
        "valid_through": "2027-03-15", "validity_evidence": evidence("Price valid through March 15, 2027.", 1),
        "lines": [
            {"id": "pumps", "status": "included", "quantity": 1, "unit": "lot", "extended_price": subtotal,
             "evidence": evidence(f"One pump skid lot, extended price {subtotal}", 1)},
        ],
        "terms": {"basis": BASIS, "basis_evidence": evidence("Tax excluded; freight included; no duty."),
                  "pricing": "firm", "pricing_evidence": evidence("Firm net price."), "payments": payments},
    }
    runner_up = {**bid, "vendor": "Fixture Runner-up", "terms": {**bid["terms"], "payments": []}}
    request = BidLevelRequest.model_validate({
        "bids": [bid, runner_up], "requirements": [item], "currency": "USD",
        "decision_as_of": "2027-02-10", "required_basis": BASIS,
    })
    return level_bids(request).reviews[0]


def test_duplicate_same_excerpt_cannot_manufacture_full_payment_schedule():
    same = "Site delivery billing release: 30% due 2027-03-08."
    evaluated = review([
        milestone("2027-03-08", "30", same),
        milestone("2027-03-08", "30.0", "Site delivery billing  release: 30% due 2027-03-08."),
        milestone("2027-04-01", "40", "Final acceptance billing release: 40% due 2027-04-01."),
    ])
    assert evaluated.payment_cash_flow == []
    assert any("duplicate" in note for note in evaluated.commercial_notes)
    assert evaluated.comparable_subtotal == Decimal("185403.61") and not evaluated.holds


def test_same_day_distinct_installments_are_preserved_and_cents_not_input_order_dependent():
    payments = [
        milestone("2027-03-08", "25", "Mechanical shipment: 25% due 2027-03-08."),
        milestone("2027-03-08", "25", "Controls shipment: 25% due 2027-03-08."),
        milestone("2027-04-01", "50", "Final acceptance: 50% due 2027-04-01."),
    ]
    raw = review(payments, subtotal="100.02")
    permuted = review(list(reversed(payments)), subtotal="100.02")
    assert raw.payment_cash_flow == permuted.payment_cash_flow
    assert [item.subtotal_share for item in raw.payment_cash_flow] == [
        Decimal("25.01"), Decimal("25.00"), Decimal("50.01"),
    ]
    assert "Controls shipment" in raw.payment_cash_flow[0].evidence.quote
    assert len(raw.payment_cash_flow) == 3 and not raw.commercial_notes


def test_past_quote_date_preserves_evidence_without_claiming_payment_status():
    evaluated = review([
        milestone("2027-02-04", "30", "Release deposit: 30% due February 4."),
        milestone("2027-02-10", "20", "Progress invoice: 20% due February 10."),
        milestone("2027-03-08", "50", "Shipment milestone: 50% due March 8."),
    ])
    assert len(evaluated.payment_cash_flow) == 3
    assert sum(item.subtotal_share for item in evaluated.payment_cash_flow) == Decimal("185403.61")
    assert any("status is unknown" in note and "outstanding balance" in note for note in evaluated.commercial_notes)
    today_and_after = review([
        milestone("2027-02-10", "20", "Progress invoice: 20% due February 10."),
        milestone("2027-03-08", "80", "Shipment milestone: 80% due March 8."),
    ])
    assert not today_and_after.commercial_notes
