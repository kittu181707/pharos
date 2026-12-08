"""Replay a sample data-center transformer purchase through Pharos MCP."""

import argparse
import asyncio
import json
from contextlib import closing
from pathlib import Path
from time import perf_counter

from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel, ValidationError

from pharos import core
from pharos.bids import BidRequirement, ScopeBasis
from pharos.checks import WeekFact
from pharos.pipeline_contracts import (
    OfferRecord,
    RunnerUp,
    SubmittalHold,
    bid_input,
    bid_join,
    decision_brief,
    delivery_step_status,
    handoff_hold_brief,
    qualification_gaps,
    qualification_inputs,
    schedule_input,
    step_needs_human,
    submittal_input,
)
from pharos.schedule import ReadyDate
from pharos.schemas import DocumentInput, SubmittalCheck
from pharos.server import mcp
from pharos.store import Store
from pharos.vendors import PrequalificationRequirements, VendorPacket

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "examples/pipeline_data/amber-transformer.json"


class SamplePackage(BaseModel):
    scenario: str
    discovery_capabilities: list[str]
    qualification_policy: PrequalificationRequirements
    additional_packet: VendorPacket
    currency: str
    required_basis: ScopeBasis
    bid_requirements: list[BidRequirement]
    spec: DocumentInput
    offers: list[OfferRecord]
    baseline: ReadyDate
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact
    recovery_target_weeks: WeekFact


def cited_sources(value: dict | list) -> list[dict]:
    """Collect citations from native results while retaining the original fields."""
    if isinstance(value, list):
        return [source for item in value if isinstance(item, (dict, list)) for source in cited_sources(item)]
    if value.get("quote") and (value.get("source_url") or value.get("document")):
        return [value]
    sources = []
    if isinstance(value.get("source"), str):
        sources.append({"source": value["source"]})
    if value.get("source_url"):
        sources.append({key: value[key] for key in ("source_url", "retrieved_at") if key in value})
    for item in value.values():
        if isinstance(item, (dict, list)):
            sources.extend(cited_sources(item))
    return sources


def step_status(output: dict) -> str:
    if "status" in output:
        return output["status"]
    if "comparable_vendors_by_price" in output:
        return "comparable_bids" if output["comparable_vendors_by_price"] else "no_comparable_bids"
    if "baseline" in output:
        return delivery_step_status(output)
    rows = output["requirements"]
    return "complies" if rows and all(row["verdict"] == "complies" for row in rows) else "review_required"


def record_step(trace: dict, tool: str, inputs: dict, derived_from: list[str], output: dict,
                latency_ms: float, *, kind: str = "mcp") -> None:
    # Scope discovery citations to returned candidates, rather than the echoed registry.
    evidence = output["candidates"] if tool == "discover_vendors" else output
    status = step_status(output)
    # Specialist steps report how complete their evidence is; only the brief reports a decision-level confidence.
    confidence_key = "decision_confidence" if tool == "decision_brief" else "evidence_confidence"
    needs_human = step_needs_human(output)  # a deviation or hold counts even when needs_human is empty
    trace["steps"].append({
        "tool": tool, "kind": kind, "inputs": inputs, "derived_from": derived_from,
        "status": status, confidence_key: output["confidence"], "needs_human": needs_human,
        "latency_ms": latency_ms, "sources": cited_sources(evidence), "output": output,
    })
    print(f"{tool} <- {', '.join(derived_from)} | {status} | "
          f"{confidence_key}={output['confidence']:.3f} needs_human={str(needs_human).lower()} | {latency_ms:.3f} ms")


async def call(session: ClientSession, trace: dict, tool: str, inputs: dict, *derived_from: str) -> dict:
    started = perf_counter()
    response = await session.call_tool(tool, inputs)
    latency_ms = round((perf_counter() - started) * 1000, 3)
    if response.isError or not isinstance(response.structuredContent, dict):
        raise RuntimeError(f"{tool} failed to return structured output: {response.content}")
    output = response.structuredContent
    record_step(trace, tool, inputs, list(derived_from), output, latency_ms)
    return output


