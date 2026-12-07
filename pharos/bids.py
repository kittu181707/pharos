"""Commercial leveling of competing, transcribed bids against one buyer scope."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from .scope import Currency, ExtractedCommercialTerms, Text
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


class SourcedCost(BaseModel, extra="forbid"):
    amount: Money
    evidence: BidEvidence


class VolumeThreshold(BaseModel, extra="forbid"):
    minimum_quantity: Quantity
    unit_price: Money | None = None
    percentage_discount: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)] | None = None
    evidence: BidEvidence

    @model_validator(mode="after")
    def require_one_discount_method(self):
        if (self.unit_price is None) == (self.percentage_discount is None):
            raise ValueError("Specify exactly one tier price or percentage discount.")
        return self


class VolumeDiscount(BaseModel, extra="forbid"):
    basis: Literal["all_units_in_this_line"]
    unit: Text
    evidence: BidEvidence
    thresholds: list[VolumeThreshold] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def require_unique_ascending_thresholds(self):
        quantities = [tier.minimum_quantity for tier in self.thresholds]
        if quantities != sorted(set(quantities)):
            raise ValueError("Volume thresholds must be strictly increasing and must not repeat.")
        return self


class BidLine(BaseModel, extra="forbid"):
    id: Text
    status: Status
    quantity: Quantity | None = None
    unit: Text | None = None
    extended_price: Money | None = None
    unit_price: Money | None = None
    evidence: BidEvidence
    fixed_charge: SourcedCost | None = None
    volume_discount: VolumeDiscount | None = None


class ScopeBasis(BaseModel, extra="forbid"):
    tax: Literal["included", "excluded", "not_applicable"]
    freight: Literal["included", "excluded", "not_applicable"]
    duties: Literal["included", "excluded", "not_applicable"]


class PaymentMilestone(BaseModel, extra="forbid"):
    """A payment milestone in one of two complete shapes.

    Dated, evidenced shape (used by ``CommercialTerms.payments`` and level_bids):
    ``due_date``, ``percent``, ``evidence``. Cash-flow planning shape (used by
    ``BidCashFlowInput``): ``label``, ``percentage``, ``month_offset``.
    """

    due_date: date | None = None
    percent: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)] | None = None
    evidence: BidEvidence | None = None
    label: Text | None = None
    percentage: Annotated[float, Field(gt=0, le=100)] | None = None
    month_offset: Annotated[float, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def require_one_complete_shape(self):
        dated = (self.due_date, self.percent, self.evidence)
        planning = (self.label, self.percentage, self.month_offset)
        if all(v is not None for v in dated) and all(v is None for v in planning):
            return self
        if all(v is not None for v in planning) and all(v is None for v in dated):
            return self
        raise ValueError("Supply either due_date, percent and evidence, or label, percentage and month_offset.")


class WarrantyTerm(BaseModel, extra="forbid"):
    months: Annotated[int, Field(ge=0, le=600, strict=True)]
    coverage_start: Text
    stated_exclusions: list[Text] = Field(max_length=40)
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

    @model_validator(mode="after")
    def require_dated_payments(self):
        if any(m.due_date is None for m in self.payments):
            raise ValueError("Commercial payment milestones need due_date, percent and evidence.")
        return self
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


_PRICE_QUALIFIER = re.compile(
    r"\bsubject to (?:change|prior sale|(?:final )?(?:factory |supplier |management |credit )?approval)\b"
    r"|\b(?:price|pricing|rate|discount|commissioning charge) (?:is )?(?:conditional on|contingent on)\b"
    r"|\b(?:discount|price|pricing|rate) (?:applies |valid )?only if\b"
    r"|\bif (?:all |both )?(?:equipment )?(?:packages|lots|lines) (?:are )?(?:awarded|ordered|purchased) together\b"
    r"|\bbudgetary (?:price|pricing|estimate|quote) only\b"
    r"|\b(?:for )?budgetary (?:purposes|use) only\b",
    re.IGNORECASE,
)


def _pricing_qualifications(bid: CommercialBid) -> list[BidEvidence]:
    """Flag literal pricing qualifiers in supplied excerpts, not unprovided document text."""
    evidence = [bid.subtotal_evidence, bid.validity_evidence]
    if bid.terms:
        evidence.extend((bid.terms.pricing_evidence, bid.terms.basis_evidence))
    for line in bid.lines:
        if line.status != "included":
            continue
        evidence.append(line.evidence)
        if line.fixed_charge:
            evidence.append(line.fixed_charge.evidence)
        if line.volume_discount:
            evidence.append(line.volume_discount.evidence)
            evidence.extend(tier.evidence for tier in line.volume_discount.thresholds)
    observed = {}
    for source in evidence:
        if _PRICE_QUALIFIER.search(" ".join(source.quote.split())):
            observed.setdefault((source.document, source.page, source.quote), source)
    return list(observed.values())


class PlanningDiscount(BaseModel, extra="forbid"):
    annual_rate: Annotated[Decimal, Field(ge=0, lt=1, max_digits=7, decimal_places=6)]
    evidence: BidEvidence


class DiscountedPlanningTotal(BaseModel):
    amount: Decimal
    currency: Currency
    decision_date: date
    assumption: PlanningDiscount
    quoted_subtotal_present_value: Decimal
    operating_cost_present_value: Decimal | None = None
    end_of_life_present_value: Decimal | None = None
    sources: list[BidEvidence]
    notice: str = "Present value under buyer-supplied assumptions; not a binding offer, savings guarantee or award score."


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
    planning_discount: PlanningDiscount | None = None


class LinePricingAudit(BaseModel):
    status: Literal["reconciled", "needs_data", "mismatch"]
    gross_variable_price: Decimal | None = None
    volume_savings: Decimal | None = None
    fixed_charge: Decimal | None = None
    computed_extended_price: Decimal | None = None
    selected_threshold: VolumeThreshold | None = None
    evidence: list[BidEvidence] = Field(default_factory=list)
    reason: str | None = None


class MatrixCell(BaseModel):
    status: Literal["included", "excluded", "qualified", "alternate", "silent"]
    line: BidLine | None = None
    matches_quantity_and_unit: bool = False
    planning_plug: Decimal | None = None
    plug_sources: list[BidEvidence] = Field(default_factory=list)
    pricing_audit: LinePricingAudit | None = None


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
    discounted_cash_flow: DiscountedPlanningTotal | None = None
    discounted_lifecycle: DiscountedPlanningTotal | None = None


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


def _line_pricing(line: BidLine, requirement: BidRequirement | None) -> LinePricingAudit | None:
    """Reconcile a sourced quote, never synthesize prices missing from the actual bid."""
    if line.status != "included" or all(v is None for v in (line.unit_price, line.fixed_charge, line.volume_discount)):
        return None
    evidence = [line.evidence]
    if line.fixed_charge is not None:
        evidence.append(line.fixed_charge.evidence)
    volume = line.volume_discount
    if volume is not None:
        evidence.append(volume.evidence)

    def unresolved(reason: str) -> LinePricingAudit:
        return LinePricingAudit(status="needs_data", evidence=evidence, reason=reason)

    if line.extended_price is None:
        return unresolved("Confirm the supplier's extended price; a calculated extension is not a binding quote.")
    if (line.unit_price is not None or volume is not None) and (line.quantity is None or not _unit(line.unit)):
        return unresolved("Confirm the quoted quantity and unit of measure for this price schedule.")
    if volume is not None and line.unit_price is None:
        return unresolved("Confirm the baseline unit price before applying an all-units volume discount.")
    if volume is not None and (requirement is None or line.quantity != requirement.quantity or
                               _unit(volume.unit) != _unit(line.unit) or _unit(line.unit) != _unit(requirement.unit)):
        return unresolved("Volume tier not applied: buyer quantity, quoted quantity and tier unit must match exactly.")

    selected = None
    fixed = line.fixed_charge.amount if line.fixed_charge else Decimal(0)
    variable = line.quantity * line.unit_price if line.unit_price is not None else Decimal(0)
    discounted = variable
    if volume is not None:
        eligible = [tier for tier in volume.thresholds if tier.minimum_quantity <= line.quantity]
        if eligible:
            selected = eligible[-1]
            evidence.append(selected.evidence)
            if selected.unit_price is not None:
                if selected.unit_price > line.unit_price:
                    return unresolved("The displayed volume rate exceeds the baseline rate; confirm whether this is a surcharge.")
                discounted = line.quantity * selected.unit_price
            else:
                discounted = variable * (1 - selected.percentage_discount / 100)

    expected = (fixed + discounted).quantize(_CENT, rounding=ROUND_HALF_EVEN)
    gross_display = variable.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    status = "reconciled" if expected == line.extended_price else "mismatch"
    return LinePricingAudit(
        status=status, gross_variable_price=gross_display,
        volume_savings=gross_display + fixed - expected, fixed_charge=fixed,
        computed_extended_price=expected, selected_threshold=selected, evidence=evidence,
        reason=None if status == "reconciled" else "Reconcile fixed charge and variable unit price or discount with the quoted extension.",
    )


def _payment_source_identity(payment: PaymentMilestone) -> tuple:
    """Use only the stated terms and literal source identity; don't infer equivalence."""
    evidence = payment.evidence
    return (payment.due_date, payment.percent, " ".join(evidence.document.split()), evidence.page,
            " ".join(evidence.quote.split()))


