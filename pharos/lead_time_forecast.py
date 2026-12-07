"""Source-linked historical lead time baseline and chronological evaluation (calendar days)."""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from math import ceil, floor
from statistics import median
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

MAX_CALIBRATION_CANDIDATES = 100
MIN_CALIBRATION_RESIDUALS = 8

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


@dataclass(frozen=True, slots=True)
class _TimedOrder:
    order: Order
    ordered: int
    observed: int
    duration: int
    supplier: str


class _MarketReplay:
    """Request-local source/date index and memo of numeric replay fits."""

    def __init__(self, request: Request):
        self.request = request
        family = request.family.casefold()
        region = request.region.casefold()
        self.rows = sorted(
            (_TimedOrder(row, row.ordered.toordinal(), row.observed_at.toordinal(),
                         row.days, row.supplier.casefold()) for row in request.history
             if row.family.casefold() == family and row.region.casefold() == region),
            key=lambda row: (row.ordered, row.observed, row.order.id),
        )
        self.ordered = [row.ordered for row in self.rows]
        self.fits = {}

    def eligible(self, target: int) -> list[_TimedOrder]:
        lo = bisect_left(self.ordered, target - self.request.lookback_days)
        hi = bisect_left(self.ordered, target, lo)
        return [row for row in self.rows[lo:hi] if row.observed < target]

    def fit(self, target: int, supplier: str, eligible: list[_TimedOrder] | None = None) -> tuple | None:
        key = (target, supplier)
        if key in self.fits:
            return self.fits[key]
        if eligible is None:
            eligible = self.eligible(target)
        if len(eligible) < self.request.minimum_fit_orders:
            result = None
        else:
            category = median(row.duration for row in eligible)
            supplier_days = [row.duration for row in eligible if row.supplier == supplier]
            result = (median(supplier_days), category, "supplier") if (
                len(supplier_days) >= self.request.minimum_supplier_orders
            ) else (category, category, "family_region")
        # Cache numeric summaries only: do not duplicate evidence lists across
        # all historical fit dates or retain any cross-request state.
        self.fits[key] = result
        return result


def _validate_ids(history):
    if len({row.id.casefold() for row in history}) != len(history):
        raise ValueError("Historical order IDs must be unique.")


def forecast(request: Request) -> dict:
    _validate_ids(request.history)
    return _forecast_at(_MarketReplay(request), request.as_of.toordinal(), request.supplier.casefold(), with_sources=True)


def _forecast_at(replay: _MarketReplay, target: int, supplier: str, *, with_sources: bool = False) -> dict:
    request = replay.request
    matched = replay.eligible(target)
    if with_sources:
        sightings = {}
        aliases = []
        for row in matched:
            order = row.order
            key = (row.supplier, order.ordered, order.delivered, order.observed_at,
                   " ".join(order.source.casefold().split()))
            prior = sightings.setdefault(key, order.id)
            if prior != order.id:
                aliases.append({"order_ids": [prior, order.id], "source": order.source})
        if aliases:
            return {"status": "possible_duplicate_observations", "estimate_days": None,
                    "interval_days": None, "eligible_orders": len(matched),
                    "reason": "Matching source and outcome details with different IDs require confirmation before counting distinct deliveries.",
                    "possible_duplicates": aliases}
    fit = replay.fit(target, supplier, matched)
    if fit is None:
        return {"status": "insufficient_comparable_history", "estimate_days": None,
                "interval_days": None, "eligible_orders": len(matched),
                "reason": "No estimate borrowed from unrelated families or regions."}
    estimate, category_median, fit_level = fit
    point = {"estimate_days": estimate, "category_median_days": category_median, "fit": fit_level}
    if with_sources:
        point["source_records"] = [{"order_id": row.order.id, "source": row.order.source} for row in matched
                                   if fit_level == "family_region" or row.supplier == supplier]
    candidates = matched
    if fit_level == "supplier":
        # Exclude other suppliers before bounding the window. Otherwise a
        # burst of unrelated outcomes could erase an ample supplier sample.
        candidates = [row for row in matched if row.supplier == supplier]
    candidates = sorted(candidates, key=lambda item: (item.ordered, item.order.id))[-MAX_CALIBRATION_CANDIDATES:]
    errors = []
    calibration_source_records = []
    # Replay each candidate using its own lookback window from the supplied
    # market history. Restricting training to today's window truncates older
    # replay windows, but _predict still enforces then-observed outcomes.
    for row in candidates:
        historical = replay.fit(row.ordered, row.supplier)
        if historical is not None and historical[2] == fit_level:
            residual = abs(historical[0] - row.duration)
            errors.append(residual)
            if with_sources:
                calibration_source_records.append({
                    "order_id": row.order.id,
                    "source": row.order.source,
                    "order_date": row.order.ordered.isoformat(),
                    "outcome_observed_at": row.order.observed_at.isoformat(),
                    "absolute_error_days": residual,
                })
    if with_sources:
        point["calibration_source_records"] = calibration_source_records
    rank = ceil((len(errors) + 1) * request.coverage)
    interval = None
    if len(errors) < MIN_CALIBRATION_RESIDUALS:
        interval_reason = "insufficient_route_residuals"
    elif rank > len(errors):
        interval_reason = "target_coverage_exceeds_finite_rank"
    else:
        residual = sorted(errors)[rank - 1]
        # Same-day/negative orders are prohibited. Round outwards so that
        # half-day medians cannot create an interval with no integer outcome.
        interval = [max(1, floor(point["estimate_days"] - residual)), ceil(point["estimate_days"] + residual)]
        interval_reason = "available"
    return {**point, "status": "estimated" if interval is not None else "estimate_without_interval",
            "interval_days": interval, "interval_target_coverage": request.coverage if interval else None,
            "interval_calibration_rows": len(errors), "interval_candidate_rows": len(candidates),
            "interval_reason": interval_reason, "eligible_orders": len(matched),
            "limitations": ["Completed supplied orders only; unresolved orders may bias results.",
                            "Scope-restricted, chronological residuals use each historical order's own fit window.",
                            "At most 100 recent candidates; an interval is not a calibrated guarantee under drift.",
                            "Supplier quotes and market conditions are not validated by this estimate."]}


