import asyncio
import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from examples import amber_procurement_pipeline as amber
from examples.amber_procurement_pipeline import DATA, SamplePackage, run_pipeline
from pharos.pipeline_contracts import SubmittalHold, bid_input, schedule_input, submittal_input


def assert_trace_round_trip(path, trace):
    assert json.loads(path.read_text(encoding="utf-8")) == trace
    for step in trace["steps"]:
        output = step["output"]
        assert isinstance(output, dict)
        assert step["sources"]
        assert all(source.get("source_url") or source.get("document") or source.get("source")
                   for source in step["sources"])
        assert 0 <= output["confidence"] == step["confidence"] <= 1
        assert output["confidence_basis"]
        assert output["confidence_semantics"] == "evidence_heuristic"
        assert step["needs_human"] == bool(output["needs_human"])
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
    leading_vendor = leveled["comparable_vendors_by_price"][0]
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
    reordered["comparable_vendors_by_price"].reverse()
    other, _ = submittal_input(reordered, data.offers, data.spec)
    assert other.bid.vendor == reordered["comparable_vendors_by_price"][0] != leading_vendor
    del reordered["comparable_vendors_by_price"]
    with pytest.raises(ValidationError, match="comparable_vendors_by_price"):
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
    assert runner["vendor"] == fallback["bid"]["vendor"]
    assert runner["comparable_subtotal"] == fallback["bid"]["quoted_subtotal"]
    assert bid["vendor"] in runner["reason"]
    assert fallback["bid"]["subtotal_evidence"] in runner["evidence"]
    assert any(quote in source["quote"] for source in runner["evidence"])
    if blocker == "technical":
        checked = [step for step in trace["steps"] if step["tool"] == "check_submittal"]
        assert [s["inputs"]["offered_model"] for s in checked] == [cheapest["offered_model"], fallback["offered_model"]]
        assert brief["vendor"] == fallback["bid"]["vendor"]
        assert "heat_loss_kw" in runner["reason"]
    else:
        assert brief["status"] == "commercial_hold" and quote in trace["hold"]
        assert not any(step["tool"] in {"check_submittal", "assess_delivery_risk"} for step in trace["steps"])
        leveled = next(step["output"] for step in trace["steps"] if step["tool"] == "level_bids")
        data = SamplePackage.model_validate(raw)
        with pytest.raises(SubmittalHold, match="Resolve award conditions"):
            submittal_input(leveled, data.offers, data.spec, required_basis=data.required_basis)
