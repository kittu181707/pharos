from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from helpers import SCHEDULE, run
from pharos.api import app
from pharos.bids import BidLevelRequest, level_bids
from pharos.stages import Stage, assess_stage_path

SAMPLE = Path(__file__).resolve().parents[1] / "samples/buyer/commercial-bids.json"


def test_level_bids_surfaces_scope_plug_arithmetic_expiry_and_fx_holds():
    client = TestClient(app)
    example = client.get("/api/samples/commercial-bids").json()
    result = client.post("/api/tools/level-bids", json=example)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["comparable_vendors_by_price"] == ["Barton", "Cinder"]
    assert 0 <= data["confidence"] <= 1 and data["confidence_basis"]
    assert data["needs_human"] and data["limitations"]
    offers = {r["bid"]["vendor"]: r for r in data["reviews"]}
    assert offers["Aster"]["rows"]["freight"]["status"] == "excluded"
    assert Decimal(offers["Aster"]["planning_total"]) == 115500
    assert len(offers["Aster"]["rows"]["freight"]["plug_sources"]) == 2
    assert offers["Aster"]["comparable_subtotal"] is None
    assert Decimal(offers["Dover"]["subtotal_difference"]) == 7000
    assert "validity" in offers["Elm"]["holds"][0] and "currency" in offers["Elm"]["holds"][1]


def test_an_alternate_or_wrong_quantity_does_not_supply_a_peer_plug():
    data = json.loads(SAMPLE.read_text(encoding="utf-8"))
    data["bids"][1]["lines"][1]["quantity"] = "2"
    data["bids"][2]["lines"][1]["status"] = "alternate"
    result = level_bids(BidLevelRequest.model_validate(data))
    assert result.comparable_vendors_by_price == []
    assert result.reviews[0].planning_total is None
    assert result.reviews[2].rows["freight"].status == "alternate"


def stage(key, weeks, *parents):
    return {"id": key, "duration": {"value": weeks, "source": f"schedule {key}"}, "depends_on": list(parents)}


def test_post_handoff_dependencies_include_float_and_drive_exposure():
    raw = [stage("test", 2, "rig", "wiring"), stage("wiring", 4), stage("rig", 6)]
    plan = assess_stage_path([Stage.model_validate(s) for s in raw])
    assert plan.weeks_after_handoff == 8
    assert plan.confidence == 1.0 and plan.confidence_basis and plan.limitations
    assert plan.needs_human == []
    assert plan.critical_stage_ids == ["rig", "test"]
    assert next(r for r in plan.stages if r.id == "wiring").float_weeks == 2
    schedule = copy.deepcopy(SCHEDULE)
    schedule["milestone"] = {"name": "Energization", "post_handoff_stages": raw}
    schedule["delay_cost_per_week"] = {"basis": "flat_uncapped_per_late_week", "milestone": "Energization",
                                       "due_week": 85, "amount": 1000, "currency": "USD", "source": "Contract"}
    res, _ = run(schedule=schedule, target=2)
    assert res.stage_path.weeks_after_handoff == 8
    assert res.options[0]["delay_exposure"]["baseline_completion_week"] == 90


@pytest.mark.parametrize(("raw", "error"), [
    ([stage("x", 1, "y"), stage("y", 1, "x")], "cycle"),
    ([stage("x", 1, "y")], "unknown"),
    ([stage("x", 1), stage("x", 2)], "unique"),
])
def test_bad_stage_graphs_are_rejected(raw, error):
    with pytest.raises(ValueError, match=error):
        assess_stage_path([Stage.model_validate(s) for s in raw])


def test_stage_paths_match_exhaustive_enumeration():
    import random
    from functools import cache

    rng = random.Random(173)
    for _ in range(250):
        durations = [rng.randint(0, 12) for _ in range(rng.randint(1, 14))]
        parents = [[j for j in range(i) if rng.random() < 0.35] for i in range(len(durations))]

        @cache
        def walk(node):
            if not parents[node]:
                return [((node,), durations[node])]
            return [(path + (node,), length + durations[node])
                    for parent in parents[node] for path, length in walk(parent)]

        paths = [trace for index in range(len(durations)) for trace in walk(index)]
        longest = max(length for _, length in paths)
        critical = {str(i) for path, length in paths if length == longest for i in path}
        order = list(range(len(durations)))
        rng.shuffle(order)
        stages = [Stage.model_validate(stage(str(i), durations[i], *map(str, parents[i]))) for i in order]
        result = assess_stage_path(stages)
        assert result.weeks_after_handoff == longest
        assert set(result.critical_stage_ids) == critical