def _payment_schedule(bid: CommercialBid, as_of: date) -> tuple[list[DatedPayment], list[str]]:
    payments = bid.terms.payments if bid.terms else []
    if not payments:
        return [], []
    identities = [_payment_source_identity(payment) for payment in payments]
    if len(set(identities)) != len(identities):
        return [], [(
            "Cash-flow schedule withheld: a payment date and share repeat the same source excerpt. "
            "Confirm whether this is a duplicate or a separately documented installment."
        )]
    if sum((p.percent for p in payments), Decimal(0)) != 100:
        return [], ["Cash-flow schedule withheld: documented payment shares do not add to exactly 100%."]
    # Sort ties by source so a residual cent doesn't move between tied invoices
    # if the caller reorders their input. Keep due-date order even for final cents.
    payments = sorted(payments, key=_payment_source_identity)
    raw = [bid.quoted_subtotal * p.percent / 100 for p in payments]
    amounts = [amount.quantize(_CENT, rounding=ROUND_DOWN) for amount in raw]
    pennies = int((bid.quoted_subtotal - sum(amounts)) / _CENT)
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - amounts[i], reverse=True)[:pennies]:
        amounts[i] += _CENT
    notes = []
    if any(payment.due_date < as_of for payment in payments):
        notes.append("At least one quoted payment date precedes the decision date. "
                     "Payment status is unknown; do not treat this schedule as the outstanding balance.")
    return [DatedPayment(due_date=p.due_date, subtotal_share=amount, currency=bid.currency, evidence=p.evidence)
            for p, amount in zip(payments, amounts)], notes


