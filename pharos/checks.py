"""Deterministic checks on normalized facts supplied by the caller."""

from decimal import Decimal
from fractions import Fraction
from math import ceil, floor
from statistics import median
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .telemetry import ReviewedOutput, measured


class CitedFact(BaseModel, extra="forbid"):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="Reference to the originating document revision and page, or record and row."
    )


class MassFact(CitedFact):
    value: Decimal = Field(ge=0, max_digits=12, decimal_places=3, description="Kilograms per lift.")


class WeightResult(ReviewedOutput):
    status: Literal["exceeds_limit", "within_weight_limit", "needs_data", "needs_review"]
    gross_kg: Decimal | None
    reason: str
    sources: dict[str, str]
    review_owner: ClassVar[str] = "buyer_engineer"



@measured
def check_elevator_load(
    section_kg: MassFact,
    limit_kg: MassFact,
    additional_load_kg: MassFact | None = None,
    documented_gross_kg: MassFact | None = None,
) -> WeightResult:
    """Check one lift against its elevator payload limit. This checks weight only.

    Additional load includes ALL other payload, including rigging. A documented
    gross load already includes it. Omit unknown masses; do not enter zero for them.
    """
    if section_kg.value == 0 or limit_kg.value == 0:
        raise ValueError("Section mass and elevator limit must both be positive.")

    sources = {"section_kg": section_kg.source, "limit_kg": limit_kg.source}
    gross = None
    if additional_load_kg is not None:
        sources["additional_load_kg"] = additional_load_kg.source
        gross = section_kg.value + additional_load_kg.value
    if documented_gross_kg is not None:
        sources["documented_gross_kg"] = documented_gross_kg.source
        declared = documented_gross_kg.value
        if declared < section_kg.value or (gross is not None and declared != gross):
            return WeightResult(
                status="needs_review", gross_kg=None, sources=sources,
                reason="Reconcile the documented gross weight with the section and payload records.",
                confidence=0.5,
                confidence_basis="The documented gross load and the component masses conflict; the arithmetic cannot be trusted until reconciled.",
                needs_human=["Reconcile the documented gross weight with the section and additional payload records."],
                limitations=["Checks one lift against one payload limit; it does not assess rigging, route, floor or door constraints."],
            )
        gross = declared

    if section_kg.value > limit_kg.value:
        status = "exceeds_limit"
        reason = "The section alone exceeds the documented elevator limit."
    elif gross is None:
        status = "needs_data"
        reason = "Request the complete gross weight per lift or the weight of all additional payload."
    elif gross > limit_kg.value:
        status = "exceeds_limit"
        reason = "The gross transported load exceeds the documented elevator limit."
    else:
        status = "within_weight_limit"
        reason = "The gross transported load is at or below the limit for this weight check only."
    return WeightResult(
        status=status, gross_kg=gross, reason=reason, sources=sources,
        confidence=1.0 if status in {"within_weight_limit", "exceeds_limit"} else 0.0,
        confidence_basis=(
            "All masses needed for this weight check are supplied with sources; delivery handling is unmeasured."
            if status in {"within_weight_limit", "exceeds_limit"}
            else "A complete gross load was not supplied; no pass or fail is issued."
        ),
        needs_human=[reason] if status == "needs_data" else [],
        limitations=["Checks one lift against one payload limit; it does not assess rigging, route, floor or door constraints."],
    )


WholeWeeks = Annotated[int, Field(strict=True, ge=0)]


class WeekFact(CitedFact):
    value: WholeWeeks


class ProductionRange(CitedFact):
    minimum: WholeWeeks
    maximum: WholeWeeks

    @model_validator(mode="after")
    def check_order(self):
        if self.minimum > self.maximum:
            raise ValueError("Minimum production duration cannot exceed the maximum.")
        return self


class ComparableObservation(CitedFact):
    """One delivered order comparable to this one: what was quoted and what actually happened, from the same start event."""

    quoted_weeks: WholeWeeks
    actual_weeks: WholeWeeks
    observation_id: str | None = Field(default=None, min_length=1, max_length=200)


MIN_COMPARABLES = 5


class ReferenceRange(BaseModel):
    observations: int
    slip_ratio_min: float
    slip_ratio_median: float
    slip_ratio_max: float
    weeks_after_start: tuple[int, int]
    basis: str


class EmpiricalForecast(BaseModel):
    observations: int
    median_arrival_week: int
    upper_arrival_week: int
    nominal_one_sided_coverage: float
    order_statistic_rank: int
    sources: list[str]
    assumption: str = "Coverage uses exchangeability of independent, comparable production delays. Comparability is supplied by the buyer."