def _mean_abs(values):
    return sum(map(abs, values)) / len(values) if values else None


def _cohort(orders, results):
    errors = [r["estimate_error"] for r in results]
    baseline = [r["median_error"] for r in results]
    paired = [r for r in results if r["quote_error"] is not None]
    intervals = [r["interval_hit"] for r in results if r["interval_hit"] is not None]
    return {
        "first_order_date": orders[0].ordered.isoformat() if orders else None,
        "last_order_date": orders[-1].ordered.isoformat() if orders else None,
        "eligible_rows": len(orders),
        "scored_rows": len(results),
        "abstained_rows": len(orders) - len(results),
        "forecast_mae_days": _mean_abs(errors),
        "forecast_median_absolute_error_days": median(map(abs, errors)) if errors else None,
        "forecast_median_signed_error_days": median(errors) if errors else None,
        "family_region_median_mae_days": _mean_abs(baseline),
        "paired_quote_rows": len(paired),
        "quote_mae_days": _mean_abs([r["quote_error"] for r in paired]),
        "forecast_paired_quote_mae_days": _mean_abs([r["estimate_error"] for r in paired]),
        "interval_scored_rows": len(intervals),
        "observed_interval_coverage": sum(intervals) / len(intervals) if intervals else None,
    }


def _drift(eligible, results):
    # Choose the cut before looking at errors or forecast abstentions; orders
    # sharing a date are kept together rather than ordered by arbitrary PO ID.
    floor = 10
    candidates = [i for i in range(1, len(eligible)) if eligible[i - 1].ordered < eligible[i].ordered]
    note = ("Descriptive change only, not a drift significance test or proof of cause. "
            "Cohorts contain completed supplied orders and can differ in supplier mix.")
    if not candidates:
        return {"status": "insufficient_distinct_order_dates", "minimum_scored_rows_per_cohort": floor,
                "split_order_date": None, "earlier": None, "recent": None, "change": None,
                "qualification": note}
    cut = min(candidates, key=lambda i: (abs(2 * i - len(eligible)), i))
    split = eligible[cut].ordered.isoformat()
    earlier = _cohort(eligible[:cut], [r for r in results if r["order_date"] < split])
    recent = _cohort(eligible[cut:], [r for r in results if r["order_date"] >= split])
    available = min(earlier["scored_rows"], recent["scored_rows"]) >= floor
    change = None
    if available:
        def delta(key):
            return recent[key] - earlier[key]

        def relative_change(model, baseline):
            return ((recent[model] - recent[baseline]) - (earlier[model] - earlier[baseline]))

        change = {
            "forecast_mae_days": delta("forecast_mae_days"),
            "family_region_median_mae_days": delta("family_region_median_mae_days"),
            "forecast_minus_family_region_mae_days": relative_change(
                "forecast_mae_days", "family_region_median_mae_days",
            ),
            "forecast_median_signed_error_days": delta("forecast_median_signed_error_days"),
            "forecast_minus_quote_mae_days": relative_change("forecast_paired_quote_mae_days", "quote_mae_days")
            if min(earlier["paired_quote_rows"], recent["paired_quote_rows"]) >= floor else None,
            "observed_interval_coverage": delta("observed_interval_coverage")
            if min(earlier["interval_scored_rows"], recent["interval_scored_rows"]) >= floor else None,
        }
    return {"status": "descriptive" if available else "insufficient_scored_rows",
            "minimum_scored_rows_per_cohort": floor, "split_order_date": split,
            "earlier": earlier, "recent": recent, "change": change, "qualification": note}


