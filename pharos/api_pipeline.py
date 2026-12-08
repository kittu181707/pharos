"""API routes for the Track 03 pipeline, recorded public discovery, and evaluation artifacts."""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ValidationError

from . import core
from .bids import BidRequirement, ScopeBasis, level_bids
from .checks import WeekFact
from .pipeline_contracts import (
    AmbiguousRecordHold,
    offer_index,
    packets_after_decision,
    BidJoinHold,
    OfferRecord,
    SubmittalHold,
    bid_input,
    delivery_step_status,
    bid_join,
    qualification_gaps,
    decision_brief,
    qualification_inputs,
    schedule_input,
    submittal_input,
)
from .public_vendor_discovery import PublicVendorRequest, discover_public_vendors
from .schedule import ReadyDate, assess_delivery_risk
from .schemas import CaseInput, DocumentInput, SubmittalCheck
from .store import Store
from .vendors import (
    PrequalificationRequirements,
    VendorDiscoveryRequest,
    VendorPacket,
    VendorRegistryEntry,
    discover_vendors,
    prequalify_vendor,
)

ROOT = Path(__file__).resolve().parents[1]
RECORDED = Path(__file__).resolve().parent / "recorded_data"

router = APIRouter(prefix="/api")


class PipelinePackageInput(BaseModel):
    scenario: str
    discovery_capabilities: list[str]
    qualification_policy: PrequalificationRequirements
    additional_packet: VendorPacket | None = None
    vendor_registry: list[VendorRegistryEntry] | None = Field(
        default=None, description="Buyer's sourced vendor registry. Omit to use the bundled sample registry.")
    qualification_packets: list[VendorPacket] | None = Field(
        default=None, description="Qualification packets joined to discovered vendors by legal name. Omit to use the bundled sample packet.")
    discovery_category: str | None = None
    discovery_location: str | None = None
    package_id: str | None = None
    currency: str
    required_basis: ScopeBasis | None = None
    buyer_decision_date: date | None = Field(
        default=None, description="Buyer's award decision date. Applied to qualification expiries (insurance, licences, "
                                  "certificates), packet dating and bid validity. Omit only if undecided: the run then "
                                  "falls back to the latest packet date and flags it for buyer review.")
    bid_requirements: list[BidRequirement]
    spec: DocumentInput
    offers: list[OfferRecord]
    baseline: ReadyDate
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact
    recovery_target_weeks: WeekFact


class PipelineRunRequest(BaseModel):
    package: PipelinePackageInput | None = None
    thin_evidence: bool = False


class RecordedPublicDiscoveryRequest(BaseModel):
    category: str = "liquid-filled transformer"
    region: str | None = "Malaysia"
    ratings: dict[str, Any] = Field(default_factory=lambda: {"rated_kva": 2500, "primary_voltage_v": 11000})
    use_manufacturer_catalogue: bool = True


def _load_json(primary: Path, fallback: Path) -> Any:
    path = primary if primary.is_file() else fallback
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"Recorded artifact not found: {primary.name}")
    return json.loads(path.read_text(encoding="utf-8"))


def _cited_sources(value: dict | list) -> list[dict]:
    if isinstance(value, list):
        return [s for item in value if isinstance(item, (dict, list)) for s in _cited_sources(item)]
    if value.get("quote") and (value.get("source_url") or value.get("document")):
        return [value]
    sources: list[dict] = []
    if isinstance(value.get("source"), str):
        sources.append({"source": value["source"]})
    if value.get("source_url"):
        sources.append({k: value[k] for k in ("source_url", "retrieved_at") if k in value})
    for item in value.values():
        if isinstance(item, (dict, list)):
            sources.extend(_cited_sources(item))
    return sources


def _step_status(output: dict) -> str:
    if "status" in output:
        return str(output["status"])
    if "comparable_vendors_by_price" in output:
        return "comparable_bids" if output["comparable_vendors_by_price"] else "no_comparable_bids"
    if "baseline" in output:
        return delivery_step_status(output)
    rows = output.get("requirements") or []
    return "complies" if rows and all(row["verdict"] == "complies" for row in rows) else "review_required"


def _record_step(
    trace: dict[str, Any],
    tool: str,
    derived_from: list[str],
    output: dict[str, Any],
    latency_ms: float,
) -> None:
    evidence = output["candidates"] if tool == "discover_vendors" else output
    trace["steps"].append({
        "tool": tool,
        "derived_from": derived_from,
        "status": _step_status(output),
        "confidence": output["confidence"],
        "needs_human": list(output.get("needs_human") or []),
        "latency_ms": round(latency_ms, 3),
        "sources": _cited_sources(evidence),
        "output": output,
    })


