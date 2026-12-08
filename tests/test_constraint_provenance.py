import pytest

from helpers import docs
from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store

ALT = """Model: TR-1
Heaviest shipping section: 3,000 kg
"""
NO_ADDITIONAL_LOAD = "Rigging and handling equipment weight per lift: 0 kg"


def _input(*capacities, fact):
    return CaseInput(
        documents=docs(alternate=ALT, logistics="\n".join((*capacities, NO_ADDITIONAL_LOAD))),
        project_facts={"elevator_capacity_kg": fact},
    )


@pytest.mark.parametrize(
    ("capacity_rows", "caller_capacity", "document_values"),
    [
        (("Freight elevator capacity: 3,600 kg", "Freight elevator capacity: 2,000 kg"), 4000, [3600, 2000]),
        (("Freight elevator capacity: 3,001 kg",), 2999, [3001]),
    ],
)
def test_elevator_abstains_when_native_capacity_conflicts(capacity_rows, caller_capacity, document_values):
    inp = _input(*capacity_rows, fact=caller_capacity)
    for tool in (core.screen_consequences, core.decide_and_ask):
        result = tool(inp, Store(":memory:"))
        assert not any(f.key == "weight:elevator" for f in result.findings)
        assert any("freight elevator capacity" in item for item in result.missing_project_facts)

    with core.prepare_case(inp, Store(":memory:")) as context:
        cap = context.constraints["elevator_capacity_kg"]
        assert cap.status == "conflicting" and cap.value is None
        assert cap.detail["project_fact"] == caller_capacity
        if len(document_values) > 1:
            assert [row["value"] for row in cap.detail["candidates"]] == document_values
        else:
            assert cap.detail["document"] == document_values[0]
        assert [ev.quote for ev in cap.evidence if ev.role == "logistics"] == list(capacity_rows)
        caller, = [ev for ev in cap.evidence if ev.role == "facts"]
        assert not caller.verified and caller.provenance_kind == "caller_assertion"


@pytest.mark.parametrize(
    ("capacity_rows", "provenance"),
    [
        ((), ["caller_assertion"]),
        (("Freight elevator capacity: 3.6 t",), ["local_document_quote", "caller_assertion"]),
    ],
)
def test_elevator_equality_and_caller_only_fallback(capacity_rows, provenance):
    inp = _input(*capacity_rows, fact=3600)
    result = core.screen_consequences(inp, Store(":memory:"))
    elevator = next(f for f in result.findings if f.key == "weight:elevator")
    assert elevator.label == "cleared"
    assert [ev.provenance_kind for ev in elevator.requirement_evidence] == provenance


def test_conflict_without_optional_detail_is_still_retained():
    from pharos.context import _merge_constraint
    from pharos.schemas import FieldValue

    source = FieldValue(field="elevator_capacity_kg", status="conflicting", unit="kg")
    caller = FieldValue(field="elevator_capacity_kg", status="documented", unit="kg", value=4000)
    merged = _merge_constraint("elevator_capacity_kg", source, caller)
    assert merged.status == "conflicting"
    assert merged.detail == {"project_fact": 4000}
