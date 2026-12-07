import copy
import json

import pytest

from helpers import BASE_ALT, SCHEDULE, docs
from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store


def _decide(native, caller, *, target=12):
    return core.decide_and_ask(CaseInput(
        documents=docs(alternate=BASE_ALT, schedule=json.dumps(native) if native is not None else None),
        project_facts={"schedule": caller},
        recovery_target_weeks=target,
    ), Store(":memory:"))


@pytest.mark.parametrize("key", ["items", "milestone"])
def test_caller_cannot_overwrite_uploaded_controlling_schedule(key):
    native = copy.deepcopy(SCHEDULE)
    native["milestone"]["required_handoff_week"] = {"week": 62, "source": "contract milestone"}
    caller = copy.deepcopy(native)
    if key == "items":
        caller["items"][1]["arrival_week"] = 40
    else:
        caller["milestone"]["required_handoff_week"]["week"] = 90

    result = _decide(native, caller)
    assert result.answer == result.schedule_answer == "needs_data"
    assert result.buyer_action == "ask"
    assert result.buyer_plan_id is None and result.substitute_recovery_weeks is None
    assert any(key in entry and "schedule.txt" in entry and "caller-supplied" in entry
               for entry in result.missing_project_facts)


def test_same_inputs_allow_target_update_and_additive_options():
    native = copy.deepcopy(SCHEDULE)
    native["options"] = [{"type": "expedite", "id": "native-sg", "line": "SG", "new_week": 56}]
    caller = {
        "items": copy.deepcopy(native["items"]),
        "options": [{"type": "expedite", "id": "caller-sg", "line": "SG", "new_week": 42}],
        "recovery_target_weeks": 11,
    }
    result = _decide(native, caller, target=14)
    assert result.answer != "needs_data"
    assert result.target_weeks == 14
    assert {row["id"] for row in result.options} >= {"native-sg", "caller-sg"}
    sources = {row["id"]: row["quote_dates"][0]["best"]["source"] for row in result.options
               if row["id"] in {"native-sg", "caller-sg"}}
    assert sources == {"native-sg": "schedule.txt, option native-sg",
                       "caller-sg": "project facts: schedule option (caller-supplied)"}


def test_facts_only_and_corroborated_native_keep_real_controlling_baseline():
    old = _decide(None, SCHEDULE)
    same = _decide(SCHEDULE, copy.deepcopy(SCHEDULE))
    assert old.substitute_recovery_weeks == same.substitute_recovery_weeks == 2
    assert old.schedule_answer == same.schedule_answer == "not_met"


def test_resubmitting_no_conflicting_values_releases_saved_case_hold():
    st = Store(":memory:")
    native = copy.deepcopy(SCHEDULE)
    caller = copy.deepcopy(native)
    caller["items"][1]["arrival_week"] = 40
    blocked = core.decide_and_ask(CaseInput(
        documents=docs(alternate=BASE_ALT, schedule=json.dumps(native)),
        project_facts={"schedule": caller}, recovery_target_weeks=12,
    ), st)
    assert blocked.answer == "needs_data"
    restored = core.decide_and_ask(CaseInput(
        case_id=blocked.case_id, expected_version=blocked.version, project_facts={"schedule": {}},
    ), st)
    assert restored.schedule_answer == "not_met"
    assert restored.substitute_recovery_weeks == 2


@pytest.mark.parametrize("bad", [False, 0, "", {}])
def test_false_like_caller_options_do_not_silently_mean_no_options(bad):
    with pytest.raises(ValueError, match="Schedule options must be lists"):
        _decide(SCHEDULE, {"options": bad})


@pytest.mark.parametrize("replacement", [
    {"new_week": 40},
    {"premium": {"amount": 0, "currency": "USD", "source": "caller"}},
    {"scope": [{"id": "freight", "status": "included", "source": "caller"}]},
])
def test_callers_cannot_reprice_or_improve_existing_native_quote(replacement):
    native = copy.deepcopy(SCHEDULE)
    quote = {"type": "expedite", "id": "native-sg", "line": "SG", "new_week": 56}
    native["options"] = [quote]
    result = _decide(native, {"options": [{**quote, **replacement}]})
    assert result.buyer_action == "ask" and result.schedule_answer == "needs_data"
    assert result.buyer_plan_id is None
    assert any("options" in problem for problem in result.missing_project_facts)
