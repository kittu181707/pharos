import json

import pytest

from helpers import BASE_ALT, docs
from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store
from test_exposure import PREMIUM, TERM
from test_options_ranking import LOG, ORIG, SPEC, opt, sched

KEY = "delay_cost_per_week"


def _run(facts, native=True):
    schedule = sched(**{KEY: TERM, "substitution_cost": PREMIUM})
    return core.decide_and_ask(CaseInput(
        documents=docs(alternate=BASE_ALT, original=ORIG, spec=SPEC, logistics=LOG,
                       schedule=json.dumps(schedule) if native else None),
        project_facts=facts if native else {"schedule": schedule, **facts},
        recovery_target_weeks=2,
    ), Store(":memory:"))


@pytest.mark.parametrize("facts", [
    {KEY: {**TERM, "amount": 60000, "due_week": 88}},
    {"schedule": {KEY: {**TERM, "amount": 60000, "due_week": 88}}},
    {KEY: {**TERM, "currency": "EUR"}},
    {KEY: {**TERM, "basis": "flat_capped_per_late_week", "cap": 1000}},
    {KEY: None},
    {KEY: TERM, "schedule": {KEY: {**TERM, "due_week": 88}}},
])
def test_disputed_uploaded_delay_term_blocks_financial_values_and_purchase(facts):
    result = _run(facts)
    assert result.schedule_answer == "met" and result.substitute_recovery_weeks == 2
    assert result.best_schedule_plan.option_id == "substitute"
    assert result.buyer_action == "ask"
    assert result.buyer_plan_id is None and result.recommended_option_id is None
    exposure = opt(result, "substitute")["delay_exposure"]
    assert set(exposure) == {"status", "reason"} and exposure["status"] == "needs_data"
    assert "schedule.txt" in exposure["reason"] and "caller-supplied" in exposure["reason"]
    assert exposure["reason"] in result.missing_project_facts


@pytest.mark.parametrize("facts,native", [
    ({}, True),
    ({KEY: dict(TERM), "schedule": {KEY: dict(TERM)}}, True),
    ({}, False),
])
def test_ordinary_terms_keep_existing_delay_math(facts, native):
    result = _run(facts, native)
    assert result.buyer_action == "keep" and result.schedule_answer == "met"
    exposure = opt(result, "substitute")["delay_exposure"]
    assert exposure["baseline_exposure"] == 25000
    assert exposure["best"]["net_benefit"] == -5000


def test_facts_only_can_supply_a_distinct_explicit_term():
    result = _run({KEY: {**TERM, "amount": 60000, "due_week": 88}}, native=False)
    assert result.buyer_action == "switch"
    assert opt(result, "substitute")["delay_exposure"]["best"]["net_benefit"] == 90000
