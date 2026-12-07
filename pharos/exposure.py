"""Compare completion dates under documented flat, capped, tiered, or milestone-specific LD terms and sourced cost ranges."""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
CurrencyCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
MoneyAmount = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class WeeklyDelayTerm(BaseModel, extra="forbid"):
    basis: Literal["flat_uncapped_per_late_week"]
    milestone: NonBlank
    due_week: Annotated[int, Field(ge=0, strict=True)]
    amount: MoneyAmount
    currency: CurrencyCode
    source: NonBlank


class DelayTier(BaseModel, extra="forbid"):
    """One marginal weekly rate tier up to `up_to_late_weeks` (inclusive); None means unbounded."""

    up_to_late_weeks: Annotated[int, Field(ge=1, strict=True)] | None = None
    amount: MoneyAmount


class CappedWeeklyDelayTerm(BaseModel, extra="forbid"):
    basis: Literal["capped_per_late_week"]
    milestone: NonBlank
    due_week: Annotated[int, Field(ge=0, strict=True)]
    amount: MoneyAmount
    cap_amount: MoneyAmount
    currency: CurrencyCode
    source: NonBlank


class TieredWeeklyDelayTerm(BaseModel, extra="forbid"):
    basis: Literal["tiered_per_late_week"]
    milestone: NonBlank
    due_week: Annotated[int, Field(ge=0, strict=True)]
    tiers: Annotated[list[DelayTier], Field(min_length=1)]
    cap_amount: MoneyAmount | None = None
    currency: CurrencyCode
    source: NonBlank

    @model_validator(mode="after")
    def validate_tiers(self) -> "TieredWeeklyDelayTerm":
        prev = 0
        for idx, tier in enumerate(self.tiers):
            if tier.up_to_late_weeks is None:
                if idx != len(self.tiers) - 1:
                    raise ValueError("Unbounded tier must be last.")
            else:
                if tier.up_to_late_weeks <= prev:
                    raise ValueError("Tier up_to_late_weeks must be strictly increasing.")
                prev = tier.up_to_late_weeks
        return self


class MilestonePenalty(BaseModel, extra="forbid"):
    milestone: NonBlank
    due_week: Annotated[int, Field(ge=0, strict=True)]
    amount: MoneyAmount | None = None
    tiers: list[DelayTier] | None = None
    cap_amount: MoneyAmount | None = None

    @model_validator(mode="after")
    def validate_rate_or_tiers(self) -> "MilestonePenalty":
        if self.amount is None and not self.tiers:
            raise ValueError("MilestonePenalty requires either amount or tiers.")
        return self


class MilestoneScheduleDelayTerm(BaseModel, extra="forbid"):
    basis: Literal["milestone_schedule"]
    milestones: Annotated[list[MilestonePenalty], Field(min_length=1)]
    aggregate_cap_amount: MoneyAmount | None = None
    currency: CurrencyCode
    source: NonBlank


class SourcedCostRange(BaseModel, extra="forbid"):
    """Sourced incremental cost range for recovery option evaluation."""

    low: MoneyAmount
    high: MoneyAmount
    currency: CurrencyCode
    source: NonBlank

    @model_validator(mode="after")
    def validate_bounds(self) -> "SourcedCostRange":
        if self.low > self.high:
            raise ValueError("Cost range low cannot exceed high.")
        return self


DelayTerm = WeeklyDelayTerm | CappedWeeklyDelayTerm | TieredWeeklyDelayTerm | MilestoneScheduleDelayTerm


def _validate_term(raw_term: object) -> DelayTerm:
    if not isinstance(raw_term, dict):
        raise ValueError("Term must be a mapping.")
    basis = raw_term.get("basis")
    if basis == "flat_uncapped_per_late_week":
        return WeeklyDelayTerm.model_validate(raw_term)
    if basis == "capped_per_late_week":
        return CappedWeeklyDelayTerm.model_validate(raw_term)
    if basis == "tiered_per_late_week":
        return TieredWeeklyDelayTerm.model_validate(raw_term)
    if basis == "milestone_schedule":
        return MilestoneScheduleDelayTerm.model_validate(raw_term)
    raise ValueError(f"Unsupported delay term basis: {basis!r}")


def _compute_tiered_ld(late_weeks: int, tiers: list[DelayTier], cap_amount: Decimal | None) -> Decimal:
    if late_weeks <= 0:
        return Decimal("0.00")
    total = Decimal("0.00")
    prev_limit = 0
    for tier in tiers:
        if tier.up_to_late_weeks is None:
            weeks_in_tier = max(0, late_weeks - prev_limit)
        else:
            weeks_in_tier = max(0, min(late_weeks, tier.up_to_late_weeks) - prev_limit)
            prev_limit = tier.up_to_late_weeks
        total += tier.amount * Decimal(weeks_in_tier)
        if late_weeks <= prev_limit:
            break
    if cap_amount is not None and total > cap_amount:
        return cap_amount
    return total


