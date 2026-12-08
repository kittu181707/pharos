"""Regression tests for two decision-contract rules in pharos/decide.py.

1. An alternate that does not state %Z, where neither the spec nor the original documents %Z, is a
   verify-before-release item rather than a blocking option condition.
2. When every improving option is on a compliance hold, the best held option is still reported as the
   schedule plan, but it does not drive the headline, next call or buyer plan.

Values and names are invented; they mirror only the shape of the public-records cases.
"""
from __future__ import annotations

import base64
import io

import pytest
from helpers import docs, run
from pypdf import PdfWriter

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

TX_SPEC = "Bid 77-12 item 3. Four 150 kVA pad-mount transformers. Rated capacity: not less than 150 kVA."
TX_ORIGINAL = ("Vendor: Harlow Electric Supply\nRated capacity: 150 kVA.\n"
               "Lead time: 28 weeks after purchase order.\nLot total: USD 31,200.00.")
TX_ALTERNATE = ("Vendor: Quickline Electric\nRated capacity: 150 kVA.\n"
                "On-site delivery lead time: 15-17 weeks after purchase order.\nLot total: USD 32,050.00.")

SG_SPEC = ("Harbor County bid 31-08. Pad-mounted switchgear lot. "
           "Detailed technical schedule not included in the tabulation.")
SG_ORIGINAL = "Vendor: Harlow Electric Supply\nDelivery lead time: 20-24 weeks. The evaluation reference uses week 24."
SG_ALTERNATE = "Vendor: Ridgeway Supply\nOn-site delivery lead time: 13-15 weeks from purchase order."


def _schedule(item: str, name: str, baseline: int, need: int, cost: float) -> dict:
    return {
        "milestone": {"name": f"{name} receiving", "install_test_weeks": 0,
                      "required_handoff_week": {"value": need, "source": "Modeled cutoff"}},
        "order_release_week": 0,
        "substituted_item": item,
        "items": [{"id": item, "name": name, "baseline_arrival_week": baseline, "vendor": "Harlow Electric Supply"}],
        "substitution_cost": {"amount": cost, "currency": "USD", "source": "Bid tab, difference of lot totals"},
    }


def _transformer_case(original: str = TX_ORIGINAL):
    result, _ = run(alt=TX_ALTERNATE, spec=TX_SPEC, original=original,
                    schedule=_schedule("TX-9", "150 kVA transformer lot", 28, 20, 850), target=9)
    return result


def _impedance_findings(result):
    return [f for f in result.findings if f.key == "electrical:impedance"]


def test_unanchored_missing_impedance_is_a_release_check_not_a_switch_blocker():
    result = _transformer_case()
    assert result.buyer_action == "switch"
    assert result.buyer_plan_id == "substitute"
    assert [f.label for f in _impedance_findings(result)] == ["not_stated"]
    assert any("impedance" in q.lower() for q in result.vendor_questions)
    assert any(c.lower().startswith("verify before release") and "impedance" in c.lower() for c in result.conditions)


def test_missing_impedance_still_blocks_when_the_original_documents_it():
    original = TX_ORIGINAL.replace("Rated capacity: 150 kVA.", "Rated capacity: 150 kVA.\nImpedance (%Z): 2.10 %")
    result = _transformer_case(original)
    assert result.buyer_action != "switch"
    assert result.buyer_plan_id is None
    assert [f.label for f in _impedance_findings(result)] == ["not_stated"]
    assert any("impedance" in q.lower() for q in result.vendor_questions)
    assert not any(c.lower().startswith("verify before release") for c in result.conditions)


@pytest.mark.parametrize("reference_issue", ["conflicting values", "could not read"])
def test_missing_alternate_impedance_holds_purchase_when_reference_is_unresolved(reference_issue):
    documents = docs(spec=TX_SPEC, alternate=TX_ALTERNATE)
    if reference_issue == "conflicting values":
        original = TX_ORIGINAL + "\nImpedance (%Z): 2.10 %\nImpedance (%Z): 5.00 %"
        documents.extend(docs(original=original))
    else:
        pdf = PdfWriter()
        pdf.add_blank_page(width=100, height=100)
        content = io.BytesIO()
        pdf.write(content)
        documents.append(DocumentInput(role="original", name="original.pdf",
                                       content_base64=base64.b64encode(content.getvalue()).decode("ascii")))

    result = core.decide_and_ask(CaseInput(
        documents=documents,
        project_facts={"schedule": _schedule("TX-9", "150 kVA transformer lot", 28, 20, 850)},
        recovery_target_weeks=9,
    ), Store(":memory:"))

    assert result.buyer_action == "ask" and result.buyer_plan_id is None
    assert result.schedule_answer == "conditional"
    assert result.best_schedule_plan is not None
    assert result.best_schedule_plan.recovery_weeks_conservative == 11
    finding, = _impedance_findings(result)
    assert finding.label == "needs_engineer" and reference_issue in finding.summary
    assert finding.follow_up.question in result.engineer_questions
    assert result.next_call == {"party": "Engineer of record", "why": finding.follow_up.question}


def test_compliance_held_substitute_is_reported_for_schedule_only():
    result, _ = run(alt=SG_ALTERNATE, spec=SG_SPEC, original=SG_ORIGINAL,
                    schedule=_schedule("SG-2", "Switchgear lot", 24, 13, 21000), target=11)
    substitute = next(o for o in result.options if o["id"] == "substitute")
    assert substitute["target_status"] == "compliance_hold"
    assert substitute["eligible_for_recommendation"] is False

    plan = result.best_schedule_plan
    assert plan is not None and plan.option_id == "substitute"
    assert plan.recovery_weeks_best == 11
    assert plan.recovery_weeks_conservative == 9

    assert result.buyer_plan_id is None
    assert result.buyer_action == "ask"
    # The hold keeps its own headline and next call instead of the schedule plan's.
    assert "compliance hold" in result.headline.lower()
    assert "substitution plan" not in result.headline.lower()
    assert result.next_call is not None
    assert "requirements" in result.next_call["why"].lower()
    assert "lead time" not in result.next_call["why"].lower()


def test_unscheduled_in_stock_offer_asks_for_committed_on_site_delivery():
    result, _ = run(alt="Vendor: Ridgeway Supply\nStatus: in stock.\nRated capacity: 150 kVA.",
                    spec=TX_SPEC, original=TX_ORIGINAL,
                    schedule=_schedule("TX-9", "150 kVA transformer lot", 28, 20, 850), target=9)
    assert result.buyer_action == "ask"
    assert result.next_call and "committed on-site delivery date" in result.next_call["why"]
    assert "order placement or from approved drawings" in result.next_call["why"]