def _quarter_diagnostics(request, test_from, eligible, scored):
    """Describe matched complete order-year cohorts without refitting the model."""
    report = {
        "basis": "order_date_calendar_quarter_equal_weighted_years",
        "minimum_scored_rows_per_quarter_per_year": 5,
        "minimum_matched_years": 2,
        "qualification": (
            "Descriptive errors on observed completed supplied orders only. Full calendar windows do not prove "
            "complete reporting; incomplete deliveries, supplier mix and drift may bias the cohorts. "
            "No seasonal relationship, forecast adjustment or statistical significance is inferred."
        ),
        "year_cohorts": [],
        "matched_years": [],
        "quarters": [],
    }
    for_market = [r for r in request.history if r.family.casefold() == request.family.casefold()
                  and r.region.casefold() == request.region.casefold() and r.observed_at < request.as_of]
    # Different IDs do not establish independence if source and all observed facts match.
    signatures = {(r.supplier.casefold(), r.ordered, r.delivered, r.observed_at,
                   " ".join(r.source.casefold().split())) for r in for_market}
    if len(signatures) != len(for_market):
        return {**report, "status": "possible_duplicate_observations"}

    scored_by_id = {row["id"]: row for row in scored}
    grouped = {}
    for row in eligible:
        year, quarter = row.ordered.year, (row.ordered.month - 1) // 3
        cells = grouped.setdefault(year, [{"eligible": 0, "scored": []} for _ in range(4)])
        cells[quarter]["eligible"] += 1
        if row.id in scored_by_id:
            cells[quarter]["scored"].append(scored_by_id[row.id])

    matched = []
    for year, cells in sorted(grouped.items()):
        full = test_from <= date(year, 1, 1) and date(year, 12, 31) < request.as_of
        enough = all(len(c["scored"]) >= report["minimum_scored_rows_per_quarter_per_year"] for c in cells)
        report["year_cohorts"].append({
            "year": year, "full_calendar_window": full, "included": full and enough,
            "quarters": [{"quarter": i + 1, "eligible_rows": cell["eligible"], "scored_rows": len(cell["scored"])}
                         for i, cell in enumerate(cells)],
        })
        if full and enough:
            matched.append(year)
    report["matched_years"] = matched
    if len(matched) < report["minimum_matched_years"]:
        return {**report, "status": "insufficient_matched_years"}

    for i in range(4):
        year_rows = [grouped[year][i]["scored"] for year in matched]
        result = {"quarter": i + 1, "scored_rows": sum(map(len, year_rows))}
        for name, field in (("forecast_mae_days", "estimate_error"), ("family_region_median_mae_days", "median_error")):
            result[name] = sum(sum(abs(row[field]) for row in rows) / len(rows) for rows in year_rows) / len(matched)
        report["quarters"].append(result)
    return {**report, "status": "descriptive"}


def backtest(request: Request, test_from: date, *, quarter_diagnostics: bool = False) -> dict:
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
    replay = _MarketReplay(request)
    for row in eligible:
        prediction = _forecast_at(replay, row.ordered.toordinal(), row.supplier.casefold())
        if prediction["estimate_days"] is None:
            continue
        interval = prediction["interval_days"]
        results.append({"id": row.id, "order_date": row.ordered.isoformat(),
                        "outcome_observed_at": row.observed_at.isoformat(), "outcome_source": row.source,
                        "actual_days": row.days, "estimate_days": prediction["estimate_days"],
                        "category_median_days": prediction["category_median_days"], "quoted_days": row.quoted_days,
                        "fit": prediction["fit"], "interval_days": interval,
                        "interval_calibration_rows": prediction["interval_calibration_rows"],
                        "interval_reason": prediction["interval_reason"],
                        "estimate_error": prediction["estimate_days"] - row.days,
                        "median_error": prediction["category_median_days"] - row.days,
                        "quote_error": row.quoted_days - row.days if row.quoted_days is not None else None,
                        "interval_hit": interval[0] <= row.days <= interval[1] if interval else None})
    aggregate = _cohort(eligible, results)
    aggregate.pop("first_order_date", None)
    aggregate.pop("last_order_date", None)
    drift = _drift(eligible, results)
    legacy_drift = None
    if drift["status"] == "descriptive":
        earlier, recent = drift["earlier"], drift["recent"]
        legacy_drift = {"split_order_date": drift["split_order_date"],
                        "earlier_rows": earlier["scored_rows"], "recent_rows": recent["scored_rows"],
                        "earlier_mae_days": earlier["forecast_mae_days"], "recent_mae_days": recent["forecast_mae_days"],
                        "qualification": drift["qualification"]}
    report = {"test_from": test_from.isoformat(), **aggregate, "error_drift": legacy_drift,
            "drift_monitor": drift, "rows": results,
            "limitations": ["Chronological replay on supplied outcomes; not an independently audited market benchmark."]}

    if quarter_diagnostics:
        report["quarter_diagnostics"] = _quarter_diagnostics(request, test_from, eligible, results)
    return report
