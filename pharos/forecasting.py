"""Empirical lead-time forecasting, conformal intervals, regime/seasonality/capacity adjustments, and drift monitoring."""

from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import median
from typing import Any, Literal

from pydantic import BaseModel, Field

from . import lead_time_forecast as _release
from .telemetry import ToolOutput, measured

# Adapter epoch: week-indexed records are mapped onto dated release orders at fixed 7-day steps.
_EPOCH = date(2020, 1, 6)
_MAX_SOURCE_IDS = 200

MarketRegime = Literal["normal", "tight", "disrupted"]


class DeliveryRecord(BaseModel):
    """Historical delivered PO record for empirical forecasting and backtesting."""

    record_id: str
    supplier_id: str
    quoted_weeks: float = Field(gt=0.0)
    actual_weeks: float = Field(gt=0.0)
    order_week: int = Field(ge=0)
    month: int = Field(default=1, ge=1, le=12)
    capacity_utilization: float = Field(default=0.75, ge=0.0, le=1.5)
    regime: MarketRegime = "normal"
    category: str = "general"
    source: str = "historical_record"

    @property
    def slip_ratio(self) -> float:
        return self.actual_weeks / self.quoted_weeks


class ForecastQuery(BaseModel):
    """Target PO line to forecast."""

    supplier_id: str
    quoted_weeks: float = Field(gt=0.0)
    current_week: int = Field(ge=0)
    month: int = Field(default=1, ge=1, le=12)
    capacity_utilization: float = Field(default=0.75, ge=0.0, le=1.5)
    regime: MarketRegime = "normal"
    correlation_rho: float = Field(default=0.0, ge=0.0, le=1.0)


class LeadTimeForecast(ToolOutput):
    """Empirical lead-time forecast with conformal prediction intervals."""

    supplier_id: str
    quoted_weeks: float
    point_forecast_weeks: float
    p50_weeks: float
    p80_weeks: float
    p90_weeks: float
    lower_weeks: float
    upper_weeks: float
    nominal_coverage: float
    base_slip_ratio: float
    regime_multiplier: float
    seasonal_multiplier: float
    capacity_adjustment: float
    correlation_buffer_weeks: float
    observations_used: int
    supplier_observations: int
    basis: str = ""
    interval_status: Literal["in_sample_conformal", "insufficient_calibration"] = "in_sample_conformal"
    source_record_ids: list[str] = Field(default_factory=list, description="Up to 200 most recent contributing records.")
    sources: list[str] = Field(default_factory=list)
    historical_baseline: dict[str, Any] | None = Field(
        default=None,
        description="Same history replayed through pharos.lead_time_forecast (the release's historical forecaster), in weeks.",
    )
    limitations: list[str] = Field(default_factory=list)


class DriftReport(ToolOutput):
    """Supplier lead-time drift and deterioration monitoring result."""

    supplier_id: str | None
    status: Literal["stable", "watch", "deteriorating", "improving", "insufficient_data"]
    baseline_slip_ratio: float | None = None
    recent_slip_ratio: float | None = None
    shift_pct: float | None = None
    z_score: float | None = None
    cusum_max: float | None = None
    n_baseline: int = 0
    n_recent: int = 0
    recommended_action: str = ""


class ForecastBenchmarkResult(ToolOutput):
    """Walk-forward evaluation comparing empirical model vs naive quoted baseline."""

    n_evaluated: int
    nominal_coverage: float
    model_mae: float
    baseline_mae: float
    model_median_ae: float
    baseline_median_ae: float
    mae_improvement_pct: float
    model_coverage: float
    baseline_coverage: float
    mean_interval_width: float


def _weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    pairs = sorted(zip(values, weights), key=lambda x: x[0])
    total_w = sum(w for _, w in pairs)
    if total_w <= 0:
        return pairs[min(len(pairs) - 1, max(0, int(round(q * (len(pairs) - 1)))))][0]
    target = q * total_w
    cum = 0.0
    for val, w in pairs:
        cum += w
        if cum >= target:
            return val
    return pairs[-1][0]


