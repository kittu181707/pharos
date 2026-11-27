"""Deterministic checks on normalized facts supplied by the caller."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator


class CitedFact(BaseModel, extra="forbid"):
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="Reference to the originating document revision and page, or record and row."
    )


class MassFact(CitedFact):
    value: Decimal = Field(ge=0, max_digits=12, decimal_places=3, description="Kilograms per lift.")


class WeightResult(BaseModel):
    status: Literal["exceeds_limit", "within_weight_limit", "needs_data", "needs_review"]
    gross_kg: Decimal | None
    reason: str
    sources: dict[str, str]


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
    return WeightResult(status=status, gross_kg=gross, reason=reason, sources=sources)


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


class ArrivalResult(BaseModel):
    status: Literal["conditional_on_quoted_terms", "needs_approval_date"]
    weeks_after_approval: tuple[int, int]
    onsite_week_range: tuple[int, int] | None
    reason: str
    sources: dict[str, str]


def estimate_arrival(
    quoted_production_weeks: ProductionRange,
    transit_weeks: WeekFact,
    approval_week: WeekFact | None = None,
) -> ArrivalResult:
    """Calculate on-site weeks for a vendor quote starting at drawing approval.

    Transit follows production. All values use one project calendar. The output
    is a conditional quote range, not a vendor commitment or a statistical forecast.
    """
    earliest = quoted_production_weeks.minimum + transit_weeks.value
    latest = quoted_production_weeks.maximum + transit_weeks.value
    sources = {"quoted_production_weeks": quoted_production_weeks.source, "transit_weeks": transit_weeks.source}
    if approval_week is None:
        return ArrivalResult(
            status="needs_approval_date", weeks_after_approval=(earliest, latest), onsite_week_range=None,
            reason="Request the approval week to place this interval on the project schedule.", sources=sources,
        )
    sources["approval_week"] = approval_week.source
    return ArrivalResult(
        status="conditional_on_quoted_terms", weeks_after_approval=(earliest, latest),
        onsite_week_range=(approval_week.value + earliest, approval_week.value + latest),
        reason="Approval week plus quoted production duration plus transit; no other delays included.",
        sources=sources,
    )