def _planning_fx_amount(subtotal: Decimal, rate: Decimal) -> Decimal | None:
    """Round the exact product to cents once, independent of the Decimal context."""
    if not subtotal.is_finite() or not rate.is_finite() or subtotal < 0 or rate <= 0:
        return None
    # The input models allow up to 14 and 10 whole digits respectively.
    if (subtotal and subtotal.adjusted() >= 14) or rate.adjusted() >= 10:
        return None
    cents = round(Fraction(subtotal) * Fraction(rate) * 100)
    return Decimal(f"{cents // 100}.{cents % 100:02d}")


def _planning_fx(bid: CommercialBid, request: BidLevelRequest) -> tuple[ConvertedPlanningSubtotal | None, list[str]]:
    if bid.currency == request.currency:
        return None, []
    matching = [x for x in request.fx_observations if x.from_currency == bid.currency and x.to_currency == request.currency
                and 0 <= (request.decision_as_of - x.observed_on).days <= request.fx_max_age_days]
    if not matching:
        return None, ["No current sourced conversion on the requested currency pair."]
    latest = max(x.observed_on for x in matching)
    candidates = [x for x in matching if x.observed_on == latest]
    cannot_convert = ["Planning conversion withheld: the subtotal or latest rate is outside the supported numeric range."]
    if any(not x.units_per_source_unit.is_finite() for x in candidates):
        return None, cannot_convert
    if len({x.units_per_source_unit for x in candidates}) != 1:
        return None, ["Planning conversion withheld: observations on the latest date conflict."]
    observation = min(candidates, key=lambda x: x.source)
    amount = _planning_fx_amount(bid.quoted_subtotal, observation.units_per_source_unit)
    if amount is None:
        return None, cannot_convert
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