def _weighted_mean(values: list[float], weights: list[float]) -> float:
    total_w = sum(weights)
    if total_w <= 0 or not values:
        return sum(values) / len(values) if values else 1.0
    return sum(v * w for v, w in zip(values, weights)) / total_w


def _release_baseline(records: list[DeliveryRecord], query: ForecastQuery, coverage: float) -> dict[str, Any]:
    """Run the release historical forecaster on the same records; report its range in weeks (or why it has none)."""
    try:
        recent = sorted(records, key=lambda r: (r.order_week, r.record_id))[-3000:]
        orders = []
        for r in recent:
            ordered = _EPOCH + timedelta(weeks=r.order_week)
            delivered = ordered + timedelta(days=max(1, round(r.actual_weeks * 7)))
            orders.append(_release.Order(
                id=r.record_id, family="all", region="all", supplier=r.supplier_id, ordered=ordered,
                delivered=delivered, observed_at=delivered, source=r.source,
                quoted_days=max(0, round(r.quoted_weeks * 7)), quote_observed_at=ordered))
        result = _release.forecast(_release.Request(
            family="all", region="all", supplier=query.supplier_id,
            as_of=_EPOCH + timedelta(weeks=query.current_week), history=orders,
            coverage=min(0.98, max(0.51, coverage))))
    except ValueError as exc:  # e.g. duplicate IDs or out-of-range dates: report, never guess
        return {"status": "unavailable", "reason": str(exc)[:300], "implementation": "pharos.lead_time_forecast.forecast"}
    interval = result.get("interval_days")
    est = result.get("estimate_days")
    return {
        "implementation": "pharos.lead_time_forecast.forecast",
        "status": result["status"],
        "estimate_weeks": round(est / 7.0, 4) if est is not None else None,
        "interval_weeks": [round(interval[0] / 7.0, 4), round(interval[1] / 7.0, 4)] if interval else None,
        "interval_target_coverage": result.get("interval_target_coverage"),
        "eligible_orders": result.get("eligible_orders"),
        "reason": result.get("reason") or result.get("interval_reason"),
    }


def _estimate_adjustments(
    records: list[DeliveryRecord],
    weights: list[float],
    query: ForecastQuery,
) -> tuple[float, float, float]:
    """Estimate regime multiplier, seasonal multiplier, and capacity utilization adjustment."""
    # 1. Regime multiplier
    default_regime = {"normal": 1.0, "tight": 1.12, "disrupted": 1.28}
    normal_vals = [r.slip_ratio for r in records if r.regime == "normal"]
    normal_w = [w for r, w in zip(records, weights) if r.regime == "normal"]
    reg_vals = [r.slip_ratio for r in records if r.regime == query.regime]
    reg_w = [w for r, w in zip(records, weights) if r.regime == query.regime]
    if query.regime == "normal":
        regime_mult = 1.0
    elif len(reg_vals) >= 3 and len(normal_vals) >= 3:
        emp_ratio = _weighted_mean(reg_vals, reg_w) / max(1e-6, _weighted_mean(normal_vals, normal_w))
        # Shrinkage toward prior
        alpha = len(reg_vals) / (len(reg_vals) + 5.0)
        regime_mult = alpha * emp_ratio + (1.0 - alpha) * default_regime[query.regime]
    else:
        regime_mult = default_regime[query.regime]

    # 2. Seasonality multiplier by month
    overall_mean = _weighted_mean([r.slip_ratio for r in records], weights)
    month_vals = [r.slip_ratio for r in records if r.month == query.month]
    month_w = [w for r, w in zip(records, weights) if r.month == query.month]
    if len(month_vals) >= 2 and overall_mean > 0:
        raw_s = _weighted_mean(month_vals, month_w) / overall_mean
        shrink = len(month_vals) / (len(month_vals) + 6.0)
        seasonal_mult = shrink * raw_s + (1.0 - shrink) * 1.0
    else:
        seasonal_mult = 1.0

    # 3. Capacity utilization adjustment (nonlinear congestion above 0.80)
    cap_excess = max(0.0, query.capacity_utilization - 0.80)
    # Estimate slope from records above 0.80 if enough data, else default 0.50
    high_cap = [(r.capacity_utilization - 0.80, r.slip_ratio - overall_mean) for r in records if r.capacity_utilization > 0.80]
    if len(high_cap) >= 4:
        num = sum(x * y for x, y in high_cap)
        den = sum(x * x for x, _ in high_cap)
        slope = max(0.0, min(1.5, num / den)) if den > 1e-6 else 0.50
    else:
        slope = 0.50
    cap_adj = round(cap_excess * slope, 4)

    return round(regime_mult, 4), round(seasonal_mult, 4), cap_adj