@router.get("/samples/pipeline")
def sample_pipeline_package() -> dict[str, Any]:
    return _load_json(
        ROOT / "examples/pipeline_data/amber-transformer.json",
        RECORDED / "amber-transformer.json",
    )


def _hold(trace: dict[str, Any], code: str, reason: str, **detail: Any) -> dict[str, Any]:
    """Stop the run with a structured, human-routed hold instead of an exception."""
    trace["hold"] = reason
    trace["needs_human"] = True
    trace["hold_detail"] = {"code": code, "reason": reason, **detail}
    return trace


@router.post("/pipeline/run")
def run_procurement_pipeline(req: PipelineRunRequest | None = None) -> dict[str, Any]:
    req = req or PipelineRunRequest()
    if req.package is None:
        raw_pkg = sample_pipeline_package()
        data = PipelinePackageInput.model_validate(raw_pkg)
    else:
        data = req.package

    trace: dict[str, Any] = {
        "scenario": data.scenario,
        "thin_evidence": req.thin_evidence,
        "steps": [],
        "decision": None,
        "hold": None,
        "needs_human": False,
        "hold_detail": None,
        "joins": {"missing_packets": [], "non_bidders": [], "unqualified_bids": []},
    }

    registry_raw = json.loads((ROOT / "samples/vendor/discovery-request.json").read_text(encoding="utf-8"))
    registry_raw["capabilities"] = data.discovery_capabilities
    registry_raw["certifications"] = []
    if data.vendor_registry is not None:
        registry_raw["registry"] = [entry.model_dump(mode="json") for entry in data.vendor_registry]
    if data.discovery_category:
        registry_raw["category"] = data.discovery_category
    if data.discovery_location:
        registry_raw["location"] = data.discovery_location
    t0 = perf_counter()
    try:
        discovery_out = discover_vendors(VendorDiscoveryRequest.model_validate(registry_raw)).model_dump(mode="json")
    except ValidationError as exc:
        return _hold(trace, "invalid_discovery_input", f"Vendor discovery input is invalid: {len(exc.errors())} error(s).")
    _record_step(trace, "discover_vendors", ["vendor registry + RFQ"], discovery_out, (perf_counter() - t0) * 1000)
    if discovery_out["status"] != "candidates_found":
        return _hold(trace, "no_candidates", discovery_out["summary"])

    if data.qualification_packets is not None:
        packets = list(data.qualification_packets)
    else:
        prequal_raw = json.loads((ROOT / "samples/vendor/prequalification-request.json").read_text(encoding="utf-8"))
        packets = [VendorPacket.model_validate(prequal_raw["packet"])]
    if data.additional_packet is not None:
        additional = data.additional_packet
        if req.thin_evidence:
            additional = additional.model_copy(update={"certifications": []})
        packets.append(additional)

    late = packets_after_decision(packets, data.buyer_decision_date)
    if late:
        return _hold(trace, "packet_after_decision_date",
                     f"Qualification packets dated after the buyer decision date {data.buyer_decision_date}: " + "; ".join(late) + ".",
                     packets=late)
    try:
        offer_index(data.offers)
        missing = qualification_gaps(discovery_out, packets)
    except AmbiguousRecordHold as exc:
        return _hold(trace, exc.code, str(exc), vendor_key=exc.vendor_key, records=exc.records)
    trace["joins"]["missing_packets"] = missing
    if missing:
        return _hold(trace, "missing_qualification_packet",
                     "Supply a qualification packet for each discovered vendor before bid leveling: " + ", ".join(missing) + ".",
                     missing_packets=missing)

    qualifications: list[dict[str, Any]] = []
    for candidate, preq_req in qualification_inputs(discovery_out, packets, data.qualification_policy, data.buyer_decision_date):
        t0 = perf_counter()
        q_out = prequalify_vendor(preq_req).model_dump(mode="json")
        qualifications.append(q_out)
        _record_step(
            trace,
            "prequalify_vendor",
            [f"discover_vendors.candidates[{candidate.legal_name}]", "discover_vendors.request.category"],
            q_out,
            (perf_counter() - t0) * 1000,
        )

    if any(r["status"] in {"needs_data", "pass_with_flags"} for r in qualifications):
        return _hold(trace, "qualification_evidence", "Resolve the flagged qualification evidence before bid leveling.")
    bidders, non_bidders, unqualified = bid_join(qualifications, data.offers)
    trace["joins"].update(non_bidders=non_bidders, unqualified_bids=unqualified)
    if not bidders:
        return _hold(
            trace, "no_eligible_bid",
            "No qualified vendor has a matching bid to level: "
            + (f"qualified without a bid: {', '.join(non_bidders)}. " if non_bidders else "no vendor passed qualification. ")
            + (f"Bids from vendors that were not qualified: {', '.join(unqualified)}." if unqualified else ""),
            non_bidders=non_bidders, unqualified_bids=unqualified)
    join_notes = (
        [f"{name} passed qualification but submitted no bid." for name in non_bidders]
        + [f"{name} submitted a bid but is not a qualified vendor in this package; the bid was not leveled." for name in unqualified])
    if data.buyer_decision_date is None:
        join_notes.append("No buyer decision date supplied: bid validity and award freshness use the latest qualification "
                          "packet date. Supply buyer_decision_date to fix the award date.")
    if join_notes:
        trace["needs_human"] = True

    try:
        b_req = bid_input(qualifications, data.offers, data.bid_requirements, data.currency, data.required_basis,
                          data.package_id, data.buyer_decision_date)
        t0 = perf_counter()
        leveled_out = level_bids(b_req).model_dump(mode="json")
    except (BidJoinHold, ValidationError, ValueError) as exc:
        return _hold(trace, "bid_input_invalid", f"Bid leveling input could not be assembled: {str(exc)[:300]}")
    leveled_out["needs_human"] = list(dict.fromkeys([*leveled_out.get("needs_human", []), *join_notes]))
    _record_step(trace, "level_bids", ["prequalify_vendor.vendor/status/as_of"], leveled_out, (perf_counter() - t0) * 1000)
    try:
        lead, sub_in = submittal_input(leveled_out, data.offers, data.spec, required_basis=data.required_basis)
    except SubmittalHold as exc:
        trace["hold_detail"] = None
        _hold(trace, "commercial_hold", str(exc))
        if exc.runner_up is not None:
            trace["hold_detail"]["alternate"] = exc.runner_up.model_dump(mode="json")
        return trace
    except ValidationError as exc:
        return _hold(trace, "handoff_invalid", f"Bid handoff could not be assembled: {len(exc.errors())} error(s).")
    with closing(Store(":memory:")) as store, core.request_store(store):
        t0 = perf_counter()
        checked_out = core.check_submittal(
            CaseInput(documents=sub_in.documents, project_facts={"offered_model": sub_in.offered_model}),
            store=store,
        ).model_dump(mode="json")
    _record_step(
        trace,
        "check_submittal",
        ["level_bids.awardable_vendors_by_price", "level_bids.award", "level_bids.reviews[].bid"],
        checked_out,
        (perf_counter() - t0) * 1000,
    )
    if _step_status(checked_out) != "complies":
        _hold(trace, "technical_hold",
              "Resolve the technical review items before assessing the bid's delivery scenario.", failed_vendor=lead.bid.vendor)
        try:
            alt, _ = submittal_input(leveled_out, data.offers, data.spec, required_basis=data.required_basis,
                                     technically_blocked=frozenset({lead.bid.vendor}))
            trace["hold_detail"]["alternate"] = {
                "vendor": alt.bid.vendor, "comparable_subtotal": str(alt.comparable_subtotal),
                "currency": alt.bid.currency,
                "reason": f"Ranked alternate after {lead.bid.vendor} failed technical review; not yet technically reviewed.",
            }
            trace["hold"] += f" Ranked alternate to review next: {alt.bid.vendor}."
        except (SubmittalHold, ValidationError):
            pass  # no eligible alternate exists
        return trace

    try:
        sched_in = schedule_input(
            checked_out,
            data.offers,
            data.baseline,
            data.post_handoff_weeks,
            data.required_handoff_week,
            data.recovery_target_weeks,
        )
    except (ValidationError, ValueError) as exc:
        return _hold(trace, "schedule_input_invalid", f"Delivery scenario could not be assembled: {str(exc)[:300]}")
    t0 = perf_counter()
    risk_out = assess_delivery_risk(
        sched_in.po_lines,
        sched_in.post_handoff_weeks,
        sched_in.required_handoff_week,
        sched_in.recovery_target_weeks,
    ).model_dump(mode="json")
    _record_step(
        trace,
        "assess_delivery_risk",
        ["check_submittal.offered_model/documents/requirements"],
        risk_out,
        (perf_counter() - t0) * 1000,
    )

    t0 = perf_counter()
    steps = trace["steps"]
    sources = {json.dumps(s, sort_keys=True): s for step in steps for s in step["sources"]}
    confidences = [step["confidence"] for step in steps[:-1]]
    review_items = [item for step in steps[:-1] for item in step["output"]["needs_human"]]
    brief = decision_brief(
        risk_out,
        lead,
        SubmittalCheck.model_validate(checked_out),
        confidences,
        review_items,
        list(sources.values()),
    ).model_dump(mode="json")
    _record_step(
        trace,
        "decision_brief",
        [
            "assess_delivery_risk.baseline/proposed/potential_recovery_weeks",
            "level_bids.reviews",
            "check_submittal.counts/offered_model",
        ],
        brief,
        (perf_counter() - t0) * 1000,
    )
    trace["decision"] = brief
    trace["needs_human"] = bool(brief["needs_human"])
    return trace


