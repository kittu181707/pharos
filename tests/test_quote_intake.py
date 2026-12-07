from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi.testclient import TestClient

from helpers import BASE_ALT, SCHEDULE, run
from pharos import api, core
from pharos.quote_intake import ExpediteImport, ExpediteIntake, preview_expedite
from pharos.schemas import CaseInput

QUOTE = """From: switchgear@example.test
On-site readiness: Week 77
Expedite premium: USD 5,000.00
Valid through: 2026-12-06
Conditions: None"""


def test_workbench_can_review_and_add_a_quote_after_an_alternate_is_held(monkeypatch):
    _, store = run(alt=BASE_ALT.replace("Lead time: 30 weeks ARO", ""),
                   original=BASE_ALT, schedule=deepcopy(SCHEDULE), target=2, case_id="intake")
    monkeypatch.setattr(core, "_DEFAULT_STORE", store)
    client = TestClient(api.app)
    quote = {"source": "Transformer vendor email", "line_id": "T1", "text": QUOTE}
    draft = client.post("/api/tools/preview-expedite", json=quote)
    assert draft.status_code == 200 and draft.json()["citations"]["premium"]["line"] == 3
    assert draft.json()["confidence"] == 1.0 and draft.json()["needs_human"] == []
    assert draft.json()["limitations"]
    assert store.latest_decision("intake")["version"] == 1
    body = quote | {"expected_version": 1, "decision_as_of": "2026-12-06", "reviewed_full_quote": True}
    applied = client.post("/api/cases/intake/expedites", json=body)
    assert applied.status_code == 200, applied.text
    brief = applied.json()
    assert brief["answer"] == "yes" and brief["buyer_action"] == "expedite"
    assert brief["next_call"]["party"] == "Transformer T1"
    selected = next(o for o in brief["options"] if o["id"] == brief["recommended_option_id"])
    assert selected["incremental_cost"]["amount"] == 5000 and selected["recovery_weeks_conservative"] == 2
    assert selected["quote_intake_evidence"][selected["id"]]["premium"]["quote"] == "Expedite premium: USD 5,000.00"
    assert client.post("/api/cases/intake/expedites", json=body).status_code == 409
    body["expected_version"] = 2
    reopened = client.post("/api/cases/intake/expedites", json=body)
    assert reopened.status_code == 200 and reopened.json()["version"] == 2


@pytest.mark.parametrize(("before", "after", "issue"), [
    ("On-site readiness", "Estimated ship date", "readiness"),
    ("Week 77", "Weeks 79–77", "readiness"),
    ("USD 5,000.00", "USD 5.000,00", "premium"),
    ("USD 5,000.00", "USD 5,000.00 + taxes", "premium"),
    ("2026-12-06", "2026-02-29", "validity"),
    ("None", "", "conditions"),
    ("Week 77", "Week 77\nOn-site readiness: Week 76", "readiness"),
])
def test_ambiguous_quote_terms_are_withheld(before, after, issue):
    result = preview_expedite(ExpediteIntake(source="E1", line_id="T1", text=QUOTE.replace(before, after)))
    assert result.status == "needs_data" and result.option is None and issue in result.issues
    assert result.confidence < 1.0
    assert result.needs_human


def test_expired_and_conditional_imports_cannot_become_firm_purchase_advice():
    brief, store = run(alt=BASE_ALT.replace("Lead time: 30 weeks ARO", ""), target=2)
    base = {"source": "Q-1", "line_id": "T1", "reviewed_full_quote": True}
    expired = core.import_expedite(brief.case_id, ExpediteImport(
        **base, expected_version=1, decision_as_of="2026-12-07", text=QUOTE), store)
    assert expired.buyer_action == "ask"
    assert next(o for o in expired.options if o["type"] == "expedite")["target_status"] == "quote_expired"
    conditional = core.import_expedite(brief.case_id, ExpediteImport(
        **base, expected_version=2, decision_as_of="2026-12-07",
        text=QUOTE.replace("2026-12-06", "2026-12-10").replace("None", "Factory slot subject to confirmation")), store)
    assert conditional.buyer_action == "ask" and conditional.recommended_option_id is not None
    assert "Factory slot" in conditional.next_call["why"]
    rerun = core.decide_and_ask(CaseInput(case_id=brief.case_id, expected_version=3, recovery_target_weeks=4), store)
    assert rerun.recommended_option_id is None


