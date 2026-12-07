"""Commercial leveling of competing, transcribed bids against one buyer scope."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, Field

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


class BidLine(BaseModel, extra="forbid"):
    id: Text
    status: Status
    quantity: Quantity | None = None
    unit: Text | None = None
    extended_price: Money | None = None
    evidence: BidEvidence


class CommercialBid(BaseModel, extra="forbid"):
    vendor: Text
    currency: Currency
    quoted_subtotal: Money
    subtotal_evidence: BidEvidence
    valid_through: date
    validity_evidence: BidEvidence
    lines: Annotated[list[BidLine], Field(max_length=250)]


class BidLevelRequest(BaseModel, extra="forbid"):
    requirements: Annotated[list[BidRequirement], Field(min_length=1, max_length=250)]
    bids: Annotated[list[CommercialBid], Field(min_length=2, max_length=200)]
    decision_as_of: date
    currency: Currency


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


@measured
def level_bids(request: BidLevelRequest) -> LeveledBids:
    """Audit itemized base bids and compare complete, same-basis prices. Plugs are estimates."""
    requirements = {item.id: item for item in request.requirements}
    if len(requirements) != len(request.requirements):
        raise ValueError("Required item IDs must be unique.")
    if len({bid.vendor.casefold() for bid in request.bids}) != len(request.bids):
        raise ValueError("Use a unique vendor label for each bid revision being compared.")

    reviews = []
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
        reviews.append(BidReview(bid=bid, rows=rows, repriced_subtotal=calculated,
                                 subtotal_difference=difference, comparable_subtotal=calculated if not holds else None,
                                 holds=holds))

    for review in reviews:
        if (review.subtotal_difference != 0 or review.bid.currency != request.currency
                or review.bid.valid_through < request.decision_as_of):
            continue
        if any(row.status in {"qualified", "alternate"} or (row.status == "included" and not row.matches_quantity_and_unit)
               for row in review.rows.values()):
            continue
        if any(line.id not in requirements for line in review.bid.lines):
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
            "Prices are transcribed evidence, not offers; taxes, freight, escalation and payment terms are not normalized.",
            "Planning plugs are medians of at least two clean peer prices and cannot qualify a bid for award.",
            "No technical compliance, delivery date or vendor pre-qualification is assessed here.",
        ],
    )


# =============================================================================
# T7.3: Cash-Flow / NPV Comparison Across Payment Milestones & WACC
# =============================================================================

class PaymentMilestone(BaseModel):
    label: Text
    percentage: Annotated[float, Field(gt=0, le=100)]
    month_offset: Annotated[float, Field(ge=0)]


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
