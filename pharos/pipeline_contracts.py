"""Typed joins between Amber's MCP results and the next specialist's inputs."""

from datetime import date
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
    noncompetitive: bool = False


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
    handoff_status: Literal["met", "missed", "unknown"] = "unknown"
    handoff_deadline_week: int | None = None
    handoff_margin_weeks: int | None = None
    sources: Annotated[list[dict], Field(min_length=1)]
    runner_up: RunnerUp | None = None
    award_basis: Literal["competitive", "noncompetitive_review"] = "competitive"


class AmbiguousRecordHold(ValueError):
    """Two materially different records share one normalized vendor key; no choice between them is made."""

    def __init__(self, code: Literal["ambiguous_packet", "ambiguous_offer"], key: str, records: list[dict]):
        names = " and ".join(f"{r['label']} ({r['source']})" for r in records)
        super().__init__(f"Conflicting {'qualification packets' if code == 'ambiguous_packet' else 'bids'} for vendor "
                         f"'{key}': {names}. Supply one record, or an explicit selected revision, before the "
                         "pipeline chooses between them.")
        self.code = code
        self.vendor_key = key
        self.records = records


class BidJoinHold(ValueError):
    """Qualified vendors and offers cannot be joined into a bid set; carries the unjoined vendor names."""

    def __init__(self, reason: str, non_bidders: list[str] | None = None, unqualified_bids: list[str] | None = None):
        super().__init__(reason)
        self.non_bidders = non_bidders or []
        self.unqualified_bids = unqualified_bids or []


def vendor_key(name: str | None) -> str:
    """Stable join key for a vendor label: case, spacing and trailing punctuation do not make a different vendor."""
    return " ".join((name or "").casefold().replace(",", " ").split()).rstrip(". ")


_CLEAN_STATUSES = {"complies", "pass", "candidates_found", "comparable_bids", "met_on_stated_dates", "award", "ok"}
CONFIDENCE_CAP_WITH_OPEN_ITEMS = 0.95


def output_holds(output: dict) -> list[str]:
    """Deviations, holds and unmet targets inside one specialist result, whatever its needs_human list says.

    A result can carry a complete evidence base (high evidence confidence) and still contain a deviation or a
    hold; the step flag and the brief must not read that as a clean pass.
    """
    holds: list[str] = []
    rows = output.get("requirements")
    if isinstance(rows, list):
        holds += [f"{row.get('field')}: {row.get('verdict')}" for row in rows
                  if isinstance(row, dict) and row.get("verdict") != "complies"]
    for review in output.get("reviews") or []:
        if isinstance(review, dict):
            holds += [str(hold) for hold in review.get("holds") or []]
    award = output.get("award")
    if isinstance(award, dict):
        holds += [str(condition) for condition in award.get("no_award_conditions") or []]
        holds += [str(f.get("message")) for f in award.get("findings") or [] if isinstance(f, dict) and f.get("blocking")]
        if award.get("decision") == "noncompetitive_review":
            holds.append("single bid: noncompetitive sign-off required")
        elif award.get("decision") not in {None, "award"}:
            holds.append(f"award decision: {award.get('decision')}")
    status = output.get("status")
    if isinstance(status, str) and status not in _CLEAN_STATUSES:
        holds.append(f"status: {status}")
    target = output.get("recovery_target_status")
    if isinstance(target, str) and target != "met_on_stated_dates":
        holds.append(f"recovery target: {target}")
    proposed = output.get("proposed")
    if isinstance(proposed, dict):
        holds += [f"{line.get('line_id')}: {line.get('action')}" for line in proposed.get("lines_by_urgency") or []
                  if isinstance(line, dict) and line.get("action") == "seek_earlier_date"]
    return list(dict.fromkeys(holds))


def step_needs_human(output: dict) -> bool:
    """Human review flag for a trace step: open review items, or any deviation or hold in the result."""
    return bool(output.get("needs_human")) or bool(output_holds(output))


def _packet_index(packets: list[VendorPacket]) -> dict[str, VendorPacket]:
    """Join key -> packet. Identical repeats collapse; materially different packets for one key are ambiguous."""
    index: dict[str, VendorPacket] = {}
    for packet in packets:
        for label in (packet.legal_name, packet.legal.legal_name):
            key = vendor_key(label)
            held = index.setdefault(key, packet)
            if held is not packet and held.model_dump(mode="json") != packet.model_dump(mode="json"):
                raise AmbiguousRecordHold("ambiguous_packet", key, [
                    {"label": p.legal_name, "source": p.packet_source, "as_of": str(p.as_of)} for p in (held, packet)])
    return index