class ArrivalResult(ReviewedOutput):
    status: Literal["conditional_on_quoted_terms", "needs_approval_date", "needs_order_date"]
    weeks_after_approval: tuple[int, int] | None  # set when the quote starts at drawing approval
    onsite_week_range: tuple[int, int] | None
    reason: str
    sources: dict[str, str]
    confidence: float = Field(ge=0, le=1, description="Completeness of the dated quote calculation, not probability of delivery.")
    confidence_basis: str
    start: Literal["approval", "order"] = "approval"
    weeks_after_start: tuple[int, int] | None = None
    reference: ReferenceRange | None = None
    reference_onsite_week_range: tuple[int, int] | None = None
    reference_note: str | None = None
    latest_release_week: int | None = Field(
        default=None, description="Latest start (order or approval) week that still meets need_week: need week minus the "
                                  "longest quoted production minus transit. Negative means it was already too late at week 0.")
    latest_release_basis: str | None = None

    review_owner: ClassVar[str] = "project_planner"
    empirical_forecast: EmpiricalForecast | None = None


def _reference(obs: list[ComparableObservation], earliest: int, latest: int, transit: int) -> tuple[ReferenceRange | None, str | None]:
    """Spread of what comparable orders actually did against their quotes. Not a percentile forecast."""
    if not obs:
        return None, None
    if len(obs) < MIN_COMPARABLES:
        return None, f"{len(obs)} comparable observation(s) supplied; at least {MIN_COMPARABLES} are needed before any reference range is shown."
    ratios = sorted(Fraction(o.actual_weeks, o.quoted_weeks) for o in obs if o.quoted_weeks > 0)
    if len(ratios) < MIN_COMPARABLES:
        return None, "Too few comparable observations have a positive quoted duration."
    prod_min, prod_max = earliest - transit, latest - transit
    lo = floor(prod_min * ratios[0]) + transit
    hi = ceil(prod_max * ratios[-1]) + transit
    return ReferenceRange(
        observations=len(ratios), slip_ratio_min=round(ratios[0], 3), slip_ratio_median=round(median(ratios), 3),
        slip_ratio_max=round(ratios[-1], 3), weeks_after_start=(lo, hi),
        basis=f"the observed spread of actual against quoted duration over {len(ratios)} comparable orders, applied to this quote; not a statistical forecast",
    ), None


def _optimistic_quote(obs: list[ComparableObservation], production: ProductionRange) -> str | None:
    """Flag a quoted production duration shorter than what comparable delivered orders actually took.

    The reference distribution is the observed actual duration of the comparable orders (nearest-rank P10 and the
    minimum). A quote whose longest figure is still below that P10, or below the historical minimum, is optimistic.
    """
    actual = sorted(o.actual_weeks for o in obs)
    if len(actual) < MIN_COMPARABLES:
        return None
    p10 = actual[max(0, ceil(Fraction(len(actual), 10)) - 1)]
    longest = production.maximum
    ids = ", ".join(sorted({o.source for o in obs})[:5])
    if longest < actual[0]:
        return (f"Quoted production of {longest} week(s) is below the historical minimum of {actual[0]} weeks across "
                f"{len(actual)} comparable delivered orders (P10 {p10}; {ids}): optimistic; confirm in writing with the supplier.")
    if longest < p10:
        return (f"Quoted production of {longest} week(s) is below the P10 of {p10} weeks for {len(actual)} comparable "
                f"delivered orders ({ids}): optimistic; confirm in writing with the supplier.")
    return None


def _unique_observations(raw: list[ComparableObservation]) -> tuple[list[ComparableObservation], str | None]:
    unique: dict[str, ComparableObservation] = {}
    mismatches = set()
    for row in raw:
        key = (row.observation_id or row.source).strip().casefold()
        previous = unique.get(key)
        if previous and (previous.quoted_weeks, previous.actual_weeks) != (row.quoted_weeks, row.actual_weeks):
            mismatches.add(key)
        unique[key] = row
    rows = [record for key, record in unique.items() if key not in mismatches]
    if len(rows) == len(raw):
        return rows, None
    return rows, "Repeated records were counted once and contradictory observation IDs were excluded."


def _empirical_forecast(obs: list[ComparableObservation], production: ProductionRange, offset: int) -> EmpiricalForecast | None:
    rows = [row for row in obs if row.quoted_weeks > 0]
    n = len(rows)
    # Finite-sample order statistic. A rank greater than n means there is no finite 90% bound.
    rank = ceil(Fraction(9 * (n + 1), 10))
    if rank > n:
        return None
    ratios = sorted(Fraction(row.actual_weeks, row.quoted_weeks) for row in rows)
    midpoint = Fraction(production.minimum + production.maximum, 2)
    return EmpiricalForecast(observations=n, median_arrival_week=offset + ceil(midpoint * median(ratios)),
                             upper_arrival_week=offset + ceil(production.maximum * ratios[rank - 1]),
                             nominal_one_sided_coverage=0.9, order_statistic_rank=rank,
                             sources=[row.source for row in rows])


