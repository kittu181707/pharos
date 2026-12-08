import hashlib
from datetime import date

import pytest

from pharos.quote_intake import ExpediteIntake
from pharos.supplier_replies import ReassessQuote, SupplierReply, reassess_supplier_reply

PRIOR = (
    "On-site readiness: Week 14\nExpedite premium: USD 500.00\n"
    "Valid through: 2027-02-01\nConditions: None"
)
REPLACEMENT = (
    "Revision of: V-510\nPO line: P-9\nQuote status: Replacement\n"
    + PRIOR.replace("Week 14", "Weeks 12–13")
)


def _reassess(prior, text=REPLACEMENT):
    return reassess_supplier_reply(ReassessQuote(
        prior_quote_id="V-510", prior_received_on=date(2026, 12, 7),
        prior_quote=ExpediteIntake(source="retained original offer.txt", line_id="P-9", text=prior),
        reply=SupplierReply(source="current reply.txt", text=text, received_on=date(2026, 12, 8)),
        decision_as_of=date(2026, 12, 10),
    ))


@pytest.mark.parametrize("scope", [
    "Scope: This date covers only the first 2 of 5 switchgear cabinets.",
    "Dispatch plan: first shipment only.",
    "Logistics: remaining sections will ship in a later lot.",
    "Delivery remains provisional.",
])
def test_clean_replacement_cannot_turn_prior_partial_or_provisional_scope_into_full_handoff(scope):
    source = PRIOR + "\n" + scope
    result = _reassess(source)
    assert result.status == "hold"
    assert result.prior_status == "suppressed_pending_review" and result.review_option is None
    assert result.changed_terms == ["on_site_weeks"]
    cite = result.citations["prior_scope_qualification"]
    assert cite.line == 5 and cite.quote == scope and cite.document == "retained original offer.txt"
    assert cite.sha256 == hashlib.sha256(source.encode()).hexdigest() == result.prior_document_sha256
    assert result.citations["readiness"].line == 4
    assert result.citations["readiness"].sha256 == result.reply_document_sha256


def test_none_in_replacement_does_not_erase_earlier_sourced_conditions():
    source = PRIOR.replace("None", "Factory release approval still open")
    result = _reassess(source)
    assert result.status == "hold" and result.review_option is None
    assert result.changed_terms == ["on_site_weeks", "conditions"]
    assert result.citations["prior_conditions"].quote == "Conditions: Factory release approval still open"
    assert result.citations["prior_conditions"].sha256 == result.prior_document_sha256


def test_neutral_prior_text_is_not_a_hold_and_withdrawal_still_needs_review():
    neutral = _reassess(PRIOR + "\nThank you for considering our offer.")
    assert neutral.status == "revised_for_review" and neutral.review_option["new_week_conservative"] == 13
    withdrawn = _reassess(PRIOR.replace("None", "Factory release approval"), REPLACEMENT.split("Replacement")[0] + "Withdrawn")
    assert withdrawn.status == "withdrawal_for_review" and withdrawn.review_option is None
