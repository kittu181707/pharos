from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput
from pharos.scope import ScopeRequest, level_recovery_quote
from pharos.store import Store


PACKAGE = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "scope-tradeoff"
REQUIRED = [{"id": "freight", "item": "Site freight", "source": "Buyer S1 p. 1"}]
PRICE = {"amount": 70, "currency": "usd", "source": "Q14 base price"}


def level(offer, price=PRICE):
    request = ScopeRequest(requirements=REQUIRED, offers=offer, base_price=price)
    return level_recovery_quote(request.requirements, request.offers, request.base_price)


def test_scope_reversal_and_target_changes_use_leveled_cost():
    st = Store(":memory:")
    four = core.decide_and_ask(CaseInput(case_id="scope", package_dir=str(PACKAGE)), st)
    by_id = {o["id"]: o for o in four.options}
    choice = by_id[four.recommended_option_id]
    assert choice["quote_ids"] == ["delivered"]
    assert choice["incremental_cost"]["amount"] == 42000 and four.buyer_action == "switch_and_expedite"
    assert by_id["freight-extra"]["incremental_cost"]["amount"] == 46000
    assert by_id["freight-extra"]["scope_reviews"][0]["base_price"]["amount"] == 8000
    assert "FR-8" in by_id["freight-extra"]["scope_reviews"][0]["price_sources"][1]
    assert by_id["tentative"]["incremental_cost"] is None

    six = core.decide_and_ask(CaseInput(case_id="scope", recovery_target_weeks=6, expected_version=1), st)
    assert next(o for o in six.options if o["id"] == six.recommended_option_id)["quote_ids"] == ["freight-extra"]
    assert six.diff.buyer_after.price.amount == 61000
    seven = core.decide_and_ask(CaseInput(case_id="scope", recovery_target_weeks=7, expected_version=2), st)
    assert seven.buyer_action == "ask" and seven.next_call["party"] == "Switchgear vendor"


@pytest.mark.parametrize("status,currency,ready,amount,expected", [
    ("excluded", "USD", True, 30.25, 100.25),
    ("excluded", "USD", False, 30, None),
    ("excluded", "EUR", True, 30, None),
    ("excluded", "USD", True, -30, None),
    ("qualified", "USD", True, 30, None),
])
def test_only_priced_on_time_exclusions_close_scope(status, currency, ready, amount, expected):
    result = level([{
        "id": "freight", "status": status, "source": "Q14 terms",
        "add_on": {"price": {"amount": amount, "currency": currency, "source": "Separate freight"}, "ready_by_quoted_date": ready},
    }])
    assert result.incremental_cost == expected
    assert result.needs_human == (expected is None)
    assert result.coverage == (0 if expected is None else 1)
    assert result.meta.model_calls == 0


def test_silent_scope_produces_a_sourced_question_and_no_total():
    result = level([])
    assert result.findings[0].status == "silent"
    assert result.findings[0].requirement.source == REQUIRED[0]["source"]
    assert result.incremental_cost is None


def test_duplicate_scope_entries_fail_instead_of_hiding_conflict():
    row = {"id": "freight", "status": "included", "source": "Quote p1"}
    with pytest.raises(ValueError, match="only once"):
        level([row, {**row, "status": "excluded"}])


def test_scope_check_applies_to_the_substitute_on_its_own():
    st = Store(":memory:")
    facts = {"schedule": {"scope_requirements": {"T1": REQUIRED}}}
    first = core.decide_and_ask(CaseInput(case_id="alternate", package_dir=str(PACKAGE.parent / "target-tradeoff"),
                                         project_facts=facts, recovery_target_weeks=2), st)
    assert first.buyer_action == "ask"
    substitute = next(o for o in first.options if o["id"] == "substitute")
    assert substitute["incremental_cost"] is None
    assert first.next_call["party"] == "Demonstration Transformers (synthetic)"
    facts["schedule"]["substitution_scope"] = [{"id": "freight", "status": "included", "source": "T-17 page 4"}]
    clarified = core.decide_and_ask(CaseInput(case_id="alternate", project_facts=facts, expected_version=1), st)
    assert clarified.buyer_action == "switch"
    assert clarified.diff.buyer_after.price.amount == 15000