@measured
def estimate_arrival(
    quoted_production_weeks: ProductionRange,
    transit_weeks: WeekFact,
    approval_week: WeekFact | None = None,
    start: Literal["approval", "order"] = "approval",
    order_week: WeekFact | None = None,
    comparable_observations: list[ComparableObservation] | None = None,
    need_week: WeekFact | None = None,
) -> ArrivalResult:
    """Calculate on-site weeks for a vendor quote that starts at drawing approval (default) or at order placement.

    Transit follows production. All values use one project calendar. The output is a conditional
    quote range, not a vendor commitment. Comparable delivered orders, if at least five are given,
    add a reference range showing how far comparable orders slipped against their quotes; it is the
    observed spread. At least nine distinct, usable orders can also yield a nominal 90%
    one-sided prediction bound under the stated comparability assumption.
    """
    earliest = quoted_production_weeks.minimum + transit_weeks.value
    latest = quoted_production_weeks.maximum + transit_weeks.value
    sources = {"quoted_production_weeks": quoted_production_weeks.source, "transit_weeks": transit_weeks.source}
    observations, duplicate_note = _unique_observations(comparable_observations or [])
    reference, note = _reference(observations, earliest, latest, transit_weeks.value)
    optimistic = _optimistic_quote(observations, quoted_production_weeks)
    note = " ".join(filter(None, (duplicate_note, note))) or None
    latest_release = latest_basis = None
    if need_week is not None:
        sources["need_week"] = need_week.source
        latest_release = need_week.value - quoted_production_weeks.maximum - transit_weeks.value
        latest_basis = (f"need week {need_week.value} ({need_week.source}) minus longest quoted production "
                        f"{quoted_production_weeks.maximum} ({quoted_production_weeks.source}) minus transit "
                        f"{transit_weeks.value} ({transit_weeks.source})")
    if comparable_observations:
        sources["comparable_observations"] = "; ".join(sorted({o.source for o in comparable_observations}))[:300]
    anchor, anchor_name, status_needed = (approval_week, "approval_week", "needs_approval_date") if start == "approval" else (order_week, "order_week", "needs_order_date")
    common = dict(start=start, weeks_after_start=(earliest, latest), reference=reference, reference_note=note,
                  latest_release_week=latest_release, latest_release_basis=latest_basis)
    after_approval = (earliest, latest) if start == "approval" else None
    if anchor is None:
        what = "approval" if start == "approval" else "order"
        return ArrivalResult(
            status=status_needed, weeks_after_approval=after_approval, onsite_week_range=None,
            confidence=0.0, confidence_basis="No sourced start week; only elapsed durations can be calculated.",
            reason=f"Request the {what} week to place this interval on the project schedule.", sources=sources, **common,
            needs_human=[f"Supply the {what} week with a source to place this interval on the project calendar.",
                         *([optimistic] if optimistic else [])],
            limitations=[
                "Calculates a conditional quote range; it does not predict supplier reliability.",
                "Calendar time assumes one project week equals one week of production and transit.",
            ],
        )
    sources[anchor_name] = anchor.source
    base = anchor.value
    window = (base + earliest, base + latest)
    timing = []
    if need_week is not None and window[1] >= need_week.value:
        slack = need_week.value - window[1]
        timing.append(
            f"Latest on-site week {window[1]} against need week {need_week.value} ({need_week.source}): "
            + ("zero float, no buffer; any slip makes it late" if slack == 0 else f"late by {-slack} week(s)")
            + f". Latest release week was {latest_release} ({latest_basis}).")
    ref_window = (base + reference.weeks_after_start[0], base + reference.weeks_after_start[1]) if reference else None
    return ArrivalResult(
        status="conditional_on_quoted_terms", weeks_after_approval=after_approval, onsite_week_range=window,
        confidence=1.0, confidence_basis="All inputs for the conditional calendar calculation were supplied with references; delivery reliability is unmeasured.",
        reason=f"{'Approval' if start == 'approval' else 'Order'} week plus quoted production duration plus transit; no other delays included.",
        sources=sources, reference_onsite_week_range=ref_window,
        empirical_forecast=_empirical_forecast(observations, quoted_production_weeks, base + transit_weeks.value), **common,
        needs_human=[x for x in (note, optimistic, *timing) if x],
        limitations=[
            "Calculates a conditional quote range; it does not predict supplier reliability.",
            "Calendar time assumes one project week equals one week of production and transit.",
            "Reference ranges, when shown, are the observed spread of comparable orders, not a percentile forecast.",
        ],
    )