def _discounted_planning(
    bid: CommercialBid,
    request: BidLevelRequest,
    dated_payments: list[DatedPayment],
    nominal_lifecycle: LifecyclePlanningTotal | None,
    workable: bool,
) -> tuple[DiscountedPlanningTotal | None, DiscountedPlanningTotal | None, list[str]]:
    assumption = request.planning_discount
    if assumption is None:
        return None, None, []
    if not workable or request.required_basis is None:
        return None, None, ["Discounted planning withheld until a firm, comparable quote on the buyer's stated commercial basis is available."]
    if not dated_payments or dated_payments[0].due_date < request.decision_as_of:
        return None, None, ["Discounted planning withheld: supply a complete dated 100% schedule with no past-due amounts."]
    with localcontext() as context:
        context.prec = 40
        growth = 1 + assumption.annual_rate
        payment_pv = sum(
            (payment.subtotal_share / growth ** (Decimal((payment.due_date - request.decision_as_of).days) / 365)
             for payment in dated_payments), Decimal(0)
        )
        subtotal = payment_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN)
        cited = [bid.subtotal_evidence, bid.validity_evidence, bid.terms.basis_evidence,
                 bid.terms.pricing_evidence, assumption.evidence, *[p.evidence for p in dated_payments]]
        def unique_sources(evidence: list[BidEvidence]) -> list[BidEvidence]:
            return list({(e.document, e.page, e.quote): e for e in evidence}.values())
        base = dict(currency=bid.currency, decision_date=request.decision_as_of, assumption=assumption,
                    quoted_subtotal_present_value=subtotal)
        cash = DiscountedPlanningTotal(**base, amount=subtotal, sources=unique_sources(cited))
        if nominal_lifecycle is None:
            return cash, None, []
        data = bid.terms.lifecycle
        years = nominal_lifecycle.horizon_years
        annual_costs = [data.annual_energy, data.annual_maintenance, data.annual_other_operation]
        annual_sum = sum(cost.amount for cost in annual_costs)
        operating_pv = sum(annual_sum / growth ** year for year in range(1, years + 1))
        end_pv = data.end_of_life.amount / growth ** years
        life = DiscountedPlanningTotal(
            **base, amount=(payment_pv + operating_pv + end_pv).quantize(_CENT, rounding=ROUND_HALF_EVEN),
            operating_cost_present_value=operating_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN),
            end_of_life_present_value=end_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN),
            sources=unique_sources([*cited, *[c.evidence for c in annual_costs], data.end_of_life.evidence]),
            notice="Decision-date present value: quoted payment dates use actual days / 365; "
                   "operations and disposal are assumed at year end. Rounded components may differ "
                   "from the total by one cent. Planning only, not an offer or award score.",
        )
    return cash, life, []


