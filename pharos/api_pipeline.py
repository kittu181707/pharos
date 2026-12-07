"""API routes for the Track 03 pipeline, recorded public discovery, and evaluation artifacts."""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from time import perf_counter
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import core
from .bids import BidRequirement, ScopeBasis, level_bids
from .checks import WeekFact
from .pipeline_contracts import (
    OfferRecord,
    bid_input,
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
    additional_packet: VendorPacket
    currency: str
    required_basis: ScopeBasis | None = None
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
        return str(output["recovery_target_status"] or output["baseline"]["status"])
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
    }

    registry_raw = json.loads((ROOT / "samples/vendor/discovery-request.json").read_text(encoding="utf-8"))
    registry_raw["capabilities"] = data.discovery_capabilities
    registry_raw["certifications"] = []
    t0 = perf_counter()
    discovery_out = discover_vendors(VendorDiscoveryRequest.model_validate(registry_raw)).model_dump(mode="json")
    _record_step(trace, "discover_vendors", ["sample sourced registry + RFQ"], discovery_out, (perf_counter() - t0) * 1000)
    if discovery_out["status"] != "candidates_found":
        trace["hold"] = discovery_out["summary"]
        return trace

    prequal_raw = json.loads((ROOT / "samples/vendor/prequalification-request.json").read_text(encoding="utf-8"))
    northline = VendorPacket.model_validate(prequal_raw["packet"])
    additional = data.additional_packet
    if req.thin_evidence:
        additional = additional.model_copy(update={"certifications": []})

    qualifications: list[dict[str, Any]] = []
    for candidate, preq_req in qualification_inputs(discovery_out, [northline, additional], data.qualification_policy):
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
        trace["hold"] = "Resolve the flagged qualification evidence before bid leveling."
        return trace
    if sum(r["status"] == "pass" for r in qualifications) < 2:
        trace["hold"] = "Bid leveling requires two passing vendors."
        return trace

    b_req = bid_input(qualifications, data.offers, data.bid_requirements, data.currency, data.required_basis)
    t0 = perf_counter()
    leveled_out = level_bids(b_req).model_dump(mode="json")
    _record_step(trace, "level_bids", ["prequalify_vendor.vendor/status/as_of"], leveled_out, (perf_counter() - t0) * 1000)
    if not leveled_out["comparable_vendors_by_price"]:
        trace["hold"] = "No comparable bid is available for technical review."
        return trace

    lead, sub_in = submittal_input(leveled_out, data.offers, data.spec, required_basis=data.required_basis)
    with closing(Store(":memory:")) as store, core.request_store(store):
        t0 = perf_counter()
        checked_out = core.check_submittal(
            CaseInput(documents=sub_in.documents, project_facts={"offered_model": sub_in.offered_model}),
            store=store,
        ).model_dump(mode="json")
    _record_step(
        trace,
        "check_submittal",
        ["level_bids.comparable_vendors_by_price[0]", "level_bids.reviews[].bid"],
        checked_out,
        (perf_counter() - t0) * 1000,
    )
    if _step_status(checked_out) != "complies":
        trace["hold"] = "Resolve the technical review items before assessing the bid's delivery scenario."
        return trace

    sched_in = schedule_input(
        checked_out,
        data.offers,
        data.baseline,
        data.post_handoff_weeks,
        data.required_handoff_week,
        data.recovery_target_weeks,
    )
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
