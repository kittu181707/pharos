import asyncio
import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from examples import amber_procurement_pipeline as amber
from examples.amber_procurement_pipeline import DATA, SamplePackage, run_pipeline
from pharos.pipeline_contracts import SubmittalHold, output_holds, step_needs_human, bid_input, schedule_input, submittal_input


def assert_trace_round_trip(path, trace):
    assert json.loads(path.read_text(encoding="utf-8")) == trace
    for step in trace["steps"]:
        output = step["output"]
        assert isinstance(output, dict)
        assert step["sources"]
        assert all(source.get("source_url") or source.get("document") or source.get("source")
                   for source in step["sources"])
        key = "decision_confidence" if step["tool"] == "decision_brief" else "evidence_confidence"
        assert "confidence" not in step
        assert 0 <= output["confidence"] == step[key] <= 1
        assert output["confidence_basis"]
        assert output["confidence_semantics"] == "evidence_heuristic"
        assert step["needs_human"] == step_needs_human(output)
        assert step["needs_human"] or not output_holds(output)  # never needs_human=false beside a deviation or hold
        assert step["latency_ms"] >= 0
        assert step["derived_from"]
        assert output["meta"]["model_calls"] == 0


def test_amber_pipeline_handoffs(tmp_path):
    path = tmp_path / "amber.json"
    trace = asyncio.run(run_pipeline(path))
    assert trace["hold"] is None, trace["hold"]
    assert [step["tool"] for step in trace["steps"]] == [
        "discover_vendors", "prequalify_vendor", "prequalify_vendor", "level_bids",
        "check_submittal", "assess_delivery_risk", "decision_brief",
    ]
    assert [step["kind"] for step in trace["steps"]] == ["mcp"] * 6 + ["local"]
    assert_trace_round_trip(path, trace)

    discovery, first, second, leveling, technical, delivery, brief = trace["steps"]
    data = SamplePackage.model_validate_json(DATA.read_text(encoding="utf-8"))
    found = discovery["output"]
    for candidate, qualification in zip(found["candidates"], (first, second), strict=True):
        inputs = qualification["inputs"]
        assert inputs["packet"]["legal_name"] == candidate["legal_name"]
        assert inputs["requirements"]["required_category"] == found["request"]["category"]
        assert inputs["requirements"]["required_certifications"] == data.qualification_policy.required_certifications
        assert any(source.get("source_url") == candidate["source_url"] for source in discovery["sources"])

    qualifications = [step["output"] for step in (first, second)]
    passed = [review for review in qualifications if review["status"] == "pass"]
    request = leveling["inputs"]["request"]
    assert [bid["vendor"] for bid in request["bids"]] == [review["vendor"] for review in passed]
    assert request["decision_as_of"] == max(review["as_of"] for review in passed)

    leveled = leveling["output"]
    leading_vendor = leveled["awardable_vendors_by_price"][0]
    leading_review = next(row for row in leveled["reviews"] if row["bid"]["vendor"] == leading_vendor)
    offer = next(offer for offer in data.offers if offer.bid.model_dump(mode="json") == leading_review["bid"])
    assert technical["inputs"]["documents"][1] == offer.submittal.model_dump(mode="json")
    assert technical["inputs"]["offered_model"] == offer.offered_model
    checked = technical["output"]
    assert {row["field"] for row in checked["requirements"]} == {
        "rated_kva", "primary_voltage_v", "secondary_voltage_v", "heat_loss_kw",
    }
    assert all(row["verdict"] == "complies" for row in checked["requirements"])
    assert all(row["requirement_evidence"] and row["submittal_evidence"] for row in checked["requirements"])
    checked_document = next(doc for doc in checked["documents"] if doc["role"] == "alternate")
    assert checked_document["name"] == offer.submittal.name
    line, = delivery["inputs"]["po_lines"]
    assert line["line_id"] == checked["offered_model"]
    assert line["proposed"] == offer.proposed.model_dump(mode="json")

    risk = delivery["output"]
    decision = trace["decision"]
    assert brief["inputs"]["delivery_risk"] == risk
    assert brief["inputs"]["submittal_check"] == checked
    assert decision == brief["output"]
    assert decision["vendor"] == leading_vendor
    assert decision["offered_model"] == checked["offered_model"]
    assert decision["comparable_subtotal"] == leading_review["comparable_subtotal"]
    assert decision["compliance_counts"] == checked["counts"]
    assert decision["baseline_milestone_week"] == risk["baseline"]["milestone_week"] == 18
    assert decision["proposed_milestone_week"] == risk["proposed"]["milestone_week"] == 15
    assert decision["potential_recovery_weeks"] == risk["potential_recovery_weeks"] == 3
    assert decision["recovery_target_status"] == risk["recovery_target_status"] == "met_on_stated_dates"
    assert decision["status"] == "review_required" and decision["needs_human"]
    assert all(source in decision["sources"] for step in trace["steps"][:-1] for source in step["sources"])

    # Change live MCP output to verify that the adapters consume the returned keys.
    reordered = deepcopy(leveled)
    reordered["awardable_vendors_by_price"].reverse()
    other, _ = submittal_input(reordered, data.offers, data.spec)
    assert other.bid.vendor == reordered["awardable_vendors_by_price"][0] != leading_vendor
    del reordered["awardable_vendors_by_price"]
    with pytest.raises(ValidationError, match="awardable_vendors_by_price"):
        submittal_input(reordered, data.offers, data.spec)
    del qualifications[0]["vendor"]
    with pytest.raises(ValidationError, match="vendor"):
        bid_input(qualifications, data.offers, data.bid_requirements, data.currency)
    del checked["offered_model"]
    with pytest.raises(ValidationError):
        schedule_input(checked, data.offers, data.baseline, data.post_handoff_weeks,
                       data.required_handoff_week, data.recovery_target_weeks)