def offer_index(offers: list[OfferRecord]) -> dict[str, OfferRecord]:
    """Join key -> offer. Identical repeats collapse; materially different bids for one key are ambiguous."""
    index: dict[str, OfferRecord] = {}
    for offer in offers:
        key = vendor_key(offer.bid.vendor)
        held = index.setdefault(key, offer)
        if held is not offer and held.model_dump(mode="json") != offer.model_dump(mode="json"):
            raise AmbiguousRecordHold("ambiguous_offer", key, [
                {"label": o.bid.vendor, "source": o.bid.subtotal_evidence.document,
                 "quoted_subtotal": str(o.bid.quoted_subtotal)} for o in (held, offer)])
    return index


def _at_decision_date(packet: VendorPacket, decision_date: date | None) -> VendorPacket:
    """Evaluate packet expiries (insurance, licences, certificates) at the buyer's decision date when one is given."""
    if decision_date is None or packet.as_of == decision_date:
        return packet
    return packet.model_copy(update={"as_of": decision_date})


def packets_after_decision(packets: list[VendorPacket], decision_date: date | None) -> list[str]:
    """Packets dated after the buyer's decision date describe evidence that did not exist at the decision."""
    if decision_date is None:
        return []
    return [f"{p.legal_name} ({p.packet_source}, as of {p.as_of})" for p in packets if p.as_of > decision_date]


def qualification_gaps(output: dict, packets: list[VendorPacket]) -> list[str]:
    """Discovered candidates for which no qualification packet was supplied (joined by normalized legal name)."""
    discovery = VendorDiscoveryResult.model_validate(output)
    index = _packet_index(packets)
    return [c.legal_name for c in discovery.candidates if vendor_key(c.legal_name) not in index]


def qualification_inputs(
    output: dict, packets: list[VendorPacket], policy: PrequalificationRequirements,
    decision_date: date | None = None,
) -> list[tuple[VendorCandidate, PrequalificationRequest]]:
    """Pair each discovered candidate with its packet. A candidate with no packet is omitted; see qualification_gaps."""
    discovery = VendorDiscoveryResult.model_validate(output)
    index = _packet_index(packets)
    requirements = PrequalificationRequirements.model_validate({
        **policy.model_dump(),
        "required_category": discovery.request.category,
    })
    return [
        (candidate, PrequalificationRequest.model_validate({
            "packet": _at_decision_date(index[vendor_key(candidate.legal_name)], decision_date),
            "requirements": requirements,
        }))
        for candidate in discovery.candidates
        if vendor_key(candidate.legal_name) in index
    ]


def bid_join(outputs: list[dict], offers: list[OfferRecord]) -> tuple[list[VendorPrequalification], list[str], list[str]]:
    """(passing vendors that bid, passing vendors with no offer, offers from vendors that did not pass or were not qualified)."""
    reviews = [VendorPrequalification.model_validate(output) for output in outputs]
    offered = offer_index(offers)
    passed = [review for review in reviews if review.status == "pass"]
    bidders = [review for review in passed if vendor_key(review.vendor) in offered]
    non_bidders = [review.vendor for review in passed if vendor_key(review.vendor) not in offered]
    in_bid = {vendor_key(review.vendor) for review in bidders}
    unqualified = [offer.bid.vendor for offer in offers if vendor_key(offer.bid.vendor) not in in_bid]
    return bidders, non_bidders, unqualified