def calculate_ld_amount(term: DelayTerm, completion_week: int, milestone_name: str | None = None) -> tuple[int, Decimal]:
    """Return (late_weeks, ld_amount) for a single completion week under the given term."""
    if isinstance(term, WeeklyDelayTerm):
        late = max(0, completion_week - term.due_week)
        return late, term.amount * Decimal(late)
    if isinstance(term, CappedWeeklyDelayTerm):
        late = max(0, completion_week - term.due_week)
        raw = term.amount * Decimal(late)
        return late, min(raw, term.cap_amount)
    if isinstance(term, TieredWeeklyDelayTerm):
        late = max(0, completion_week - term.due_week)
        return late, _compute_tiered_ld(late, term.tiers, term.cap_amount)
    # MilestoneScheduleDelayTerm: match named milestone
    if not isinstance(milestone_name, str):
        raise ValueError("Milestone name required for milestone_schedule term.")
    for m in term.milestones:
        if m.milestone.casefold() == milestone_name.strip().casefold():
            late = max(0, completion_week - m.due_week)
            if m.tiers:
                amt = _compute_tiered_ld(late, m.tiers, m.cap_amount)
            else:
                amt = (m.amount or Decimal("0.00")) * Decimal(late)
                if m.cap_amount is not None and amt > m.cap_amount:
                    amt = m.cap_amount
            if term.aggregate_cap_amount is not None and amt > term.aggregate_cap_amount:
                amt = term.aggregate_cap_amount
            return late, amt
    raise ValueError(f"Milestone {milestone_name!r} not found in milestone_schedule.")


def _extract_cost_bounds(cost: object, term_currency: str) -> tuple[Decimal, Decimal] | None:
    if not isinstance(cost, dict):
        return None
    if cost.get("currency") != term_currency:
        return None
    if "low" in cost and "high" in cost:
        try:
            cr = SourcedCostRange.model_validate(cost)
            return cr.low, cr.high
        except ValidationError:
            return None
    if "amount" in cost and cost["amount"] is not None:
        amt = Decimal(str(cost["amount"]))
        return amt, amt
    return None


def _term_matches_milestone(term: DelayTerm, milestone_name: str | None) -> bool:
    if not isinstance(milestone_name, str):
        return False
    target = milestone_name.strip().casefold()
    if isinstance(term, MilestoneScheduleDelayTerm):
        return any(m.milestone.casefold() == target for m in term.milestones)
    return term.milestone.casefold() == target


def add_delay_exposure(options: list[dict], raw_term: object, milestone_name: str | None,
                       baseline_completion: int, duration_known: bool) -> None:
    """Enrich each option; financial scenarios never clear procurement holds."""
    if raw_term is None:
        return
    try:
        term = _validate_term(raw_term)
    except (ValidationError, ValueError):
        for option in options:
            option["delay_exposure"] = {
                "status": "needs_data",
                "reason": "Supply one sourced flat uncapped weekly rate, currency, named milestone and contractual due week. Other terms are not supported.",
            }
        return

    for option in options:
        exposure = {"term": term.model_dump(mode="json"), "status": "needs_data"}
        option["delay_exposure"] = exposure
        if not duration_known or not _term_matches_milestone(term, milestone_name):
            exposure["reason"] = "Confirm the contractual milestone and its post-handoff duration. A handoff date is not a completion date."
            continue
        baseline_late, baseline_ld = calculate_ld_amount(term, baseline_completion, milestone_name)
        exposure.update(
            status="conditional_scenario",
            baseline_completion_week=baseline_completion,
            baseline_late_weeks=baseline_late,
            baseline_ld_amount=float(baseline_ld),
        )
        cost_bounds = _extract_cost_bounds(option.get("incremental_cost"), term.currency)
        comparable = cost_bounds is not None
        for bound in ("best", "conservative"):
            completion = baseline_completion - option[f"recovery_weeks_{bound}"]
            late, ld_amt = calculate_ld_amount(term, completion, milestone_name)
            avoided = baseline_late - late  # negative if this option increases lateness
            gross = baseline_ld - ld_amt
            net = roi = net_high = roi_high = None
            if comparable:
                spend_low, spend_high = cost_bounds
                # For best bound use optimistic (low) cost; for conservative bound use pessimistic (high) cost
                spend = spend_low if bound == "best" else spend_high
                net = gross - spend
                if spend > 0:
                    roi = round(100 * net / spend, 2)
                if spend_low != spend_high:
                    other_spend = spend_high if bound == "best" else spend_low
                    net_high = gross - other_spend
                    if other_spend > 0:
                        roi_high = round(100 * net_high / other_spend, 2)
            entry = dict(
                completion_week=completion,
                late_weeks=late,
                avoided_late_weeks=avoided,
                gross_avoided=float(gross),
                net_benefit=float(net) if net is not None else None,
                roi_percent=float(roi) if roi is not None else None,
            )
            if net_high is not None:
                entry["net_benefit_range"] = [float(min(net, net_high)), float(max(net, net_high))]
            if roi_high is not None and roi is not None:
                entry["roi_percent_range"] = [float(min(roi, roi_high)), float(max(roi, roi_high))]
            exposure[bound] = entry
        exposure["reason"] = (
            "Conditional on the option dates and open approvals; one rate only."
            if comparable
            else "Net benefit and ROI withheld: the full incremental cost in the term currency is unavailable."
        )
