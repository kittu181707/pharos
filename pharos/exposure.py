"""Compare two completion dates under one documented, uncapped late-week rate."""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationError


class WeeklyDelayTerm(BaseModel, extra="forbid"):
    basis: Literal["flat_uncapped_per_late_week"]
    milestone: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    due_week: Annotated[int, Field(ge=0, strict=True)]
    amount: Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
    currency: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def add_delay_exposure(options: list[dict], raw_term: object, milestone_name: str | None,
                       baseline_completion: int, duration_known: bool) -> None:
    """Enrich each option; financial scenarios never clear procurement holds."""
    if raw_term is None:
        return
    try:
        term = WeeklyDelayTerm.model_validate(raw_term)
    except ValidationError:
        for option in options:
            option["delay_exposure"] = {"status": "needs_data", "reason": "Supply one sourced flat uncapped weekly rate, currency, named milestone and contractual due week. Other terms are not supported."}
        return

    for option in options:
        exposure = {"term": term.model_dump(mode="json"), "status": "needs_data"}
        option["delay_exposure"] = exposure
        if not duration_known or not isinstance(milestone_name, str) or term.milestone.casefold() != milestone_name.strip().casefold():
            exposure["reason"] = "Confirm the contractual milestone and its post-handoff duration. A handoff date is not a completion date."
            continue
        baseline_late = max(0, baseline_completion - term.due_week)
        exposure.update(status="conditional_scenario", baseline_completion_week=baseline_completion,
                        baseline_late_weeks=baseline_late)
        cost = option["incremental_cost"]
        comparable = cost is not None and cost["currency"] == term.currency
        for bound in ("best", "conservative"):
            completion = baseline_completion - option[f"recovery_weeks_{bound}"]
            late = max(0, completion - term.due_week)
            avoided = baseline_late - late  # negative if this option increases lateness
            gross = term.amount * Decimal(str(avoided))
            net = roi = None
            if comparable:
                spend = Decimal(str(cost["amount"]))
                net = gross - spend
                if spend > 0:
                    roi = round(100 * net / spend, 2)
            exposure[bound] = dict(completion_week=completion, late_weeks=late, avoided_late_weeks=avoided,
                                   gross_avoided=float(gross), net_benefit=float(net) if net is not None else None,
                                   roi_percent=float(roi) if roi is not None else None)
        exposure["reason"] = ("Conditional on the option dates and open approvals; one rate only."
                              if comparable else "Net benefit and ROI withheld: the full incremental cost in the term currency is unavailable.")
