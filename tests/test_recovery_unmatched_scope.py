import json
from pathlib import Path

import pytest

from pharos import core
from pharos.schemas import CaseInput
from pharos.scope import ScopeRequest, level_recovery_quote
from pharos.store import Store


SOURCE = "Supplier Q14 p2: freight is subject to an unpriced surcharge"
REQUIREMENT = {"id": "freight", "item": "Site freight", "source": "Buyer S1"}
INCLUDED = {"id": "freight", "status": "included", "source": "Supplier Q14 p1"}
BASE = {"amount": 70, "currency": "USD", "source": "Supplier Q14 base quote"}


@pytest.mark.parametrize(("status", "wording"), [
    ("qualified", "resolve the supplier qualification"),
    ("included", "whether this extra scope is included"),
    ("excluded", "whether the exclusion affects required scope"),
])
def test_unmatched_supplier_row_never_receives_a_leveled_total(status, wording):
    extra = {"id": "freight-surcharge", "status": status, "source": SOURCE,
             "add_on": {"price": {**BASE, "amount": 10, "source": SOURCE}, "ready_by_quoted_date": True}}
    req = ScopeRequest(requirements=[REQUIREMENT], offers=[INCLUDED, extra], base_price=BASE)
    result = level_recovery_quote(req.requirements, req.offers, req.base_price)
    assert result.incremental_cost is None
    assert result.needs_human
    assert result.coverage == 1  # Buyer-listed coverage does not resolve extra supplier qualifications.
    assert result.unmatched_offers[0].model_dump() == extra
    assert wording in result.issues[0]
    assert result.price_sources == [BASE["source"]]


def test_exact_item_still_levels_without_an_extra_row():
    req = ScopeRequest(requirements=[REQUIREMENT], offers=[INCLUDED], base_price=BASE)
    result = level_recovery_quote(req.requirements, req.offers, req.base_price)
    assert result.incremental_cost == 70
    assert not result.needs_human
    assert result.unmatched_offers == []


def test_recovery_withholds_scope_price_and_promotes_exact_supplier_condition():
    package = Path(__file__).resolve().parents[1] / "samples/buyer/scope-tradeoff"
    schedule = json.loads((package / "schedule.json").read_text())
    delivered = next(option for option in schedule["options"] if option["id"] == "delivered")
    delivered["scope"].append({"id": "freight-surcharge", "status": "qualified", "source": SOURCE})
    decision = core.decide_and_ask(
        CaseInput(package_dir=str(package), project_facts={"schedule": schedule}), Store(":memory:"),
    )
    option = next(item for item in decision.options if item["id"] == "delivered")
    assert option["incremental_cost"] is None
    assert option["scope_reviews"][0]["unmatched_offers"][0]["source"] == SOURCE
    assert any("freight-surcharge" in condition for condition in option["conditions"])
    assert SOURCE in option["next_action"]