def _point_predict_ratio(
    records: list[DeliveryRecord],
    query: ForecastQuery,
    half_life_weeks: float,
) -> tuple[float, float, float, float, int, list[float]]:
    """Compute recency-weighted supplier+global slip ratio and adjustment factors."""
    decay = math.log(2.0) / max(1.0, half_life_weeks)
    weights = [math.exp(-decay * max(0, query.current_week - r.order_week)) for r in records]
    global_ratio = _weighted_mean([r.slip_ratio for r in records], weights)

    sup_pairs = [(r.slip_ratio, w) for r, w in zip(records, weights) if r.supplier_id == query.supplier_id]
    n_sup = len(sup_pairs)
    if n_sup > 0:
        sup_ratio = _weighted_mean([s for s, _ in sup_pairs], [w for _, w in sup_pairs])
        # Empirical Bayes / shrinkage toward global prior
        shrink = n_sup / (n_sup + 4.0)
        base_ratio = shrink * sup_ratio + (1.0 - shrink) * global_ratio
    else:
        base_ratio = global_ratio

    regime_mult, seasonal_mult, cap_adj = _estimate_adjustments(records, weights, query)
    return base_ratio, regime_mult, seasonal_mult, cap_adj, n_sup, weights


@measured
def forecast_lead_time(
    records: list[DeliveryRecord],
    query: ForecastQuery,
    nominal_coverage: float = 0.90,
    half_life_weeks: float = 26.0,
) -> LeadTimeForecast:
    """Forecast supplier lead time with recency weighting, regime/seasonality/capacity effects, and conformal intervals."""
    if not records:
        raise ValueError("At least one historical DeliveryRecord is required.")
    if not (0.5 <= nominal_coverage < 1.0):
        raise ValueError("nominal_coverage must be in [0.5, 1.0).")

    base_ratio, regime_mult, seasonal_mult, cap_adj, n_sup, weights = _point_predict_ratio(
        records, query, half_life_weeks
    )
    adjusted_ratio = max(0.5, base_ratio * regime_mult * seasonal_mult + cap_adj)
    point = query.quoted_weeks * adjusted_ratio

    # Conformal residuals on normalized scale (actual - predicted)
    # Use leave-one-out or in-sample scaled residuals for calibration
    residuals: list[float] = []
    signed_errors: list[float] = []
    for r in records:
        pred_r = r.quoted_weeks * max(0.5, base_ratio * (1.12 if r.regime == "tight" else 1.28 if r.regime == "disrupted" else 1.0))
        residuals.append(abs(r.actual_weeks - pred_r))
        signed_errors.append(r.actual_weeks - pred_r)

    n = len(residuals)
    # Finite-sample conformal correction: ceil((n + 1) * nominal_coverage) / n
    q_level = min(1.0, math.ceil((n + 1) * nominal_coverage) / n)
    conformal_half_width = _weighted_quantile(residuals, weights, q_level)

    # Correlated delay buffer inflates upper tail when correlation_rho > 0
    corr_buffer = query.correlation_rho * 0.25 * conformal_half_width

    p50 = point + _weighted_quantile(signed_errors, weights, 0.50)
    p80 = point + _weighted_quantile(signed_errors, weights, 0.80) + 0.5 * corr_buffer
    p90 = point + _weighted_quantile(signed_errors, weights, 0.90) + corr_buffer

    lower = max(1.0, point - conformal_half_width)
    upper = max(point, point + conformal_half_width + corr_buffer)

    enough = n >= _release.MIN_CALIBRATION_RESIDUALS
    recent_records = sorted(records, key=lambda r: (r.order_week, r.record_id))[-_MAX_SOURCE_IDS:]
    return LeadTimeForecast(
        basis=(f"Recency-weighted quote-slip ratio from {n} supplied delivery records ({n_sup} from this supplier, "
               f"shrunk toward all-supplier history) times the quoted weeks, adjusted for regime, month and capacity; "
               f"interval = finite-sample conformal half-width at {nominal_coverage:.0%} nominal coverage"
               f"{' plus a correlated-delay buffer' if corr_buffer > 0 else ''}."),
        interval_status="in_sample_conformal" if enough else "insufficient_calibration",
        source_record_ids=[r.record_id for r in recent_records],
        sources=sorted({r.source for r in records}),
        historical_baseline=_release_baseline(records, query, nominal_coverage),
        limitations=[
            "Residuals are in-sample, so actual coverage under drift or regime change can fall below nominal.",
            "Regime, seasonal and capacity effects are estimated from the supplied history, shrunk to stated priors when thin.",
            "Completed deliveries only; unresolved orders may bias the result.",
        ] + ([] if enough else [f"Fewer than {_release.MIN_CALIBRATION_RESIDUALS} records: the interval is not calibrated."]),
        supplier_id=query.supplier_id,
        quoted_weeks=round(query.quoted_weeks, 4),
        point_forecast_weeks=round(point, 4),
        p50_weeks=round(max(1.0, p50), 4),
        p80_weeks=round(max(1.0, p80), 4),
        p90_weeks=round(max(1.0, p90), 4),
        lower_weeks=round(lower, 4),
        upper_weeks=round(upper, 4),
        nominal_coverage=nominal_coverage,
        base_slip_ratio=round(base_ratio, 4),
        regime_multiplier=regime_mult,
        seasonal_multiplier=seasonal_mult,
        capacity_adjustment=cap_adj,
        correlation_buffer_weeks=round(corr_buffer, 4),
        observations_used=n,
        supplier_observations=n_sup,
    )


