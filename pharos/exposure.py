"""Compare completion scenarios under explicit, sourced late-week contract terms."""
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, NamedTuple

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



class _CostRange(BaseModel, extra="forbid"):
    quote_id: Annotated[str, StringConstraints(min_length=1, max_length=256)]
    low: NonnegativeMoney
    high: NonnegativeMoney
    currency: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]
    scope: Literal["full_incremental_cost"]
    assumption: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]


class CostRangeInput(NamedTuple):
    """Input attached to one standalone quote, never to a priced or unresolved bundle."""

    raw: object
    quote_source: str | None
    blocked: bool


def _recovery_cost_range(
    input_: CostRangeInput, quote_id: str, currency: str,
) -> tuple[_CostRange | None, str]:
    if input_.blocked:
        return None, "A firm or unresolved cost component, scope, condition, or validity prevents a standalone cost-range scenario."
    try:
        bounds = _CostRange.model_validate(input_.raw)
    except ValidationError:
        return None, "Supply exact sourced low and high amounts, quote ID, currency, full incremental cost scope and an assumption."
    if bounds.quote_id != quote_id or not input_.quote_source or bounds.source != input_.quote_source.strip():
        return None, "The cost range must cite the same explicit source and quote ID as this expedite option."
    if bounds.currency != currency:
        return None, "The cost range currency must match the delay term; no currency conversion is assumed."
    if bounds.low > bounds.high:
        return None, "The cost range low amount must not exceed the high amount."
    return bounds, ""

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
                       baseline_completion: int, duration_known: bool, *,
                       cost_ranges: dict[str, CostRangeInput] | None = None) -> None:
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
        bounds = None
        range_scenario = {}
        if cost_ranges and option["type"] == "expedite" and option["id"] in cost_ranges:
            bounds, range_reason = _recovery_cost_range(cost_ranges[option["id"]], option["id"], term.currency)
            if bounds is None:
                range_scenario = {"status": "needs_data", "reason": range_reason}
            else:
                range_scenario = {
                    "status": "conditional_scenario",
                    "basis": "Gross avoided delay exposure minus the supplied cost endpoints at each modeled completion date.",
                    "source_verification": "caller_supplied",
                    "range": bounds.model_dump(mode="json"),
                    "limitations": (
                        "Assumes the same full incremental cost bounds apply at both modeled dates. "
                        "Not an authenticated quote, firm price, probability estimate, or authorization."
                    ),
                }
            exposure["cost_range_scenario"] = range_scenario
        for bound in ("best", "conservative"):
            completion = baseline_completion - option[f"recovery_weeks_{bound}"]
            late = max(0, completion - term.due_week)
            avoided = baseline_late - late  # negative if this option increases lateness
            option_penalty = _penalty(term, late)
            gross = baseline_penalty - option_penalty
            if bounds is not None:
                range_scenario[bound] = {
                    # Decimal strings preserve exact scenario endpoints in JSON.
                    "net_benefit_low": format(gross - bounds.high, "f"),
                    "net_benefit_high": format(gross - bounds.low, "f"),
                }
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