def test_thin_qualification_evidence_holds_pipeline(tmp_path):
    path = tmp_path / "thin.json"
    trace = asyncio.run(run_pipeline(path, thin_evidence=True))
    assert_trace_round_trip(path, trace)
    assert trace["hold"] and trace["decision"] is None
    assert {step["tool"] for step in trace["steps"]} == {"discover_vendors", "prequalify_vendor"}
    thin, = [step for step in trace["steps"] if step["status"] == "needs_data"]
    assert thin["inputs"]["packet"]["certifications"] == []
    assert thin["needs_human"] and thin["output"]["confidence"] < 1
    assert any("ISO 9001" in item for item in thin["output"]["needs_human"])


@pytest.mark.parametrize("blocker", ["conditional", "contradicted", "technical", "basis"])
def test_amber_withholds_blocked_leader_and_cites_fallback(blocker, tmp_path, monkeypatch):
    raw = json.loads(DATA.read_text(encoding="utf-8"))
    cheapest, fallback = raw["offers"]
    bid = cheapest["bid"]
    if blocker == "conditional":
        quote = "Pricing assumes award of all lots."
        bid["clauses"] = [{**bid["subtotal_evidence"], "quote": quote}]
    elif blocker == "contradicted":
        quote = "Quoted subtotal: USD 375,000.00"
        bid["subtotal_evidence"]["quote"] = quote
    elif blocker == "technical":
        quote = "Total losses: 27.0 kW"
        cheapest["submittal"]["text"] = cheapest["submittal"]["text"].replace("Total losses: 24.0 kW", quote)
    else:
        raw["required_basis"]["freight"] = "excluded"
    package = tmp_path / "package.json"
    package.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(amber, "DATA", package)
    path = tmp_path / "trace.json"
    trace = asyncio.run(run_pipeline(path))
    assert_trace_round_trip(path, trace)
    brief = trace["decision"]
    if blocker == "basis":
        assert brief["status"] == "commercial_hold" and brief["runner_up"] is None
        assert "common tax, freight, duties and currency basis" in trace["hold"]
        assert not any(step["tool"] == "check_submittal" for step in trace["steps"])
        return
    runner = brief["runner_up"]
    if blocker == "technical":
        assert runner is None  # the selected fallback is never its own runner-up
        checked = [step for step in trace["steps"] if step["tool"] == "check_submittal"]
        assert [s["inputs"]["offered_model"] for s in checked] == [cheapest["offered_model"], fallback["offered_model"]]
        assert brief["vendor"] == fallback["bid"]["vendor"]
        assert any(bid["vendor"] in item and "heat_loss_kw" in item for item in brief["needs_human"])
        return
    assert runner["vendor"] == fallback["bid"]["vendor"]
    assert runner["comparable_subtotal"] == fallback["bid"]["quoted_subtotal"]
    assert bid["vendor"] in runner["reason"]
    assert fallback["bid"]["subtotal_evidence"] in runner["evidence"]
    assert any(quote in source["quote"] for source in runner["evidence"])
    assert brief["status"] == "commercial_hold" and quote in trace["hold"]
    assert not any(step["tool"] in {"check_submittal", "assess_delivery_risk"} for step in trace["steps"])
    leveled = next(step["output"] for step in trace["steps"] if step["tool"] == "level_bids")
    data = SamplePackage.model_validate(raw)
    with pytest.raises(SubmittalHold, match="Resolve award conditions"):
        submittal_input(leveled, data.offers, data.spec, required_basis=data.required_basis)


