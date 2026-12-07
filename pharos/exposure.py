"""Compare completion scenarios under explicit, sourced late-week contract terms."""
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, TypeAdapter, ValidationError, model_validator

NonnegativeMoney = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class _DelayTerm(BaseModel, extra="forbid"):
    milestone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    due_week: Annotated[int, Field(ge=0, strict=True)]
    currency: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class WeeklyDelayTerm(_DelayTerm):
    basis: Literal["flat_uncapped_per_late_week"]
    amount: NonnegativeMoney


class CappedDelayTerm(_DelayTerm):
    basis: Literal["flat_capped_per_late_week"]
    amount: NonnegativeMoney
    cap: NonnegativeMoney


class LateWeekTier(BaseModel, extra="forbid"):
    through_late_week: Annotated[int, Field(gt=0, strict=True)] | None
    amount_per_week: NonnegativeMoney


class TieredDelayTerm(_DelayTerm):
    basis: Literal["tiered_per_late_week"]
    tiers: Annotated[list[LateWeekTier], Field(min_length=2, max_length=16)]
    cap: NonnegativeMoney | None = None

    @model_validator(mode="after")
    def check_tiers(self):
        bounds = [tier.through_late_week for tier in self.tiers]
        finite = bounds[:-1]
        if bounds[-1] is not None or any(v is None for v in finite) or finite != sorted(set(finite)):
            raise ValueError("Use strictly increasing inclusive late-week bounds and one final open-ended tier.")
        return self


DelayTerm = Annotated[WeeklyDelayTerm | CappedDelayTerm | TieredDelayTerm, Field(discriminator="basis")]
_TERMS = TypeAdapter(DelayTerm)


def _penalty(term: _DelayTerm, weeks: int | float) -> Decimal:
    late = max(Decimal(0), Decimal(str(weeks)))
    if isinstance(term, TieredDelayTerm):
        lower = Decimal(0)
        total = Decimal(0)
        for tier in term.tiers:
            ceiling = Decimal(tier.through_late_week) if tier.through_late_week is not None else late
            total += max(Decimal(0), min(late, ceiling) - lower) * tier.amount_per_week
            lower = ceiling
            if lower >= late:
                break
        return min(total, term.cap) if term.cap is not None else total
    total = late * term.amount
    return min(total, term.cap) if isinstance(term, CappedDelayTerm) else total


def add_delay_exposure(options: list[dict], raw_term: object, milestone_name: str | None,
                       baseline_completion: int, duration_known: bool) -> None:
    """Enrich each option; a modeled contractual exposure never clears procurement holds."""
    if raw_term is None:
        return
    try:
        term = _TERMS.validate_python(raw_term)
    except ValidationError:
        for option in options:
            option["delay_exposure"] = {
                "status": "needs_data",
                "reason": "Supply a sourced flat uncapped, flat capped or tiered weekly term, currency, named milestone and contractual due week.",
            }
        return

    for option in options:
        exposure = {"term": term.model_dump(mode="json"), "status": "needs_data"}
        option["delay_exposure"] = exposure
        if not duration_known or not isinstance(milestone_name, str) or term.milestone.casefold() != milestone_name.strip().casefold():
            exposure["reason"] = "Confirm the contractual milestone and its post-handoff duration. A handoff date is not a completion date."
            continue
        baseline_late = max(0, baseline_completion - term.due_week)
        baseline_penalty = _penalty(term, baseline_late)
        exposure.update(status="conditional_scenario", baseline_completion_week=baseline_completion,
                        baseline_late_weeks=baseline_late, baseline_exposure=float(baseline_penalty))
        cost = option["incremental_cost"]
        same_currency = cost is not None and cost["currency"] == term.currency
        spend = None
        if same_currency:
            # Apply the reviewed money precision to cost as well as the contract
            # rate. Never round a sub-cent quote into a free (or priced) option.
            candidate = Decimal(str(cost["amount"]))
            if candidate.is_finite() and candidate >= 0 and (
                candidate.normalize().as_tuple().exponent >= -2 and candidate.adjusted() < 12
            ):
                spend = candidate
        for bound in ("best", "conservative"):
            completion = baseline_completion - option[f"recovery_weeks_{bound}"]
            late = max(0, completion - term.due_week)
            avoided = baseline_late - late  # negative if this option increases lateness
            option_penalty = _penalty(term, late)
            gross = baseline_penalty - option_penalty
            net = roi = None
            if spend is not None:
                net = gross - spend
                if spend > 0:
                    try:
                        roi = round(100 * net / spend, 2)
                    except InvalidOperation:
                        # An unrepresentably large percentage must not erase
                        # a known gross exposure or otherwise block review.
                        pass
            exposure[bound] = dict(completion_week=completion, late_weeks=late, avoided_late_weeks=avoided,
                                   option_exposure=float(option_penalty), gross_avoided=float(gross),
                                   net_benefit=float(net) if net is not None else None,
                                   roi_percent=float(roi) if roi is not None else None)
        if spend is not None:
            exposure["reason"] = ("Conditional on the modeled completion weeks, open approvals and the stated single-milestone term.")
        elif same_currency:
            exposure["reason"] = ("Net benefit and ROI withheld: the incremental cost is outside the modeled money "
                                  "precision or range (nonnegative, at most 12 integral and two fractional digits).")
        else:
            exposure["reason"] = ("Net benefit and ROI withheld: the full incremental cost in the term currency is unavailable.")