@measured
def level_bids(request: BidLevelRequest) -> LeveledBids:
    """Audit itemized base bids and compare complete, same-basis prices. Plugs are estimates."""
    requirements = {item.id: item for item in request.requirements}
    if len(requirements) != len(request.requirements):
        raise ValueError("Required item IDs must be unique.")
    if len({bid.vendor.casefold() for bid in request.bids}) != len(request.bids):
        raise ValueError("Use a unique vendor label for each bid revision being compared.")

    reviews = []
    commercial_mode = request.required_basis is not None or any(
        b.terms or any(line.status == "included" and (line.fixed_charge is not None or line.volume_discount is not None)
                       for line in b.lines)
        for b in request.bids
    )
    peers: dict[str, list[tuple[Money, BidEvidence]]] = {item: [] for item in requirements}
    qualified_sources: set[str] = set()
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
        audits = {line.id: _line_pricing(line, requirements.get(line.id)) for line in bid.lines}
        for line_id, audit in audits.items():
            if audit is not None and audit.status != "reconciled":
                holds.append(f"{line_id}: {audit.reason}")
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
        qualifications = _pricing_qualifications(bid)
        if qualifications:
            qualified_sources.add(bid.vendor)
            holds.extend(
                f"Resolve apparent price condition before comparison ({source.document}, p. {source.page}): {source.quote}"
                for source in qualifications
            )
        rows = {}
        for key, item in requirements.items():
            offer = lines.get(key)
            matches = bool(offer and offer.quantity == item.quantity and _unit(offer.unit) == _unit(item.unit))
            cell = MatrixCell(status=offer.status if offer else "silent", line=offer,
                              matches_quantity_and_unit=matches, pricing_audit=audits.get(key))
            rows[key] = cell
            if not offer or offer.status != "included":
                holds.append(f"{item.item}: {cell.status}, confirm scope and price.")
            elif not matches:
                holds.append(f"{item.item}: resolve the offered quantity and unit.")
        # An individual price can look complete even if another required line
        # is missing. Only whole, comparable offers can anchor a planning plug.
        if not holds:
            for key, row in rows.items():
                offer = row.line
                if offer is not None and offer.extended_price is not None:
                    peers[key].append((offer.extended_price, offer.evidence))
        converted, fx_notes = _planning_fx(bid, request)
        flow, cash_notes = _payment_schedule(bid, request.decision_as_of)
        lifecycle, lifecycle_notes = _lifecycle(bid, request, not holds)
        cash_pv, life_pv, discount_notes = _discounted_planning(bid, request, flow, lifecycle, not holds)
        reviews.append(BidReview(bid=bid, rows=rows, repriced_subtotal=calculated,
                                 subtotal_difference=difference, comparable_subtotal=calculated if not holds else None,
                                 holds=holds, converted_planning_subtotal=converted, payment_cash_flow=flow,
                                 commercial_notes=fx_notes + cash_notes + lifecycle_notes + discount_notes,
                                 lifecycle_planning_total=lifecycle, discounted_cash_flow=cash_pv,
                                 discounted_lifecycle=life_pv))

    for review in reviews:
        if (review.bid.vendor in qualified_sources or review.subtotal_difference != 0
                or review.bid.currency != request.currency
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
        if any(row.pricing_audit and row.pricing_audit.status != "reconciled" for row in review.rows.values()):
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
            "Nominal lifecycle requires a common usage basis and all cost categories. Optional present values use sourced buyer discount assumptions and full dated payment schedules; neither view models escalation or ranks awards.",
            "Planning plugs are medians of prices from at least two complete, comparable bids and cannot qualify a bid for award.",
            "Volume schedules apply only to an exact buyer/quote quantity on an all-units line basis. Fixed charges are not discounted; final extensions use half-even cent rounding.",
            "No technical compliance, delivery date or vendor pre-qualification is assessed here.",
        ],
    )


# =============================================================================
# T7.3: Cash-Flow / NPV Comparison Across Payment Milestones & WACC
# =============================================================================

class MilestoneCashFlow(BaseModel):
    label: str
    percentage: float
    month_offset: float
    nominal_amount: Decimal
    present_value: Decimal


class BidCashFlowInput(BaseModel):
    vendor: Text
    total_price: Money
    currency: Currency
    milestones: Annotated[list[PaymentMilestone], Field(min_length=1)]

    @model_validator(mode="after")
    def require_cash_flow_milestones(self):
        for m in self.milestones:
            if m.label is None or m.percentage is None or m.month_offset is None:
                raise ValueError("Cash-flow milestones need label, percentage and month_offset.")
        return self


class CashFlowNPVResult(BaseModel):
    vendor: str
    currency: str
    annual_wacc: float
    nominal_total: Decimal
    npv_total: Decimal
    financing_delta: Decimal
    weighted_avg_payment_month: float
    milestones: list[MilestoneCashFlow]


class CashFlowComparisonResult(BaseModel):
    annual_wacc: float
    results: list[CashFlowNPVResult]
    ranked_vendors_by_npv: list[str]