@router.post("/tools/discover-public-vendors-recorded")
def discover_public_vendors_recorded(req: RecordedPublicDiscoveryRequest | None = None) -> dict[str, Any]:
    req = req or RecordedPublicDiscoveryRequest()
    fixtures_dir = ROOT / "tests/fixtures/public_vendor"
    if not fixtures_dir.is_dir():
        fixtures_dir = RECORDED / "public_vendor"

    def _fetch(url: str) -> tuple[bytes, str]:
        for path in fixtures_dir.glob("wikidata_*.json"):
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("source_url") == url:
                return json.dumps(data["response"]).encode("utf-8"), data["retrieved_at"]
        raise OSError(f"No recorded response for {url}")

    def _catalogue(category: str, _publisher: str | None) -> Any:
        mapping = {
            "transformer": "catalogue_schneider_transformer.json",
            "generator": "catalogue_generac_generator.json",
        }
        fname = mapping.get(category)
        if not fname or not (fixtures_dir / fname).is_file():
            return None
        return json.loads((fixtures_dir / fname).read_text(encoding="utf-8"))["response"]

    result = discover_public_vendors(
        PublicVendorRequest(
            category=req.category,
            region=req.region,
            ratings=req.ratings,
            use_manufacturer_catalogue=req.use_manufacturer_catalogue,
            offline=False,
        ),
        fetch=_fetch,
        catalogue=_catalogue,
    )
    return result.model_dump(mode="json")