@measured
def detect_supplier_drift(
    records: list[DeliveryRecord],
    supplier_id: str | None = None,
    recent_window: int = 8,
    threshold_ratio: float = 0.12,
) -> DriftReport:
    """Detect lead-time drift or deterioration comparing recent deliveries to baseline history."""
    filtered = [r for r in records if supplier_id is None or r.supplier_id == supplier_id]
    filtered.sort(key=lambda r: (r.order_week, r.record_id))
    if len(filtered) < recent_window + 4:
        return DriftReport(
            supplier_id=supplier_id,
            status="insufficient_data",
            n_baseline=max(0, len(filtered) - recent_window),
            n_recent=min(len(filtered), recent_window),
            recommended_action="Collect at least 12 historical deliveries before evaluating drift.",
        )

    baseline = filtered[:-recent_window]
    recent = filtered[-recent_window:]
    base_ratios = [r.slip_ratio for r in baseline]
    rec_ratios = [r.slip_ratio for r in recent]

    base_mean = sum(base_ratios) / len(base_ratios)
    rec_mean = sum(rec_ratios) / len(rec_ratios)
    shift_pct = (rec_mean - base_mean) / max(1e-6, base_mean)

    # Pooled standard error for z-score
    base_var = sum((x - base_mean) ** 2 for x in base_ratios) / max(1, len(base_ratios) - 1)
    rec_var = sum((x - rec_mean) ** 2 for x in rec_ratios) / max(1, len(rec_ratios) - 1)
    se = math.sqrt(base_var / len(base_ratios) + rec_var / len(rec_ratios))
    z_score = (rec_mean - base_mean) / se if se > 1e-6 else 0.0

    # One-sided CUSUM for upward slip drift
    cusum = 0.0
    cusum_max = 0.0
    slack = 0.03
    for val in rec_ratios:
        cusum = max(0.0, cusum + (val - base_mean - slack))
        if cusum > cusum_max:
            cusum_max = cusum

    if shift_pct >= threshold_ratio and z_score >= 1.5:
        status: Literal["stable", "watch", "deteriorating", "improving", "insufficient_data"] = "deteriorating"
        action = "Supplier lead-time slip is deteriorating; trigger schedule review and qualify alternate."
    elif shift_pct >= threshold_ratio * 0.6:
        status = "watch"
        action = "Supplier slip is trending upward; monitor next 2-3 deliveries closely."
    elif shift_pct <= -threshold_ratio and z_score <= -1.5:
        status = "improving"
        action = "Supplier lead-time performance has improved relative to baseline."
    else:
        status = "stable"
        action = "Lead-time performance is within historical variation."

    return DriftReport(
        supplier_id=supplier_id,
        status=status,
        baseline_slip_ratio=round(base_mean, 4),
        recent_slip_ratio=round(rec_mean, 4),
        shift_pct=round(shift_pct * 100.0, 2),
        z_score=round(z_score, 3),
        cusum_max=round(cusum_max, 4),
        n_baseline=len(baseline),
        n_recent=len(recent),
        recommended_action=action,
    )