def test_brief_confidence_is_capped_and_steps_report_evidence_confidence(tmp_path):
    trace = asyncio.run(run_pipeline(tmp_path / "amber.json"))
    mcp_steps = [s for s in trace["steps"] if s["kind"] == "mcp"]
    assert all("evidence_confidence" in s and "confidence" not in s for s in mcp_steps)
    brief = trace["steps"][-1]
    assert "decision_confidence" in brief and "evidence_confidence" not in brief
    assert brief["decision_confidence"] <= 0.95
    assert brief["decision_confidence"] <= min(s["evidence_confidence"] for s in mcp_steps)
    assert "not a probability" in trace["decision"]["confidence_basis"]


def test_step_flag_counts_deviations_and_holds_even_without_needs_human():
    deviating = {"needs_human": [], "confidence": 1.0, "requirements": [
        {"field": "total_weight_kg", "verdict": "deviates"}, {"field": "rated_kva", "verdict": "complies"}]}
    assert step_needs_human(deviating) and output_holds(deviating) == ["total_weight_kg: deviates"]
    held_bids = {"needs_human": [], "reviews": [{"holds": ["freight not sourced"]}], "award": {"decision": "award"}}
    assert step_needs_human(held_bids)
    unmet = {"needs_human": [], "recovery_target_status": "not_met", "baseline": {}}
    assert step_needs_human(unmet)
    clean = {"needs_human": [], "requirements": [{"field": "rated_kva", "verdict": "complies"}]}
    assert not step_needs_human(clean)


def test_decision_brief_confidence_cap_applies_with_deviation(tmp_path):
    from pharos.pipeline_contracts import CONFIDENCE_CAP_WITH_OPEN_ITEMS, decision_brief
    from pharos.schemas import SubmittalCheck
    trace = asyncio.run(run_pipeline(tmp_path / "amber.json"))
    steps = {s["tool"]: s for s in trace["steps"]}
    checked = deepcopy(steps["check_submittal"]["output"])
    checked["counts"]["deviates"] = 1
    data = SamplePackage.model_validate_json(DATA.read_text(encoding="utf-8"))
    lead, _ = submittal_input(steps["level_bids"]["output"], data.offers, data.spec, required_basis=data.required_basis)
    brief = decision_brief(steps["assess_delivery_risk"]["output"], lead, SubmittalCheck.model_validate(checked),
                           [1.0, 1.0], [], trace["steps"][-1]["sources"])
    assert brief.confidence == min(1.0, steps["assess_delivery_risk"]["output"]["confidence"], CONFIDENCE_CAP_WITH_OPEN_ITEMS)
    assert brief.confidence <= CONFIDENCE_CAP_WITH_OPEN_ITEMS
