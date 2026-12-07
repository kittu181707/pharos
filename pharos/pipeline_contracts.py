"""Typed joins between Amber's MCP results and the next specialist's inputs."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .bids import BidEvidence, BidLevelRequest, BidRequirement, CommercialBid, LeveledBids, ScopeBasis
from .checks import WeekFact
from .schedule import DeliveryRiskResult, PurchaseOrderLine, ReadyDate
from .schemas import DocumentInput, Evidence, SubmittalCheck
from .telemetry import ReviewedOutput, measured
from .vendors import (
    PrequalificationRequest,
    PrequalificationRequirements,
    VendorCandidate,
    VendorDiscoveryResult,
    VendorPacket,
    VendorPrequalification,
)


class ScheduleInput(BaseModel):
    po_lines: Annotated[list[PurchaseOrderLine], Field(min_length=1)]
    post_handoff_weeks: WeekFact
    required_handoff_week: WeekFact
    recovery_target_weeks: WeekFact


class SubmittalInput(BaseModel):
    documents: list[DocumentInput]
    offered_model: str


class OfferRecord(BaseModel):
    """Sample bid attachment and readiness record associated with a sourced bid."""

    bid: CommercialBid
    offered_model: str
    submittal: DocumentInput
    proposed: ReadyDate


class ComparableLead(BaseModel):
    bid: CommercialBid
    comparable_subtotal: Decimal


class RunnerUp(BaseModel):
    vendor: str
    comparable_subtotal: Decimal
    currency: str
    reason: str
    evidence: list[BidEvidence | Evidence]


class SubmittalHold(ValueError):
    def __init__(self, reason: str, runner_up: RunnerUp | None = None):
        super().__init__(reason)
        self.runner_up = runner_up


class HandoffHoldBrief(ReviewedOutput):
    status: Literal["commercial_hold", "technical_hold"]
    reason: str
    runner_up: RunnerUp | None
    sources: list[dict]


class DecisionBrief(ReviewedOutput):
    status: Literal["review_required", "schedule_hold"]
    vendor: str
    offered_model: str
    comparable_subtotal: Decimal
    currency: str
    compliance_counts: dict[str, int]
    baseline_milestone_week: int | None
    proposed_milestone_week: int | None
    potential_recovery_weeks: int | None
    recovery_target_status: str | None
    sources: Annotated[list[dict], Field(min_length=1)]
    runner_up: RunnerUp | None = None


def qualification_inputs(
    output: dict, packets: list[VendorPacket], policy: PrequalificationRequirements
) -> list[tuple[VendorCandidate, PrequalificationRequest]]:
    discovery = VendorDiscoveryResult.model_validate(output)
    by_vendor = {packet.legal_name: packet for packet in packets}
    requirements = PrequalificationRequirements.model_validate({
        **policy.model_dump(),
        "required_category": discovery.request.category,
    })
    return [
        (candidate, PrequalificationRequest.model_validate({
            "packet": by_vendor.get(candidate.legal_name),
            "requirements": requirements,
        }))
        for candidate in discovery.candidates
    ]


def bid_input(
    outputs: list[dict], offers: list[OfferRecord], requirements: list[BidRequirement], currency: str,
    required_basis: ScopeBasis | None = None,
) -> BidLevelRequest:
    reviews = [VendorPrequalification.model_validate(output) for output in outputs]
    by_vendor = {offer.bid.vendor: offer.bid for offer in offers}
    passed = [review for review in reviews if review.status == "pass"]
    return BidLevelRequest.model_validate({
        "bids": [by_vendor.get(review.vendor) for review in passed],
        "requirements": requirements,
        "currency": currency,
        "required_basis": required_basis,
        "decision_as_of": max((review.as_of for review in passed), default=None),
    })


def submittal_input(
    output: dict, offers: list[OfferRecord], spec: DocumentInput, *,
    required_basis: ScopeBasis | None = None,
    technically_blocked: frozenset[str] = frozenset(),
) -> tuple[ComparableLead, SubmittalInput]:
    leveled = LeveledBids.model_validate(output)
    award = leveled.award
    if award is None:
        raise SubmittalHold("The award review is required before technical review.")
    by_vendor = {review.bid.vendor: review for review in leveled.reviews}
    awardable = {rank.vendor for rank in award.ranking if rank.awardable}
    comparable = [by_vendor[vendor] for vendor in leveled.comparable_vendors_by_price if vendor in by_vendor]
    first_terms = comparable[0].bid.terms if comparable else None
    if (first_terms is None or (required_basis is not None and first_terms.basis != required_basis)
            or len(comparable) != len(leveled.comparable_vendors_by_price) or any(
        review.comparable_subtotal is None or review.holds or review.bid.currency != award.currency
        or review.bid.terms is None or review.bid.terms.pricing != "firm"
        or review.bid.terms.basis != first_terms.basis
        for review in comparable
    )):
        raise SubmittalHold("A sourced common tax, freight, duties and currency basis is required before technical review.")

    eligible = [r for r in comparable if r.bid.vendor in awardable and r.bid.vendor not in technically_blocked]
    cheapest = min((r for r in leveled.reviews if r.bid.currency == award.currency),
                   key=lambda r: r.bid.quoted_subtotal)
    blockers = [f for f in award.findings if f.vendor == cheapest.bid.vendor and f.blocking]
    cheaper_excluded = cheapest not in comparable or cheapest.bid.vendor not in awardable
    if award.decision != "award" or award.no_award_conditions or cheaper_excluded:
        details = [*cheapest.holds, *(f.message for f in blockers)] if cheaper_excluded else []
        reason = "Resolve award conditions before technical review. " + " ".join(dict.fromkeys(
            [*(f"{cheapest.bid.vendor}: {detail}" for detail in details), *award.no_award_conditions]
        ))
        fallback = next((r for r in eligible if r.bid.vendor == award.runner_up), None)
        if fallback is None:
            fallback = next(iter(eligible), None)
        runner_up = None
        if fallback:
            runner_up = RunnerUp(
                vendor=fallback.bid.vendor, comparable_subtotal=fallback.comparable_subtotal,
                currency=fallback.bid.currency, reason=reason.rstrip(),
                evidence=[fallback.bid.subtotal_evidence, fallback.bid.terms.basis_evidence,
                          *(e for f in blockers for e in f.evidence)],
            )
        raise SubmittalHold(reason.rstrip(), runner_up)
    if not eligible:
        raise SubmittalHold("No commercially eligible bid remains for technical review.")
    lead = ComparableLead.model_validate(eligible[0].model_dump())
    offer = OfferRecord.model_validate(next((offer for offer in offers if offer.bid == lead.bid), None))
    return lead, SubmittalInput(documents=[spec, offer.submittal], offered_model=offer.offered_model)


@measured
def handoff_hold_brief(
    status: Literal["commercial_hold", "technical_hold"], reason: str, runner_up: RunnerUp | None,
    confidences: list[float], sources: list[dict],
) -> HandoffHoldBrief:
    return HandoffHoldBrief(
        status=status, reason=reason, runner_up=runner_up, sources=sources,
        confidence=min(confidences), confidence_basis="Minimum evidence confidence across the specialist results.",
        needs_human=[reason],
    )


def schedule_input(
    output: dict, offers: list[OfferRecord], baseline: ReadyDate,
    post_handoff: WeekFact, required_handoff: WeekFact, recovery_target: WeekFact,
) -> ScheduleInput:
    checked = SubmittalCheck.model_validate(output)
    if not checked.requirements or any(row.verdict != "complies" for row in checked.requirements):
        raise ValueError("A checked submittal with unresolved requirements cannot supply a readiness scenario.")
    submittal = next((doc for doc in checked.documents if doc.role == "alternate"), None)
    offer = OfferRecord.model_validate(next((
        offer for offer in offers
        if submittal and offer.submittal.name == submittal.name and offer.offered_model == checked.offered_model
    ), None))
    return ScheduleInput(
        po_lines=[PurchaseOrderLine.model_validate({
            "line_id": checked.offered_model,
            "baseline": baseline,
            "proposed": offer.proposed,
        })],
        post_handoff_weeks=post_handoff,
        required_handoff_week=required_handoff,
        recovery_target_weeks=recovery_target,
    )


@measured
def decision_brief(
    output: dict, lead: ComparableLead, checked: SubmittalCheck,
    confidences: list[float], review_items: list[str], sources: list[dict], runner_up: RunnerUp | None = None,
) -> DecisionBrief:
    risk = DeliveryRiskResult.model_validate(output)
    on_schedule = (
        risk.recovery_target_status == "met_on_stated_dates"
        and risk.proposed is not None
        and all(line.action != "seek_earlier_date" for line in risk.proposed.lines_by_urgency)
    )
    return DecisionBrief.model_validate({
        "status": "review_required" if on_schedule else "schedule_hold",
        "vendor": lead.bid.vendor,
        "offered_model": checked.offered_model,
        "comparable_subtotal": lead.comparable_subtotal,
        "currency": lead.bid.currency,
        "compliance_counts": checked.counts,
        "baseline_milestone_week": risk.baseline.milestone_week,
        "proposed_milestone_week": risk.proposed.milestone_week if risk.proposed else None,
        "potential_recovery_weeks": risk.potential_recovery_weeks,
        "recovery_target_status": risk.recovery_target_status,
        "sources": sources,
        "runner_up": runner_up,
        "confidence": min([risk.confidence, *confidences]),
        "confidence_basis": "Minimum evidence confidence across the specialist results.",
        "needs_human": list(dict.fromkeys([*review_items, *risk.needs_human,
            "Buyer and engineering reviewers must confirm the proposed offer and readiness date before award.",
        ])),
        "limitations": ["Compares the supplied sample evidence and schedule scenarios."],
    })
