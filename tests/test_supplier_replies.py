from datetime import date

import pytest

from pharos.quote_intake import ExpediteIntake
from pharos.supplier_replies import ReassessQuote, SupplierReply, reassess_supplier_reply

PRIOR = "On-site readiness: Week 14\nExpedite premium: USD 500.00\nValid through: 2027-02-01\nConditions: None"
HEADER = "Revision of: V-510\nPO line: P-9\nQuote status: "
REVISED = PRIOR.replace("Week 14", "Weeks 12–13").replace("USD 500.00", "USD 600.00")


def reassess(text, *, received_on=date(2026, 12, 8), as_of=date(2026, 12, 10), prior=PRIOR):
    return reassess_supplier_reply(ReassessQuote(
        prior_quote_id="V-510",
        prior_quote=ExpediteIntake(source="original.txt", line_id="P-9", text=prior),
        prior_received_on=date(2026, 12, 7),
        reply=SupplierReply(source="reply.txt", text=text, received_on=received_on),
        decision_as_of=as_of,
    ))


def test_replacement_cites_original_reply_and_reassesses_only_changed_terms():
    result = reassess(HEADER + "Replacement\n" + REVISED)
    assert result.status == "revised_for_review"
    assert result.prior_status == "suppressed_pending_review"
    assert result.changed_terms == ["on_site_weeks", "premium"]
    assert result.review_option["new_week_conservative"] == 13
    assert result.citations["readiness"].line == 4
    assert result.citations["premium"].quote == "Expedite premium: USD 600.00"
    assert result.citations["premium"].sha256 == result.reply_document_sha256
    assert result.prior_document_sha256 != result.reply_document_sha256


@pytest.mark.parametrize("suffix", [
    "Replacement\n" + REVISED.replace("None", "factory approval"),
    "Replacement\n" + REVISED.replace("Valid through: 2027-02-01\n", ""),
    "Replacement\n" + REVISED + "\nWe still need dispatch clearance.",
    "Replacement\n" + REVISED + "\nQuote status: Withdrawn",
    "Replacement\n" + REVISED + "\n--- Original Message ---\n" + PRIOR,
    "Replacement\n" + REVISED.replace("2027-02-01", "2026-12-09"),
    "Replacement\n" + REVISED + "\nCommitted on-site delivery: Week 2",
    "Withdrawn\nWe may reinstate this depending on demand.",
    "Withdrawn unless told otherwise",
    "Possibly ready sooner",
])
def test_ambiguous_conditional_or_expired_msgs_hold_without_an_option(suffix):
    result = reassess(HEADER + suffix)
    assert result.status == "hold"
    assert result.prior_status == "suppressed_pending_review"
    assert result.review_option is None


def test_withdrawal_requires_review_and_never_exposes_a_candidate():
    result = reassess(HEADER + "Withdrawn")
    assert result.status == "withdrawal_for_review"
    assert result.prior_status == "suppressed_pending_review"
    assert result.citations["quote status"].quote == "Quote status: Withdrawn"
    assert result.review_option is None


@pytest.mark.parametrize("text", [
    HEADER.replace("P-9", "P-8") + "Withdrawn",
    HEADER.replace("V-510", "V-511") + "Withdrawn",
    "On Tue someone wrote:\n" + HEADER + "Withdrawn",
    "PO line: P-8\n" + HEADER + "Withdrawn",
])
def test_no_update_for_unlinked_or_historical_reply(text):
    result = reassess(text)
    assert result.status == "not_applied"
    assert result.prior_status == "not_reassessed"
    assert result.review_option is None


@pytest.mark.parametrize("received_on", [date(2026, 12, 1), date(2026, 12, 7), date(2026, 12, 11)])
def test_cannot_verify_order_or_apply_a_future_reply(received_on):
    assert reassess(HEADER + "Withdrawn", received_on=received_on).status == "hold"