def compute_cashflow_npv(
    bid: BidCashFlowInput,
    annual_wacc: float,
) -> CashFlowNPVResult:
    """Discount a bid's milestone payment schedule to present value using annual WACC."""
    if annual_wacc < 0 or annual_wacc >= 1.0:
        raise ValueError("annual_wacc must be in [0.0, 1.0).")
    total_pct = sum(m.percentage for m in bid.milestones)
    if abs(total_pct - 100.0) > 0.05:
        raise ValueError(f"{bid.vendor} payment milestones sum to {total_pct:.2f}%, expected 100%.")

    rows: list[MilestoneCashFlow] = []
    npv_sum = Decimal("0")
    weighted_months = 0.0

    for m in bid.milestones:
        frac = Decimal(str(m.percentage)) / Decimal("100")
        nominal = (bid.total_price * frac).quantize(Decimal("0.01"))
        discount_factor = (1.0 + annual_wacc) ** (m.month_offset / 12.0)
        pv = (nominal / Decimal(str(discount_factor))).quantize(Decimal("0.01"))
        npv_sum += pv
        weighted_months += (m.percentage / 100.0) * m.month_offset
        rows.append(MilestoneCashFlow(
            label=m.label,
            percentage=m.percentage,
            month_offset=m.month_offset,
            nominal_amount=nominal,
            present_value=pv,
        ))

    return CashFlowNPVResult(
        vendor=bid.vendor,
        currency=bid.currency,
        annual_wacc=annual_wacc,
        nominal_total=bid.total_price,
        npv_total=npv_sum,
        financing_delta=bid.total_price - npv_sum,
        weighted_avg_payment_month=round(weighted_months, 2),
        milestones=rows,
    )


def compare_bid_cashflows(
    bids: list[BidCashFlowInput],
    annual_wacc: float,
) -> CashFlowComparisonResult:
    """Compare competing bids on an NPV-adjusted cash-flow basis."""
    if not bids:
        raise ValueError("Supply at least one bid for cash-flow comparison.")
    currencies = {b.currency for b in bids}
    if len(currencies) > 1:
        raise ValueError(f"All bids must share one currency for cash-flow comparison; got {sorted(currencies)}.")
    results = [compute_cashflow_npv(b, annual_wacc) for b in bids]
    ranked = sorted(results, key=lambda r: (r.npv_total, r.vendor.casefold()))
    return CashFlowComparisonResult(
        annual_wacc=annual_wacc,
        results=results,
        ranked_vendors_by_npv=[r.vendor for r in ranked],
    )


# =============================================================================
# T7.10: Total Cost of Ownership (TCO) with Loss Capitalization, Energy, Maint & Spares
# =============================================================================

class TCOParameters(BaseModel):
    evaluation_years: Annotated[int, Field(ge=1, le=50)] = 15
    annual_wacc: Annotated[float, Field(ge=0.0, lt=1.0)] = 0.08
    no_load_loss_capitalization_per_kw: Annotated[float, Field(ge=0.0)] = 0.0
    load_loss_capitalization_per_kw: Annotated[float, Field(ge=0.0)] = 0.0
    electricity_rate_per_kwh: Annotated[float, Field(ge=0.0)] = 0.0
    annual_operating_hours: Annotated[float, Field(ge=0.0, le=8784.0)] = 8760.0
    load_factor: Annotated[float, Field(ge=0.0, le=1.0)] = 0.75


class BidTCOInput(BaseModel):
    vendor: Text
    capex_price: Money
    currency: Currency
    no_load_loss_kw: Annotated[float, Field(ge=0.0)] = 0.0
    load_loss_kw: Annotated[float, Field(ge=0.0)] = 0.0
    energy_consumption_kw: Annotated[float, Field(ge=0.0)] = 0.0
    annual_maintenance_cost: Money = Decimal("0")
    spares_package_cost: Money = Decimal("0")
    installation_and_freight_cost: Money = Decimal("0")


class BidTCOResult(BaseModel):
    vendor: str
    currency: str
    capex_component: Decimal
    loss_capitalization_cost: Decimal
    pv_energy_cost: Decimal
    pv_maintenance_cost: Decimal
    spares_and_ancillary_cost: Decimal
    total_tco: Decimal
    delta_vs_lowest: Decimal = Decimal("0")


class TCOComparisonResult(BaseModel):
    parameters: TCOParameters
    results: list[BidTCOResult]
    ranked_vendors_by_tco: list[str]
    lowest_tco_vendor: str


def _annuity_pv_factor(years: int, rate: float) -> float:
    if rate == 0.0:
        return float(years)
    return (1.0 - (1.0 + rate) ** (-years)) / rate


