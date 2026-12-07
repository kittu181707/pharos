"""Commercial leveling of competing, transcribed bids against one buyer scope."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .scope import Currency, Text
from .telemetry import ReviewedOutput, measured

Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
Status = Literal["included", "excluded", "qualified", "alternate"]


class BidEvidence(BaseModel, extra="forbid"):
    document: Text
    page: Annotated[int, Field(ge=1, strict=True)]
    quote: Text


class BidRequirement(BaseModel, extra="forbid"):
    id: Text
    item: Text
    quantity: Quantity
    unit: Text
    evidence: BidEvidence


class BidLine(BaseModel, extra="forbid"):
    id: Text
    status: Status
    quantity: Quantity | None = None
    unit: Text | None = None
    extended_price: Money | None = None
    unit_price: Money | None = None
    evidence: BidEvidence


class ScopeBasis(BaseModel, extra="forbid"):
    tax: Literal["included", "excluded", "not_applicable"]
    freight: Literal["included", "excluded", "not_applicable"]
    duties: Literal["included", "excluded", "not_applicable"]


class PaymentMilestone(BaseModel, extra="forbid"):
    due_date: date
    percent: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)]
    evidence: BidEvidence


class WarrantyTerm(BaseModel, extra="forbid"):
    months: Annotated[int, Field(ge=0, le=600, strict=True)]
    coverage_start: Text
    stated_exclusions: list[Text] = Field(max_length=40)
    evidence: BidEvidence


class SourcedCost(BaseModel, extra="forbid"):
    amount: Money
    evidence: BidEvidence


class LifecycleTerms(BaseModel, extra="forbid"):
    annual_energy: SourcedCost
    annual_maintenance: SourcedCost
    annual_other_operation: SourcedCost
    end_of_life: SourcedCost
    usage_basis: Text


class LifecyclePlanningTotal(BaseModel):
    horizon_years: int
    cost: Decimal
    currency: Currency
    usage_basis: Text
    notice: str = "Undiscounted nominal planning scenario, not an executable offer or an award score."


class CommercialTerms(BaseModel, extra="forbid"):
    basis: ScopeBasis
    basis_evidence: BidEvidence
    pricing: Literal["firm", "conditional", "unknown"]
    pricing_evidence: BidEvidence
    exclusions: list[BidEvidence] = Field(default_factory=list, max_length=40)
    payments: list[PaymentMilestone] = Field(default_factory=list, max_length=40)
    warranty: WarrantyTerm | None = None
    lifecycle: LifecycleTerms | None = None


class ExchangeObservation(BaseModel, extra="forbid"):
    from_currency: Currency
    to_currency: Currency
    units_per_source_unit: Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=10)]
    observed_on: date
    source: Text


class ConvertedPlanningSubtotal(BaseModel):
    amount: Decimal
    currency: Currency
    observation: ExchangeObservation
    notice: str = "Planning conversion of the transcribed subtotal, not an offer or award basis."


class DatedPayment(BaseModel):
    due_date: date
    subtotal_share: Decimal
    currency: Currency
    evidence: BidEvidence


class CommercialBid(BaseModel, extra="forbid"):
    vendor: Text
    currency: Currency
    quoted_subtotal: Money
    subtotal_evidence: BidEvidence
    valid_through: date
    validity_evidence: BidEvidence
    lines: Annotated[list[BidLine], Field(max_length=250)]
    terms: CommercialTerms | None = None


class BidLevelRequest(BaseModel, extra="forbid"):
    requirements: Annotated[list[BidRequirement], Field(min_length=1, max_length=250)]
    bids: Annotated[list[CommercialBid], Field(min_length=2, max_length=50)]
    decision_as_of: date
    currency: Currency
    required_basis: ScopeBasis | None = None
    fx_observations: list[ExchangeObservation] = Field(default_factory=list, max_length=200)
    fx_max_age_days: Annotated[int, Field(ge=0, le=90, strict=True)] = 7
    lifecycle_years: Annotated[int, Field(gt=0, le=50, strict=True)] | None = None
    lifecycle_usage_basis: Text | None = None


class MatrixCell(BaseModel):
    status: Literal["included", "excluded", "qualified", "alternate", "silent"]
    line: BidLine | None = None
    matches_quantity_and_unit: bool = False
    planning_plug: Decimal | None = None
    plug_sources: list[BidEvidence] = Field(default_factory=list)


class BidReview(BaseModel):
    bid: CommercialBid
    rows: dict[str, MatrixCell]
    repriced_subtotal: Decimal | None
    subtotal_difference: Decimal | None
    planning_total: Decimal | None = None
    comparable_subtotal: Decimal | None = None
    holds: list[str]
    converted_planning_subtotal: ConvertedPlanningSubtotal | None = None
    payment_cash_flow: list[DatedPayment] = Field(default_factory=list)
    commercial_notes: list[str] = Field(default_factory=list)
    lifecycle_planning_total: LifecyclePlanningTotal | None = None


class LeveledBids(ReviewedOutput):
    requirements: list[BidRequirement]
    reviews: list[BidReview]
    comparable_vendors_by_price: list[str]
    notice: str = "Transcribed bid evidence. Planning plugs require confirmation and cannot qualify a bid for award."


_UNIT = {"ea": "each", "unit": "each", "units": "each", "feet": "ft", "foot": "ft",
         "linear foot": "ft", "lf": "ft", "sq ft": "sf", "square foot": "sf", "lot": "lot",
         "lump sum": "lot", "ls": "lot"}


def _unit(value: str | None) -> str:
    cleaned = re.sub(r"\s+", " ", (value or "").casefold()).strip()
    return _UNIT.get(cleaned, cleaned)


_CENT = Decimal("0.01")


def _payment_schedule(bid: CommercialBid) -> tuple[list[DatedPayment], list[str]]:
    payments = bid.terms.payments if bid.terms else []
    if not payments:
        return [], []
    if sum((p.percent for p in payments), Decimal(0)) != 100:
        return [], ["Cash-flow schedule withheld: documented payment shares do not add to exactly 100%."]
    payments = sorted(payments, key=lambda p: p.due_date)
    raw = [bid.quoted_subtotal * p.percent / 100 for p in payments]
    amounts = [amount.quantize(_CENT, rounding=ROUND_DOWN) for amount in raw]
    pennies = int((bid.quoted_subtotal - sum(amounts)) / _CENT)
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - amounts[i], reverse=True)[:pennies]:
        amounts[i] += _CENT
    return [DatedPayment(due_date=p.due_date, subtotal_share=amount, currency=bid.currency, evidence=p.evidence)
            for p, amount in zip(payments, amounts)], []


def _planning_fx(bid: CommercialBid, request: BidLevelRequest) -> tuple[ConvertedPlanningSubtotal | None, list[str]]:
    if bid.currency == request.currency:
        return None, []
    matching = [x for x in request.fx_observations if x.from_currency == bid.currency and x.to_currency == request.currency
                and 0 <= (request.decision_as_of - x.observed_on).days <= request.fx_max_age_days]
    if not matching:
        return None, ["No current sourced conversion on the requested currency pair."]
    latest = max(x.observed_on for x in matching)
    candidates = [x for x in matching if x.observed_on == latest]
    if len({x.units_per_source_unit for x in candidates}) != 1:
        return None, ["Planning conversion withheld: observations on the latest date conflict."]
    observation = min(candidates, key=lambda x: x.source)
    amount = (bid.quoted_subtotal * observation.units_per_source_unit).quantize(_CENT, rounding=ROUND_HALF_EVEN)
    return ConvertedPlanningSubtotal(amount=amount, currency=request.currency, observation=observation), []


def _lifecycle(bid: CommercialBid, request: BidLevelRequest, workable: bool) -> tuple[LifecyclePlanningTotal | None, list[str]]:
    if request.lifecycle_years is None:
        return None, []
    data = bid.terms.lifecycle if bid.terms else None
    if not workable or request.required_basis is None or data is None:
        return None, ["Lifecycle planning withheld until all four costs and a comparable commercial basis are available."]
    if not request.lifecycle_usage_basis or " ".join(data.usage_basis.casefold().split()) != " ".join(request.lifecycle_usage_basis.casefold().split()):
        return None, ["Lifecycle planning withheld: operating costs do not use the buyer's common utilization basis."]
    annual = data.annual_energy.amount + data.annual_maintenance.amount + data.annual_other_operation.amount
    amount = bid.quoted_subtotal + request.lifecycle_years * annual + data.end_of_life.amount
    return LifecyclePlanningTotal(horizon_years=request.lifecycle_years, cost=amount, currency=bid.currency,
                                  usage_basis=data.usage_basis), []


@measured
def level_bids(request: BidLevelRequest) -> LeveledBids:
    """Audit itemized base bids and compare complete, same-basis prices. Plugs are estimates."""
    requirements = {item.id: item for item in request.requirements}
    if len(requirements) != len(request.requirements):
        raise ValueError("Required item IDs must be unique.")
    if len({bid.vendor.casefold() for bid in request.bids}) != len(request.bids):
        raise ValueError("Use a unique vendor label for each bid revision being compared.")

    reviews = []
    commercial_mode = request.required_basis is not None or any(b.terms for b in request.bids)
    peers: dict[str, list[tuple[Money, BidEvidence]]] = {item: [] for item in requirements}
    for bid in request.bids:
        lines = {line.id: line for line in bid.lines}
        if len(lines) != len(bid.lines):
            raise ValueError(f"{bid.vendor} repeats an item ID.")
        included = [line.extended_price for line in bid.lines if line.status == "included"]
        calculated = sum(included, Decimal(0)) if all(price is not None for price in included) else None
        difference = calculated - bid.quoted_subtotal if calculated is not None else None
        holds: list[str] = []
        if difference is None:
            holds.append("Resolve missing extended prices before checking the subtotal.")
        elif difference:
            holds.append("Reconcile the re-added subtotal with the supplier's stated subtotal.")
        if bid.valid_through < request.decision_as_of:
            holds.append("Request refreshed bid validity.")
        if bid.currency != request.currency:
            holds.append(f"Confirm a bid on the requested {request.currency} currency basis.")
        extra = sorted(lines.keys() - requirements.keys())
        if extra:
            holds.append("Confirm non-required quoted items: " + ", ".join(extra))
        for line in bid.lines:
            if line.status == "included" and line.unit_price is not None:
                if line.quantity is None or line.extended_price is None:
                    holds.append(f"{line.id}: verify quantity, unit price and extended price.")
                else:
                    expected = (line.quantity * line.unit_price).quantize(_CENT, rounding=ROUND_HALF_EVEN)
                    if line.extended_price != expected:
                        holds.append(f"{line.id}: reconcile quantity × unit price with the quoted extended price.")
        if commercial_mode:
            if bid.terms is None:
                holds.append("Request a sourced tax, freight and duties basis and price conditions.")
            elif request.required_basis is None:
                holds.append("Choose a common buyer tax, freight and duties basis before comparison.")
            elif bid.terms.basis != request.required_basis:
                holds.append("Quoted tax, freight or duties basis does not match the buyer's basis.")
            if bid.terms is not None and bid.terms.pricing != "firm":
                holds.append("Confirm an unconditional quote price for the requested scope.")
            if bid.terms is not None and bid.terms.exclusions:
                holds.append("Review the sourced commercial exclusions before comparing award prices.")
        clean_terms = not holds

        rows = {}
        for key, item in requirements.items():
            offer = lines.get(key)
            matches = bool(offer and offer.quantity == item.quantity and _unit(offer.unit) == _unit(item.unit))
            cell = MatrixCell(status=offer.status if offer else "silent", line=offer, matches_quantity_and_unit=matches)
            rows[key] = cell
            if not offer or offer.status != "included":
                holds.append(f"{item.item}: {cell.status}, confirm scope and price.")
            elif not matches:
                holds.append(f"{item.item}: resolve the offered quantity and unit.")
            elif offer.extended_price is not None and clean_terms:
                peers[key].append((offer.extended_price, offer.evidence))
        converted, fx_notes = _planning_fx(bid, request)
        flow, cash_notes = _payment_schedule(bid)
        lifecycle, lifecycle_notes = _lifecycle(bid, request, not holds)
        reviews.append(BidReview(bid=bid, rows=rows, repriced_subtotal=calculated,
                                 subtotal_difference=difference, comparable_subtotal=calculated if not holds else None,
                                 holds=holds, converted_planning_subtotal=converted, payment_cash_flow=flow,
                                 commercial_notes=fx_notes + cash_notes + lifecycle_notes,
                                 lifecycle_planning_total=lifecycle))

    for review in reviews:
        if (review.subtotal_difference != 0 or review.bid.currency != request.currency
                or review.bid.valid_through < request.decision_as_of):
            continue
        if any(row.status in {"qualified", "alternate"} or (row.status == "included" and not row.matches_quantity_and_unit)
               for row in review.rows.values()):
            continue
        if any(line.id not in requirements for line in review.bid.lines):
            continue
        if commercial_mode and (request.required_basis is None or review.bid.terms is None
                                or review.bid.terms.basis != request.required_basis or review.bid.terms.pricing != "firm"
                                or review.bid.terms.exclusions):
            continue
        if any("unit price" in hold for hold in review.holds):
            continue
        missing = [key for key, row in review.rows.items() if row.status in {"excluded", "silent"}]
        if not missing or any(len(peers[key]) < 2 for key in missing):
            continue
        for key in missing:
            row = review.rows[key]
            row.planning_plug = median(value for value, _ in peers[key])
            row.plug_sources = [evidence for _, evidence in peers[key]]
        review.planning_total = review.bid.quoted_subtotal + sum(review.rows[key].planning_plug for key in missing)

    comparable = sorted((r for r in reviews if r.comparable_subtotal is not None),
                        key=lambda r: (r.comparable_subtotal, r.bid.vendor.casefold()))
    clean = sum(not review.holds for review in reviews)
    needs_human = [f"{review.bid.vendor}: {hold}" for review in reviews for hold in review.holds]
    return LeveledBids(
        requirements=request.requirements, reviews=reviews,
        comparable_vendors_by_price=[r.bid.vendor for r in comparable],
        confidence=round(clean / len(reviews), 3),
        confidence_basis=(
            f"{clean}/{len(reviews)} bids reconcile arithmetic, currency, validity and required scope without a hold; "
            "the price comparison applies only to the comparable subset."
        ),
        needs_human=needs_human,
        limitations=[
            "Prices are transcribed evidence, not offers. Without a buyer and supplier basis only itemized subtotals are compared; no tax jurisdiction or freight charges are inferred.",
            "Dated payment shares apply to the quoted subtotal only. Sourced exchange conversions are planning estimates and cannot qualify a foreign-currency bid.",
            "Lifecycle scenarios require a common usage basis and all documented cost categories; they exclude discounting and escalation and do not rank awards.",
            "Planning plugs are medians of at least two clean peer prices and cannot qualify a bid for award.",
            "No technical compliance, delivery date or vendor pre-qualification is assessed here.",
        ],
    )