@measured
def evaluate_forecast_vs_baseline(
    records: list[DeliveryRecord],
    nominal_coverage: float = 0.90,
    min_train: int = 12,
    half_life_weeks: float = 26.0,
) -> ForecastBenchmarkResult:
    """Walk-forward evaluation measuring MAE, median AE, and empirical coverage vs naive quoted baseline."""
    ordered = sorted(records, key=lambda r: (r.order_week, r.record_id))
    if len(ordered) <= min_train:
        raise ValueError(f"Need more than min_train={min_train} records for walk-forward evaluation.")

    model_errors: list[float] = []
    base_errors: list[float] = []
    model_covered = 0
    base_covered = 0
    widths: list[float] = []

    for i in range(min_train, len(ordered)):
        train = ordered[:i]
        test = ordered[i]
        query = ForecastQuery(
            supplier_id=test.supplier_id,
            quoted_weeks=test.quoted_weeks,
            current_week=test.order_week,
            month=test.month,
            capacity_utilization=test.capacity_utilization,
            regime=test.regime,
        )
        fc = forecast_lead_time(
            train,
            query,
            nominal_coverage=nominal_coverage,
            half_life_weeks=half_life_weeks,
        )
        model_errors.append(abs(test.actual_weeks - fc.point_forecast_weeks))
        base_errors.append(abs(test.actual_weeks - test.quoted_weeks))
        if fc.lower_weeks <= test.actual_weeks <= fc.upper_weeks:
            model_covered += 1
        # Naive baseline assumes quoted_weeks +/- 10%
        if 0.9 * test.quoted_weeks <= test.actual_weeks <= 1.1 * test.quoted_weeks:
            base_covered += 1
        widths.append(fc.upper_weeks - fc.lower_weeks)

    n_eval = len(model_errors)
    m_mae = sum(model_errors) / n_eval
    b_mae = sum(base_errors) / n_eval
    improvement = ((b_mae - m_mae) / b_mae * 100.0) if b_mae > 1e-9 else 0.0

    return ForecastBenchmarkResult(
        n_evaluated=n_eval,
        nominal_coverage=nominal_coverage,
        model_mae=round(m_mae, 4),
        baseline_mae=round(b_mae, 4),
        model_median_ae=round(median(model_errors), 4),
        baseline_median_ae=round(median(base_errors), 4),
        mae_improvement_pct=round(improvement, 2),
        model_coverage=round(model_covered / n_eval, 4),
        baseline_coverage=round(base_covered / n_eval, 4),
        mean_interval_width=round(sum(widths) / n_eval, 4),
    )