def bid_input(
    outputs: list[dict], offers: list[OfferRecord], requirements: list[BidRequirement], currency: str,
    required_basis: ScopeBasis | None = None, package_id: str | None = None,
    decision_date: date | None = None,
) -> BidLevelRequest:
    bidders, non_bidders, unqualified = bid_join(outputs, offers)
    if not bidders:
        raise BidJoinHold("No qualified vendor has a matching bid to level.", non_bidders, unqualified)
    offered = {key: offer.bid for key, offer in offer_index(offers).items()}
    return BidLevelRequest.model_validate({
        "bids": [offered[vendor_key(review.vendor)] for review in bidders],
        "requirements": requirements,
        "currency": currency,
        "required_basis": required_basis,
        "package_id": package_id,
        "decision_as_of": decision_date or max((review.as_of for review in bidders), default=None),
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
    ordered = leveled.awardable_vendors_by_price
    if len(ordered) != len(awardable) or set(ordered) != awardable or not awardable <= by_vendor.keys():
        raise SubmittalHold("The awardable vendor list must agree with the award review.")
    comparable = [by_vendor[vendor] for vendor in ordered]
    first_terms = comparable[0].bid.terms if comparable else None
    if (first_terms is None or (required_basis is not None and first_terms.basis != required_basis)
            or any(
        review.comparable_subtotal is None or review.holds or review.bid.currency != award.currency
        or review.bid.terms is None or review.bid.terms.pricing != "firm"
        or review.bid.terms.basis != first_terms.basis
        for review in comparable
    )):
        raise SubmittalHold("A sourced common tax, freight, duties and currency basis is required before technical review.")

    eligible = [r for r in comparable if r.bid.vendor not in technically_blocked]
    cheapest = min((r for r in leveled.reviews if r.bid.currency == award.currency),
                   key=lambda r: r.bid.quoted_subtotal)
    blockers = [f for f in award.findings if f.vendor == cheapest.bid.vendor and f.blocking]
    cheaper_excluded = cheapest.bid.vendor not in awardable
    if award.decision not in {"award", "noncompetitive_review"} or award.no_award_conditions or cheaper_excluded:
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
    lead = ComparableLead.model_validate({**eligible[0].model_dump(),
                                          "noncompetitive": award.decision == "noncompetitive_review"})
    offer = OfferRecord.model_validate(next((offer for offer in offers if offer.bid == lead.bid), None))
    return lead, SubmittalInput(documents=[spec, offer.submittal], offered_model=offer.offered_model)


@measured
def handoff_hold_brief(
    status: Literal["commercial_hold", "technical_hold"], reason: str, runner_up: RunnerUp | None,
    confidences: list[float], sources: list[dict],
) -> HandoffHoldBrief:
    return HandoffHoldBrief(
        status=status, reason=reason, runner_up=runner_up, sources=sources,
        confidence=min(min(confidences), CONFIDENCE_CAP_WITH_OPEN_ITEMS),
        confidence_basis=("Minimum evidence confidence across the specialist steps, capped at "
                          f"{CONFIDENCE_CAP_WITH_OPEN_ITEMS} because the handoff is on hold."),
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
        and risk.handoff_status != "missed"
        and risk.proposed is not None
        and all(line.action != "seek_earlier_date" for line in risk.proposed.lines_by_urgency)
    )
    open_items = bool(review_items or lead.noncompetitive or risk.needs_human or output_holds(output) or any(
        count for verdict, count in checked.counts.items() if verdict != "complies"))
    decision_confidence = min([risk.confidence, *confidences])
    if open_items:
        decision_confidence = min(decision_confidence, CONFIDENCE_CAP_WITH_OPEN_ITEMS)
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
        "handoff_status": risk.handoff_status,
        "handoff_deadline_week": risk.handoff_deadline_week,
        "handoff_margin_weeks": risk.handoff_margin_weeks,
        "sources": sources,
        "runner_up": runner_up,
        "award_basis": "noncompetitive_review" if lead.noncompetitive else "competitive",
        "confidence": decision_confidence,
        "confidence_basis": (
            "Minimum evidence confidence across the specialist steps, capped at "
            f"{CONFIDENCE_CAP_WITH_OPEN_ITEMS} while any step has open review items, a deviation or a hold. "
            "Step confidence measures evidence completeness; it is not a probability of a good decision or on-time delivery."
        ),
        "needs_human": list(dict.fromkeys([*review_items, *risk.needs_human,
            *(["Single eligible bid: no competitive price comparison exists. A buyer must sign off on a noncompetitive award."]
              if lead.noncompetitive else []),
            "Buyer and engineering reviewers must confirm the proposed offer and readiness date before award.",
        ])),
        "limitations": ["Compares the supplied sample evidence and schedule scenarios."],
    })


def delivery_step_status(output: dict) -> str:
    """Delivery-risk step status: the required-handoff outcome (handoff_status) plus the recovery target judgement.

    The recovery target can be met on stated dates while the required handoff week is missed; the status then reads
    not_met and cites the deadline margin from the same structured field the tool returns.
    """
    target = output.get("recovery_target_status") or (output.get("baseline") or {}).get("status")
    handoff, margin = output.get("handoff_status"), output.get("handoff_margin_weeks")
    if handoff is None:  # result predating the structured field: derive from the per-line deadline margins
        margins = [line.get("margin_to_deadline_weeks") for line in (output.get("proposed") or {}).get("lines_by_urgency") or []
                   if isinstance(line, dict) and line.get("margin_to_deadline_weeks") is not None]
        margin = min(margins, default=None)
        handoff = "unknown" if margin is None else ("missed" if margin < 0 else "met")
    output = {**output, "required_handoff_week_value": (output.get("required_handoff_week") or {}).get("value")}
    if output.get("recovery_target_status") is None and handoff != "missed":
        return str(target)
    goal = (output.get("recovery_target_weeks") or {}).get("value")
    recovery = output.get("potential_recovery_weeks")
    required = output.get("handoff_deadline_week", output["required_handoff_week_value"])
    named = f"recovery {recovery} wk vs target {goal} wk" if goal is not None else "recovery target"
    if handoff == "missed":
        return (f"not_met: deadline margin {margin} wk"
                + (f" vs required handoff week {required}" if required is not None else "") + f"; {named}")
    if handoff == "unknown":
        return f"{target}: handoff deadline unknown; {named}"
    if target == "met_on_stated_dates":
        return f"met_on_stated_dates: deadline margin {margin} wk; {named}"
    return f"{target}: deadline margin {margin} wk; {named}"