def compute_bid_tco(bid: BidTCOInput, params: TCOParameters) -> BidTCOResult:
    """Compute present-value Total Cost of Ownership including $/kW loss capitalization."""
    loss_cap = Decimal(str(
        bid.no_load_loss_kw * params.no_load_loss_capitalization_per_kw
        + bid.load_loss_kw * params.load_loss_capitalization_per_kw
    )).quantize(Decimal("0.01"))

    pv_factor = Decimal(str(_annuity_pv_factor(params.evaluation_years, params.annual_wacc)))
    annual_energy = Decimal(str(
        bid.energy_consumption_kw * params.annual_operating_hours * params.load_factor * params.electricity_rate_per_kwh
    ))
    pv_energy = (annual_energy * pv_factor).quantize(Decimal("0.01"))
    pv_maint = (bid.annual_maintenance_cost * pv_factor).quantize(Decimal("0.01"))
    ancillary = (bid.spares_package_cost + bid.installation_and_freight_cost).quantize(Decimal("0.01"))
    total = (bid.capex_price + loss_cap + pv_energy + pv_maint + ancillary).quantize(Decimal("0.01"))

    return BidTCOResult(
        vendor=bid.vendor,
        currency=bid.currency,
        capex_component=bid.capex_price,
        loss_capitalization_cost=loss_cap,
        pv_energy_cost=pv_energy,
        pv_maintenance_cost=pv_maint,
        spares_and_ancillary_cost=ancillary,
        total_tco=total,
    )


def rank_bids_by_tco(bids: list[BidTCOInput], params: TCOParameters) -> TCOComparisonResult:
    """Evaluate and rank competing bids by Total Cost of Ownership."""
    if not bids:
        raise ValueError("Supply at least one bid for TCO ranking.")
    currencies = {b.currency for b in bids}
    if len(currencies) > 1:
        raise ValueError(f"All bids must share one currency for TCO comparison; got {sorted(currencies)}.")
    results = [compute_bid_tco(b, params) for b in bids]
    min_tco = min(r.total_tco for r in results)
    for r in results:
        r.delta_vs_lowest = (r.total_tco - min_tco).quantize(Decimal("0.01"))
    ranked = sorted(results, key=lambda r: (r.total_tco, r.vendor.casefold()))
    return TCOComparisonResult(
        parameters=params,
        results=results,
        ranked_vendors_by_tco=[r.vendor for r in ranked],
        lowest_tco_vendor=ranked[0].vendor,
    )


# =============================================================================
# T7.11: Warranty Duration, Start-Trigger & Exclusion Comparison
# =============================================================================

WarrantyStartTrigger = Literal[
    "shipment",
    "delivery",
    "commissioning",
    "beneficial_use",
    "substantial_completion",
    "unknown",
]


class WarrantyTerms(BaseModel):
    vendor: Text
    duration_months: Annotated[int, Field(ge=0)]
    start_trigger: WarrantyStartTrigger = "unknown"
    max_shelf_life_months: Annotated[int, Field(ge=0)] | None = None
    includes_labor: bool = True
    includes_parts: bool = True
    includes_travel_freight: bool = False
    exclusions: list[str] = Field(default_factory=list)
    response_sla_hours: int | None = None
    evidence: BidEvidence | None = None


class WarrantyBenchmarkBasis(BaseModel):
    required_duration_months: Annotated[int, Field(ge=1)] = 12
    preferred_start_trigger: WarrantyStartTrigger = "commissioning"
    project_storage_delay_months: Annotated[int, Field(ge=0)] = 0
    require_labor: bool = True
    require_parts: bool = True
    disallowed_exclusions: list[str] = Field(default_factory=list)


class WarrantyReview(BaseModel):
    vendor: str
    stated_duration_months: int
    start_trigger: WarrantyStartTrigger
    effective_operating_months: int
    meets_duration: bool
    gap_months: int
    missing_coverage: list[str] = Field(default_factory=list)
    flagged_exclusions: list[str] = Field(default_factory=list)
    holds: list[str] = Field(default_factory=list)
    compliant: bool


class WarrantyComparisonResult(BaseModel):
    basis: WarrantyBenchmarkBasis
    reviews: list[WarrantyReview]
    compliant_vendors: list[str]
    ranked_vendors_by_coverage: list[str]