def brief_sources(steps: list[dict]) -> list[dict]:
    return list({
        json.dumps(source, sort_keys=True): source for step in steps for source in step["sources"]
    }.values())


def record_hold(trace: dict, status, reason: str, runner_up: RunnerUp | None, *derived_from: str) -> None:
    started = perf_counter()
    brief = handoff_hold_brief(
        status, reason, runner_up, [step["evidence_confidence"] for step in trace["steps"]], brief_sources(trace["steps"]),
    )
    output = brief.model_dump(mode="json")
    record_step(trace, "decision_brief", {
        "reason": reason, "runner_up": output["runner_up"], "sources": output["sources"],
    }, list(derived_from), output, round((perf_counter() - started) * 1000, 3), kind="local")
    trace["hold"] = reason
    trace["decision"] = output


async def run_steps(session: ClientSession, trace: dict, data: SamplePackage, thin_evidence: bool) -> None:
    registry_path = ROOT / "samples/vendor/discovery-request.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    # Shortlist by capacity and assess the certificate excerpts at qualification.
    registry["capabilities"] = data.discovery_capabilities
    registry["certifications"] = []
    discovery = await call(session, trace, "discover_vendors", registry, "sample sourced registry + RFQ")
    if discovery["status"] != "candidates_found":
        trace["hold"] = discovery["summary"]
        return

    packet_path = ROOT / "samples/vendor/prequalification-request.json"
    northline = VendorPacket.model_validate(json.loads(packet_path.read_text(encoding="utf-8"))["packet"])
    additional = data.additional_packet
    if thin_evidence:
        additional = additional.model_copy(update={"certifications": []})
    qualifications = []
    packets = [northline, additional]
    missing = qualification_gaps(discovery, packets)
    if missing:
        trace["hold"] = "Supply a qualification packet for each discovered vendor before bid leveling: " + ", ".join(missing) + "."
        return
    for candidate, request in qualification_inputs(discovery, packets, data.qualification_policy):
        qualifications.append(await call(
            session, trace, "prequalify_vendor",
            request.model_dump(mode="json", include={"packet", "requirements"}),
            f"discover_vendors.candidates[{candidate.legal_name}].legal_name",
            "discover_vendors.request.category",
        ))
    if any(result["status"] in {"needs_data", "pass_with_flags"} for result in qualifications):
        trace["hold"] = "Resolve the flagged qualification evidence before bid leveling."
        return
    bidders, non_bidders, unqualified = bid_join(qualifications, data.offers)
    if not bidders:
        trace["hold"] = "No qualified vendor has a matching bid to level."
        return
    join_notes = ([f"{name} passed qualification but submitted no bid." for name in non_bidders]
                  + [f"{name} bid without a passing qualification; the bid was not leveled." for name in unqualified])

    bids = bid_input(qualifications, data.offers, data.bid_requirements, data.currency, data.required_basis)
    leveled = await call(
        session, trace, "level_bids", {"request": bids.model_dump(mode="json")},
        "prequalify_vendor.vendor/status/as_of",
    )
    technical_holds = {}
    while True:
        try:
            lead, submittal = submittal_input(
                leveled, data.offers, data.spec, required_basis=data.required_basis,
                technically_blocked=frozenset(technical_holds),
            )
        except SubmittalHold as exc:
            if technical_holds:
                record_hold(trace, "technical_hold", " ".join(technical_holds.values()), None,
                            "level_bids.award", "check_submittal.requirements")
            else:
                record_hold(trace, "commercial_hold", str(exc), exc.runner_up,
                            "level_bids.award", "level_bids.reviews")
            return
        checked_output = await call(
            session, trace, "check_submittal", submittal.model_dump(mode="json"),
            "level_bids.awardable_vendors_by_price", "level_bids.reviews[].bid", "level_bids.award",
        )
        if step_status(checked_output) == "complies":
            break
        failed = [row for row in checked_output["requirements"] if row["verdict"] != "complies"]
        technical_holds[lead.bid.vendor] = (
            f"{lead.bid.vendor}'s {submittal.offered_model} failed technical review: "
            + (", ".join(f"{row['field']} ({row['verdict']})" for row in failed) or "no evaluated requirements") + "."
        )
    # The selected vendor is never its own runner-up: the runner-up is the next eligible bid after it, if any.
    # Bids set aside after failing technical review are reported as review items, not as the runner-up.
    runner_up = None
    try:
        next_lead, _ = submittal_input(
            leveled, data.offers, data.spec, required_basis=data.required_basis,
            technically_blocked=frozenset({*technical_holds, lead.bid.vendor}),
        )
        if next_lead.bid.vendor != lead.bid.vendor:
            runner_up = RunnerUp(
                vendor=next_lead.bid.vendor, currency=next_lead.bid.currency,
                comparable_subtotal=next_lead.comparable_subtotal,
                reason=f"Next eligible bid after {lead.bid.vendor}; not yet technically reviewed.",
                evidence=[next_lead.bid.subtotal_evidence, next_lead.bid.terms.basis_evidence],
            )
    except SubmittalHold:
        pass
    schedule = schedule_input(
        checked_output, data.offers, data.baseline, data.post_handoff_weeks,
        data.required_handoff_week, data.recovery_target_weeks,
    )
    risk = await call(
        session, trace, "assess_delivery_risk", schedule.model_dump(mode="json"),
        "check_submittal.offered_model/documents/requirements",
    )
    started = perf_counter()
    steps = trace["steps"]
    sources = brief_sources(steps)
    confidences = [step["evidence_confidence"] for step in steps[:-1]]
    review_items = [item for step in steps[:-1] for item in step["output"]["needs_human"]]
    review_items += [*technical_holds.values(), *join_notes]
    brief = decision_brief(
        risk, lead, SubmittalCheck.model_validate(checked_output), confidences, review_items, sources, runner_up,
    )
    record_step(trace, "decision_brief", {
        "leading_bid": lead.model_dump(mode="json"),
        "submittal_check": checked_output,
        "delivery_risk": risk,
        "earlier_confidences": confidences,
        "earlier_review_items": review_items,
        "sources": sources,
        "runner_up": runner_up.model_dump(mode="json") if runner_up else None,
    }, [
        "assess_delivery_risk.baseline/proposed/recovery_target_status/potential_recovery_weeks",
        "level_bids.reviews", "check_submittal.counts/offered_model", "all MCP step citations and review items",
    ], brief.model_dump(mode="json"), round((perf_counter() - started) * 1000, 3), kind="local")
    trace["decision"] = trace["steps"][-1]["output"]


async def run_pipeline(out: Path, *, thin_evidence: bool = False) -> dict:
    data = SamplePackage.model_validate_json(DATA.read_text(encoding="utf-8"))
    trace = {"scenario": data.scenario, "thin_evidence": thin_evidence, "steps": [], "decision": None, "hold": None}
    try:
        with closing(Store(":memory:")) as store, core.request_store(store):
            async with create_connected_server_and_client_session(mcp) as session:
                await run_steps(session, trace, data, thin_evidence)
    except ValidationError as exc:
        trace["hold"] = f"Handoff validation failed: {exc.errors(include_input=False, include_url=False)}"
    if trace["hold"]:
        print(f"Hold | {trace['hold']}")
    out.write_text(json.dumps(trace, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"Trace written to {out}")
    return trace


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Write the full JSON trace to this path.")
    parser.add_argument("--thin-evidence", action="store_true", help="Replay with one certificate withheld.")
    args = parser.parse_args()
    asyncio.run(run_pipeline(args.out, thin_evidence=args.thin_evidence))
