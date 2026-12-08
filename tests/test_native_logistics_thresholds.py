import pytest
from helpers import docs

from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store

ALT = """Model: TR-1
Rated capacity: 2,500 kVA
Rated capacity: 2,501 kVA
Overall dimensions (L x W x H): 2,100 x 1,500 x 2,200 mm
Heaviest shipping section: 3,000 kg
Total weight: 3,150 kg
Total losses: 12.0 kW
"""
HANDLING = "Rigging and handling equipment weight per lift: 0 kg"


def _input(rows, *others):
    return CaseInput(documents=docs(alternate=ALT, logistics="\n".join((*rows, *others, HANDLING))))


@pytest.mark.parametrize(
    ("field", "finding", "higher", "lower", "threshold", "others"),
    [
        ("elevator_capacity_kg", "weight:elevator", "Freight elevator capacity: 3,001 kg",
         "Freight elevator capacity: 2,999 kg", 3000, ()),
        ("slab_limit_kg_m2", "weight:slab", "Floor loading limit: 1,001 kg/m2",
         "Floor loading limit: 999.5 kg/m2", 1000,
         ()),
        ("door_width_mm", "dims:door", "Door clear width: 1,501 mm",
         "Door clear width: 1,499 mm", 1500, ("Door clear height: 2,500 mm",)),
        ("door_height_mm", "dims:door", "Door clear height: 2,201 mm",
         "Door clear height: 2,199 mm", 2200, ("Door clear width: 1,800 mm",)),
        ("ceiling_clearance_mm", "dims:ceiling", "Ceiling clearance: 2,201 mm",
         "Ceiling clearance: 2,199 mm", 2200, ()),
        ("cooling_capacity_kw", "heat:cooling", "Room cooling capacity: 12.01 kW",
         "Room cooling capacity: 11.99 kW", 12, ()),
    ],
)
def test_close_hard_limits_abstain_in_screen_and_recovery(field, finding, higher, lower, threshold, others):
    # The same equipment really does clear the higher limit and fail the lower one.
    for row, expected in ((higher, "cleared"), (lower, "conclusive")):
        screen = core.screen_consequences(_input([row], *others), Store(":memory:"))
        assert next(f for f in screen.findings if f.key == finding).label == expected

    for rows in ([higher, lower], [lower, higher]):
        inp = _input(rows, *others)
        with core.prepare_case(inp, Store(":memory:")) as ctx:
            value = ctx.constraints[field]
            assert value.status == "conflicting" and value.value is None
            low, high = sorted(row["value"] for row in value.detail["candidates"])
            assert low < threshold < high
            assert [(ev.quote, ev.verified) for ev in value.evidence] == [(row, True) for row in rows]
        for tool in (core.screen_consequences, core.decide_and_ask):
            result = tool(inp, Store(":memory:"))
            assert not any(f.key == finding for f in result.findings)
            if field in {"elevator_capacity_kg", "ceiling_clearance_mm"}:
                assert any("conflicting sourced limits" in item for item in result.missing_project_facts)


def test_equal_mixed_unit_limits_and_nonlogistics_nominal_dedup_still_work():
    rows = [
        "Freight elevator capacity: 3,600 kg",
        "Freight elevator capacity: 3.6 t",
        "Door clear width: 58 in",
        "Door clear width: 1,473.2 mm",
    ]
    inp = _input(rows, "Door clear height: 2,500 mm")
    with core.prepare_case(inp, Store(":memory:")) as ctx:
        for field, expected in (("elevator_capacity_kg", 3600), ("door_width_mm", 1473.2)):
            value = ctx.constraints[field]
            assert value.status == "documented" and value.value == pytest.approx(expected)
            assert len(value.evidence) == 2
        rated = ctx.f("alternate", "rated_kva")
        assert rated.status == "documented" and rated.value == 2500
        assert len(rated.evidence) == 2

    result = core.screen_consequences(inp, Store(":memory:"))
    assert next(f for f in result.findings if f.key == "weight:elevator").label == "cleared"