def compare_warranties(
    warranties: list[WarrantyTerms],
    basis: WarrantyBenchmarkBasis,
) -> WarrantyComparisonResult:
    """Compare vendor warranties normalizing for start-trigger, site storage delay, and exclusions."""
    reviews: list[WarrantyReview] = []
    disallowed = [d.strip().lower() for d in basis.disallowed_exclusions if d.strip()]

    for w in warranties:
        # If warranty starts at shipment or delivery, site storage/installation consumes operating warranty
        if w.start_trigger in {"shipment", "delivery"}:
            effective = max(0, w.duration_months - basis.project_storage_delay_months)
        elif w.start_trigger == "unknown":
            effective = max(0, w.duration_months - basis.project_storage_delay_months)
        else:
            effective = w.duration_months

        if w.max_shelf_life_months is not None and w.start_trigger in {"commissioning", "beneficial_use", "substantial_completion"}:
            # e.g., "12 months from commissioning or 18 months from shipment, whichever is earlier"
            cap_operating = max(0, w.max_shelf_life_months - basis.project_storage_delay_months)
            effective = min(effective, cap_operating)

        gap = max(0, basis.required_duration_months - effective)
        meets_duration = effective >= basis.required_duration_months

        missing_cov: list[str] = []
        if basis.require_labor and not w.includes_labor:
            missing_cov.append("labor")
        if basis.require_parts and not w.includes_parts:
            missing_cov.append("parts")

        flagged_excl = [
            excl for excl in w.exclusions
            if any(bad in excl.lower() for bad in disallowed)
        ]

        holds: list[str] = []
        if w.start_trigger == "unknown":
            holds.append("Confirm warranty start trigger.")
        if not meets_duration:
            holds.append(f"Effective operating warranty ({effective} mo) is {gap} mo below required {basis.required_duration_months} mo.")
        if missing_cov:
            holds.append(f"Warranty excludes required coverage: {', '.join(missing_cov)}.")
        if flagged_excl:
            holds.append(f"Disallowed warranty exclusions present: {'; '.join(flagged_excl)}.")

        reviews.append(WarrantyReview(
            vendor=w.vendor,
            stated_duration_months=w.duration_months,
            start_trigger=w.start_trigger,
            effective_operating_months=effective,
            meets_duration=meets_duration,
            gap_months=gap,
            missing_coverage=missing_cov,
            flagged_exclusions=flagged_excl,
            holds=holds,
            compliant=not holds,
        ))

    ranked = sorted(
        reviews,
        key=lambda r: (not r.compliant, -r.effective_operating_months, len(r.holds), r.vendor.casefold()),
    )
    return WarrantyComparisonResult(
        basis=basis,
        reviews=reviews,
        compliant_vendors=[r.vendor for r in reviews if r.compliant],
        ranked_vendors_by_coverage=[r.vendor for r in ranked],
    )


# =============================================================================
# T7.1 Adapter: Build CommercialBid from ExtractedCommercialTerms
# =============================================================================

def build_bid_from_extracted_terms(
    terms: ExtractedCommercialTerms,
    *,
    default_valid_through: date | None = None,
) -> CommercialBid:
    """Convert ExtractedCommercialTerms into a CommercialBid for `level_bids`."""
    if not terms.vendor:
        raise ValueError("ExtractedCommercialTerms is missing vendor.")
    if not terms.currency:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing currency.")
    if terms.quoted_subtotal is None:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing quoted_subtotal.")
    valid_dt = terms.valid_through or default_valid_through
    if valid_dt is None:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing valid_through.")

    doc_ev = BidEvidence(
        document=terms.document,
        page=1,
        quote=f"Vendor: {terms.vendor}; Currency: {terms.currency}; Subtotal: {terms.quoted_subtotal}",
    )
    val_ev = BidEvidence(
        document=terms.document,
        page=1,
        quote=f"Valid through: {valid_dt.isoformat()}",
    )
    bid_lines: list[BidLine] = []
    for ln in terms.lines:
        bid_lines.append(BidLine(
            id=ln.item_id,
            status=ln.status,
            quantity=ln.quantity,
            unit=ln.unit,
            extended_price=ln.extended_price,
            evidence=BidEvidence(document=terms.document, page=1, quote=ln.quote),
        ))

    return CommercialBid(
        vendor=terms.vendor,
        currency=terms.currency,
        quoted_subtotal=terms.quoted_subtotal,
        subtotal_evidence=doc_ev,
        valid_through=valid_dt,
        validity_evidence=val_ev,
        lines=bid_lines,
    )