def test_keeps_existing_order_with_documented_handoff_slack():
    schedule = deepcopy(SCHEDULE)
    schedule["milestone"]["required_handoff_week"] = {"value": 84, "source": "Master schedule, week 84"}
    brief, _ = run(alt=BASE_ALT.replace("Lead time: 30 weeks ARO", ""), schedule=schedule)
    assert brief.answer == "needs_data"
    assert brief.buyer_action == "keep" and brief.buyer_plan_id == "keep"
    assert brief.recommended_option_id is None
    assert "2 week(s)" in brief.recommendation and brief.next_call is None


def test_handoff_deadline_can_be_stricter_than_the_requested_recovery():
    schedule = deepcopy(SCHEDULE)
    schedule["items"][0]["arrival_week"] = 90  # the explicit 82-week baseline must take precedence
    schedule["milestone"]["required_handoff_week"] = {"value": 79, "source": "Master schedule"}
    schedule["options"] = [{"type": "expedite", "id": "rush", "line": "T1", "new_week": 77,
                            "premium": {"amount": 5000, "currency": "USD", "source": "Q1"}}]
    brief, _ = run(alt=BASE_ALT.replace("Lead time: 30 weeks ARO", ""), schedule=schedule, target=2)
    rush = next(option for option in brief.options if option["id"] == "rush")
    assert brief.buyer_action == "ask" and rush["recovery_weeks_best"] == 2 and not rush["meets_target"]


def test_open_baseline_condition_blocks_keep_even_with_calendar_slack():
    schedule = deepcopy(SCHEDULE)
    schedule["milestone"]["required_handoff_week"] = {"value": 84, "source": "Master schedule"}
    schedule["items"][1]["baseline_conditions"] = [{"description": "Vendor must confirm switchgear release", "source": "Quote 17"}]
    brief, _ = run(schedule=schedule)
    assert brief.buyer_action == "ask" and brief.recommended_option_id is None
    assert brief.next_call["party"] == "Switchgear vendor"


def test_forwarded_free_form_email_asks_for_terms_before_import():
    brief, store = run(alt=BASE_ALT.replace("Lead time: 30 weeks ARO", ""), target=2)
    email = """Hi, production might pull this forward to the end of May if the factory clears it.
We could probably get the unit on a truck then. Freight is separate and 5k is a ballpark.
Pricing is subject to review on Friday. Do you want us to reserve the slot?
--- Forwarded from the prior discussion ---
We were targeting early June. The production manager still needs to approve the release."""
    quote = {"source": "Forwarded supplier thread", "line_id": "T1", "text": email}
    preview = preview_expedite(ExpediteIntake(**quote))
    assert preview.status == "needs_data"
    assert preview.option is None and preview.citations == {}
    assert set(preview.issues) == {"readiness", "premium", "validity", "conditions"}
    assert len(preview.needs_human) == 4
    with pytest.raises(ValueError, match="Resolve the quote preview issues"):
        core.import_expedite(brief.case_id, ExpediteImport(
            **quote, expected_version=brief.version, decision_as_of="2026-12-06", reviewed_full_quote=True,
        ), store)
    assert store.latest_decision(brief.case_id)["version"] == brief.version


def test_unlabelled_exclusion_blocks_import_even_when_condition_field_says_none():
    source = QUOTE + "\nFreight is excluded and invoiced separately."
    draft = preview_expedite(ExpediteIntake(source="Vendor E1", line_id="T1", text=source))
    assert draft.option is None and "line 6" in draft.issues["conditions"]


def test_forwarded_old_terms_are_not_promoted_to_current_offer():
    source = "FYI, the factory is checking dates.\n--- Forwarded message ---\n" + QUOTE
    draft = preview_expedite(ExpediteIntake(source="Vendor E1", line_id="T1", text=source))
    assert draft.option is None and draft.citations == {} and "forwarded" in draft.issues["readiness"]


def test_labeled_pipe_table_supports_committed_delivery_wording_with_exact_citation():
    source = """| Committed on-site delivery | Week 77 |
| Incremental expedite price | USD 5000 |
| Offer expires on | 2026-12-06 |
| Conditions | None |"""
    draft = preview_expedite(ExpediteIntake(source="Vendor T1", line_id="T1", text=source))
    assert draft.status == "ready_for_review"
    assert draft.citations["readiness"].quote == "| Committed on-site delivery | Week 77 |"