@router.get("/samples/lead-time")
def sample_lead_time_request() -> dict[str, Any]:
    rows = [
        ("PO-101", "2024-01-05", "2024-07-10", 175),
        ("PO-102", "2024-02-02", "2024-08-18", 182),
        ("PO-103", "2024-03-04", "2024-09-20", 189),
        ("PO-104", "2024-04-01", "2024-10-25", 196),
        ("PO-105", "2024-05-03", "2024-11-22", 189),
        ("PO-106", "2024-06-05", "2024-12-30", 196),
        ("PO-107", "2024-07-02", "2025-01-29", 196),
        ("PO-108", "2024-08-04", "2025-03-08", 203),
        ("PO-109", "2024-09-02", "2025-04-06", 196),
        ("PO-110", "2024-10-05", "2025-05-18", 210),
        ("PO-111", "2024-11-04", "2025-06-12", 203),
        ("PO-112", "2024-12-02", "2025-07-19", 210),
        ("PO-113", "2025-01-08", "2025-08-22", 210),
        ("PO-114", "2025-02-10", "2025-09-28", 217),
        ("PO-115", "2025-03-15", "2025-11-05", 210),
        ("PO-116", "2025-04-12", "2025-12-08", 217),
        ("PO-117", "2025-05-18", "2026-01-19", 224),
        ("PO-118", "2025-06-20", "2026-02-14", 217),
        ("PO-119", "2025-07-22", "2026-03-28", 224),
        ("PO-120", "2025-08-25", "2026-04-30", 231),
        ("PO-121", "2025-09-20", "2026-06-02", 224),
        ("PO-122", "2025-10-25", "2026-07-10", 231),
    ]
    return {
        "family": "dry_type_transformer",
        "region": "Texas",
        "supplier": "Northline Power Systems",
        "as_of": "2026-11-20",
        "lookback_days": 1200,
        "coverage": 0.8,
        "history": [
            {
                "id": oid,
                "family": "dry_type_transformer",
                "region": "Texas",
                "supplier": "Northline Power Systems",
                "ordered": ordered,
                "delivered": delivered,
                "observed_at": delivered,
                "source": f"{oid} delivery receipt",
                "quoted_days": quoted_days,
                "quote_observed_at": ordered,
            }
            for oid, ordered, delivered, quoted_days in rows
        ],
    }


@router.get("/results/video-tracking")
def recorded_video_tracking() -> dict[str, Any]:
    return _load_json(ROOT / "eval/results/video_tracking_real.json", RECORDED / "video_tracking_real.json")


@router.get("/results/lead-time-scms")
def recorded_lead_time_scms() -> dict[str, Any]:
    return _load_json(ROOT / "eval/results/lead_time_scms_backtest.json", RECORDED / "lead_time_scms_backtest.json")


@router.get("/results/scoreboard")
def recorded_scoreboard() -> dict[str, Any]:
    return _load_json(ROOT / "eval/results/SCOREBOARD.json", RECORDED / "SCOREBOARD.json")
