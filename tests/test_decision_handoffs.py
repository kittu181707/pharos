from __future__ import annotations

from copy import deepcopy

from helpers import BASE_ALT, SCHEDULE, run

SPEC = """Buyer specification
Rated power not less than 2,500 kVA
Primary voltage 13,800 V
Secondary voltage 480 V
Impedance 5.0 % (tolerance +/-7.5 %)
Winding connection delta-wye
Total losses maximum 13 kW
Total weight maximum 7,000 kg
Heaviest shipping section maximum 3,100 kg
"""
SITE_LOGISTICS = """Freight elevator capacity 3,600 kg
Gross lift 3,300 kg including rigging
Rigging and handling equipment weight per lift 300 kg
Slab limit 3,000 kg/m2
Door width 2,400 mm
Door height 2,600 mm
Ceiling clearance 3,000 mm
Cooling capacity 30 kW
"""


def decide(**kwargs):
    kwargs.setdefault("spec", SPEC)
    kwargs.setdefault("original", BASE_ALT.replace("Model: TV-1", "Model: TV-OLD").replace("30 weeks ARO", "82 weeks ARO"))
    kwargs.setdefault("logistics", SITE_LOGISTICS)
    kwargs.setdefault("target", 2)
    return run(**kwargs)[0]


def test_unstated_alternate_lead_time_calls_the_named_supplier():
    result = decide(alt=BASE_ALT.replace("Lead time: 30 weeks ARO\n", ""))
    assert result.answer == "needs_data"
    assert result.next_call["party"] == "Test Vendor (synthetic)"
    assert "lead time" in result.next_call["why"].lower()


def test_unrequired_dimensions_are_a_release_check_not_a_schedule_hold():
    alt = BASE_ALT.replace("Overall dimensions (L x W x H): 2,100 x 1,500 x 2,200 mm\n", "")
    result = decide(alt=alt)
    assert result.buyer_action == "switch" and result.buyer_plan_id == "substitute"
    assert result.recommended_option_id is None
    assert result.next_call["party"] == "Test Vendor (synthetic)"
    assert "dimensions" in result.next_call["why"].lower()


def test_alternative_route_followup_names_the_cited_rigging_supplier():
    schedule = deepcopy(SCHEDULE)
    schedule["items"][1]["arrival_week"] = 20
    schedule["alternate_routes"] = [{
        "description": "mobile crane through the roof hatch",
        "ready_week": 34,
        "source": "Quote CR-88, Summit Rigging",
    }]
    schedule["remediation"] = [{
        "description": "roof hatch removal and reinstatement",
        "weeks": 4,
        "cost": {"amount": 19000, "currency": "USD", "source": "Quote CR-88, Summit Rigging"},
    }]
    logistics = "Freight elevator capacity 3,000 kg\nRigging and handling equipment weight per lift 300 kg\n"
    result = decide(logistics=logistics, schedule=schedule)
    assert result.best_schedule_plan.option_id == "substitute"
    assert result.buyer_action == "ask" and result.buyer_plan_id is None
    assert result.next_call["party"] == "Summit Rigging"
    assert "week 38" in result.next_call["why"]
