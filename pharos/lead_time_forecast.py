"""Source-linked historical lead time baseline and chronological evaluation (calendar days)."""
from __future__ import annotations

from datetime import date
from math import ceil
from statistics import median
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class Order(BaseModel, extra="forbid"):
    id: Text
    family: Text
    region: Text
    supplier: Text
    ordered: date
    delivered: date
    observed_at: date
    source: Text
    quoted_days: Annotated[int, Field(strict=True, ge=0)] | None = None
    quote_observed_at: date | None = None

    @model_validator(mode="after")
    def valid_chronology(self):
        if not self.ordered < self.delivered <= self.observed_at:
            raise ValueError("Require order date before delivery and observation on/after delivery.")
        if (self.quoted_days is None) != (self.quote_observed_at is None):
            raise ValueError("Supply both the quoted days and their original observation date, or neither.")
        if self.quote_observed_at is not None and self.quote_observed_at > self.ordered:
            raise ValueError("The quote baseline must have been available by the order date.")
        return self

    @property
    def days(self):
        return (self.delivered - self.ordered).days


class Request(BaseModel, extra="forbid"):
    family: Text
    region: Text
    supplier: Text
    as_of: date
    history: list[Order] = Field(max_length=3_000)
    lookback_days: Annotated[int, Field(strict=True, ge=30, le=3650)] = 730
    minimum_fit_orders: Annotated[int, Field(strict=True, ge=3, le=1000)] = 8
    minimum_supplier_orders: Annotated[int, Field(strict=True, ge=3, le=1000)] = 8
    coverage: float = Field(default=0.8, gt=0.5, lt=0.99, allow_inf_nan=False)


def _predict(config, target_date, family, region, supplier, history):
    usable = sorted(
        (row for row in history if row.family.casefold() == family.casefold()
         and row.region.casefold() == region.casefold()
         and row.observed_at < target_date and 0 < (target_date - row.ordered).days <= config.lookback_days),
        key=lambda row: (row.ordered, row.observed_at, row.id),
    )
    if len(usable) < config.minimum_fit_orders:
        return None
    estimate = median(row.days for row in usable)
    suppliers = [row for row in usable if row.supplier.casefold() == supplier.casefold()]
    chosen = suppliers if len(suppliers) >= config.minimum_supplier_orders else usable
    return {"estimate_days": median(row.days for row in chosen), "category_median_days": estimate,
            "fit": "supplier" if chosen is suppliers else "family_region",
            "source_records": [{"order_id": row.id, "source": row.source} for row in chosen]}


def _validate_ids(history):
    if len({row.id.casefold() for row in history}) != len(history):
        raise ValueError("Historical order IDs must be unique.")


def forecast(request: Request) -> dict:
    _validate_ids(request.history)
    matched = [row for row in request.history if row.family.casefold() == request.family.casefold()
               and row.region.casefold() == request.region.casefold()
               and row.observed_at < request.as_of and
               0 < (request.as_of - row.ordered).days <= request.lookback_days]
    point = _predict(request, request.as_of, request.family, request.region, request.supplier, matched)
    if point is None:
        return {"status": "insufficient_comparable_history", "estimate_days": None,
                "interval_days": None, "eligible_orders": len(matched),
                "reason": "No estimate borrowed from unrelated families or regions."}
    errors = []
    # Chronological residuals for the same route, not a random split. Fit
    # cannot see a historical outcome that was unknown at the target order date.
    for row in sorted(matched, key=lambda item: (item.ordered, item.id))[-100:]:
        if point["fit"] == "supplier" and row.supplier.casefold() != request.supplier.casefold():
            continue
        fit = _predict(request, row.ordered, row.family, row.region, row.supplier, matched)
        if fit and fit["fit"] == point["fit"]:
            errors.append(abs(fit["estimate_days"] - row.days))
    rank = ceil((len(errors) + 1) * request.coverage)
    interval = None
    if 1 <= rank <= len(errors) and len(errors) >= 8:
        residual = sorted(errors)[rank - 1]
        interval = [max(0, point["estimate_days"] - residual), point["estimate_days"] + residual]
    return {**point, "status": "estimated" if interval is not None else "estimate_without_interval",
            "interval_days": interval, "interval_target_coverage": request.coverage if interval else None,
            "interval_calibration_rows": len(errors), "eligible_orders": len(matched),
            "limitations": ["Completed supplied orders only; unresolved orders may bias results.",
                            "Interval uses at most 100 recent chronological residuals from the matching fit level; not a guarantee under drift.",
                            "Supplier quotes and market conditions are not validated by this estimate."]}


def backtest(request: Request, test_from: date) -> dict:
    """Walk-forward backtest on a disclosed cutoff. Report quote accuracy only on paired rows."""
    if test_from > request.as_of:
        raise ValueError("Test cutoff cannot be after the evaluation date.")
    _validate_ids(request.history)
    eligible = sorted((r for r in request.history if test_from <= r.ordered < request.as_of
                       and r.observed_at < request.as_of
                       and r.family.casefold() == request.family.casefold()
                       and r.region.casefold() == request.region.casefold()), key=lambda r: (r.ordered, r.id))
    if len(eligible) > 200:
        raise ValueError("The backtest supports at most 200 test orders; narrow the date range.")
    results = []
    for row in eligible:
        prediction = forecast(request.model_copy(update={"as_of": row.ordered, "supplier": row.supplier}))
        if prediction["estimate_days"] is None:
            continue
        interval = prediction["interval_days"]
        results.append({"id": row.id, "order_date": row.ordered.isoformat(), "estimate_error": prediction["estimate_days"] - row.days,
                        "median_error": prediction["category_median_days"] - row.days,
                        "quote_error": row.quoted_days - row.days if row.quoted_days is not None else None,
                        "interval_hit": interval[0] <= row.days <= interval[1] if interval else None})
    def mean_abs(values):
        return sum(map(abs, values)) / len(values) if values else None

    errors = [r["estimate_error"] for r in results]
    paired = [r for r in results if r["quote_error"] is not None]
    intervals = [r["interval_hit"] for r in results if r["interval_hit"] is not None]
    split = len(results) // 2
    drift = None
    if split >= 10:
        drift = {
            "split_order_date": results[split]["order_date"],
            "earlier_rows": split, "recent_rows": len(results) - split,
            "earlier_mae_days": mean_abs(errors[:split]), "recent_mae_days": mean_abs(errors[split:]),
            "qualification": "Descriptive halves of the scored rows, not a drift significance test.",
        }
    return {"test_from": test_from.isoformat(), "eligible_rows": len(eligible),
            "scored_rows": len(results), "abstained_rows": len(eligible) - len(results),
            "forecast_mae_days": mean_abs(errors), "forecast_median_signed_error_days": median(errors) if errors else None,
            "family_region_median_mae_days": mean_abs([r["median_error"] for r in results]),
            "paired_quote_rows": len(paired), "quote_mae_days": mean_abs([r["quote_error"] for r in paired]),
            "forecast_paired_quote_mae_days": mean_abs([r["estimate_error"] for r in paired]),
            "interval_scored_rows": len(intervals), "observed_interval_coverage": sum(intervals) / len(intervals) if intervals else None,
            "error_drift": drift, "rows": results,
            "limitations": ["Chronological replay on supplied outcomes; not an independently audited market benchmark."]}
