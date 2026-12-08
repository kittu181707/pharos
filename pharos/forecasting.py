"""Empirical lead-time forecasting, conformal intervals, regime/seasonality/capacity adjustments, and drift monitoring."""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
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
    p10_weeks: float | None = None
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
        p10_weeks=round(max(1.0, point + _weighted_quantile(signed_errors, weights, 0.10)), 4),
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


# ---------------------------------------------------------------------------
# Driver-based lead-time prediction (single predictor: reference table + supplied history)
# ---------------------------------------------------------------------------
REFERENCE_PATH = Path(__file__).resolve().parent.parent / "data" / "lead_time_reference.json"

Category = Literal["power_transformer", "gsu_transformer", "distribution_transformer", "mv_switchgear", "hv_circuit_breaker", "other"]


@lru_cache(maxsize=4)
def load_reference(path: str | None = None) -> dict[str, Any]:
    """Versioned public reference table; every row has a source URL and access date."""
    data = json.loads(Path(path or REFERENCE_PATH).read_text(encoding="utf-8"))
    for row in data["rows"]:
        if not row.get("source_url") or not row.get("access_date"):
            raise ValueError(f"Reference row {row.get('id')} lacks a source URL or access date.")
    return data


class MarketLeadTimeInputs(BaseModel, extra="forbid", allow_inf_nan=False):
    """Equipment line to predict. Unknown drivers are left None and reported as not quantified."""

    category: Category
    rating_kva: float | None = Field(default=None, gt=0)
    rating_mva: float | None = Field(default=None, gt=0)
    voltage_kv: float | None = Field(default=None, gt=0)
    cooling: Literal["liquid", "dry"] | None = None
    custom_design: bool | None = None
    manufacturer: str | None = None
    region: str | None = None
    quote_date: date | None = None
    as_of: date | None = None
    quoted_production_weeks: float | None = Field(default=None, gt=0)
    transit_mode: str | None = None
    transit_distance_km: float | None = Field(default=None, ge=0)
    transit_weeks: float | None = Field(default=None, ge=0)
    transit_weeks_source: str | None = None
    drawing_approval_cycles: int | None = Field(default=None, ge=0)
    drawing_cycle_weeks: float | None = Field(default=None, ge=0)
    drawing_cycle_source: str | None = None
    order_week: int = Field(default=0, ge=0)
    base_duration_basis: Literal["po_to_factory_gate", "po_to_site", "unknown"] = Field(
        default="unknown", description="Where the base lead time (stated slot, supplied history, or reference) ends. "
        "Transit is added only for po_to_factory_gate; po_to_site already includes it; unknown holds the hand-off.")
    drawings_in_base: bool | None = Field(
        default=None, description="Whether the base lead time already includes drawing approval (None = unknown).")


class LeadTimePredictionRequest(MarketLeadTimeInputs):
    history: list[DeliveryRecord] = Field(default_factory=list, max_length=3000)
    reference_path: str | None = None


class DriverEffect(BaseModel):
    name: str
    status: Literal["quantified", "not_quantified", "check_only"]
    effect_weeks: float | None = None
    basis: str
    sources: list[str] = Field(default_factory=list)


class ScheduleDependency(BaseModel):
    status: Literal["sourced", "missing", "unsourced"]
    duration_weeks: float | None = None
    source: str | None = None


class LeadTimeScheduleHandoff(BaseModel):
    transit: ScheduleDependency
    drawing_approval: ScheduleDependency
    missing_dependencies: list[str]
    unsourced_dependencies: list[str]
    on_site_week_range: tuple[float, float] | None = None
    on_site_week_likely: float | None = None
    conditional_on_site_week_range: tuple[float, float] | None = None
    unknown_basis: list[str] = Field(default_factory=list)
    review_required: bool = False
    actionable: bool = False
    needs_human: list[str] = Field(default_factory=list)


class LeadTimePrediction(ToolOutput):
    category: str
    method: Literal["history_conformal", "reference_table", "none"]
    p10_weeks: float | None = None
    p50_weeks: float | None = None
    p90_weeks: float | None = None
    added_weeks_p50: float = 0.0
    delivered_p10_weeks: float | None = None
    delivered_p50_weeks: float | None = None
    delivered_p90_weeks: float | None = None
    on_site_week_range: tuple[float, float] | None = None
    on_site_week_likely: float | None = None
    conditional_on_site_week_range: tuple[float, float] | None = Field(
        default=None, description="Range if the unknown start/end basis resolves either way; not schedule-ready.")
    evidence_cutoff: date | None = None
    excluded_after_cutoff: dict[str, int] = Field(default_factory=dict)
    chronology_notes: list[str] = Field(default_factory=list)
    on_site_includes: list[str] = Field(default_factory=list)
    on_site_excludes: list[str] = Field(default_factory=list)
    drivers: list[DriverEffect] = Field(default_factory=list, description="Ranked by absolute effect; not-quantified last.")
    not_quantified: list[str] = Field(default_factory=list)
    confidence_level: Literal["medium", "low", "insufficient"] = "insufficient"
    confidence_basis: str = ""
    interval_meaning: str = ""
    actionable: bool = False
    needs_human: list[str] = Field(default_factory=list)
    reference_rows_used: list[dict[str, str]] = Field(default_factory=list)
    reference_version: str | None = None
    limitations: list[str] = Field(default_factory=list)
    schedule_handoff: LeadTimeScheduleHandoff


def _quantile(sorted_values: list[float], q: float) -> float:
    """Linear-interpolation quantile (type 7); deterministic."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = q * (len(sorted_values) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def _row_values(row: dict[str, Any]) -> list[float]:
    return sorted({float(row[k]) for k in ("low_weeks", "high_weeks", "typical_weeks") if row.get(k) is not None})


def _bounds_match(bounds: list[float | None] | None, value: float | None) -> bool:
    if bounds is None or value is None:
        return True
    lo, hi = bounds
    return (lo is None or value >= lo) and (hi is None or value <= hi)


_KVA_MVA_TOLERANCE = 0.01


def normalized_rating_mva(req: MarketLeadTimeInputs) -> tuple[float | None, str | None]:
    """Rating in MVA from kVA and/or MVA inputs. Returns (mva, conflict_note); a conflict yields (None, note)."""
    kva_mva = req.rating_kva / 1000 if req.rating_kva else None
    if req.rating_mva is not None and kva_mva is not None:
        if abs(req.rating_mva - kva_mva) > _KVA_MVA_TOLERANCE * max(req.rating_mva, kva_mva):
            return None, (f"Conflicting ratings: {req.rating_kva:g} kVA = {kva_mva:g} MVA but {req.rating_mva:g} MVA was also "
                          "supplied; no size match was attempted. Resolve the nameplate rating.")
        return req.rating_mva, None
    return (req.rating_mva if req.rating_mva is not None else kva_mva), None


def select_rows(ref: dict[str, Any], req: LeadTimePredictionRequest, era: str = "current",
                excluded: dict[str, int] | None = None) -> tuple[list[dict], bool]:
    """Rows for the category, size/voltage-matched when possible. Returns (rows, size_matched).

    Rows observed after req.as_of are dropped BEFORE any cohort selection (future evidence);
    the number dropped is added to excluded["reference_rows"] when a dict is supplied.
    """
    mva, _ = normalized_rating_mva(req)
    in_era = [r for r in ref["rows"] if req.category in r["categories"] and r["era"] == era and _row_values(r)]
    if era == "current":
        in_era = [r for r in in_era if r["observed_on"] >= ref["current_era_from"]]
    if req.as_of is not None:
        cutoff = req.as_of.isoformat()
        kept = [r for r in in_era if r["observed_on"] <= cutoff]
        if excluded is not None:
            excluded["reference_rows"] = excluded.get("reference_rows", 0) + len(in_era) - len(kept)
        in_era = kept
    exact = [r for r in in_era if _bounds_match(r.get("rating_mva"), mva) and _bounds_match(r.get("voltage_kv"), req.voltage_kv)]
    specific = (mva is not None or req.voltage_kv is not None) and bool(exact)
    return (exact, True) if specific else (in_era, False)


def _history_available(records: list[DeliveryRecord], as_of: date | None) -> tuple[list[DeliveryRecord], int]:
    """Records whose delivery was complete (order week + actual weeks) on or before as_of."""
    if as_of is None:
        return list(records), 0
    kept = [h for h in records if _EPOCH + timedelta(weeks=h.order_week + h.actual_weeks) <= as_of]
    return kept, len(records) - len(kept)


def reference_range(rows: list[dict]) -> tuple[float, float, float] | None:
    """P10/P50/P90 of the pooled published values of the rows."""
    values = sorted(v for r in rows for v in _row_values(r))
    if not values:
        return None
    return _quantile(values, 0.10), _quantile(values, 0.50), _quantile(values, 0.90)


def _src(rows: list[dict]) -> list[str]:
    return sorted({r["source_url"] for r in rows})


def _rank(drivers: list[DriverEffect]) -> list[DriverEffect]:
    quant = sorted((d for d in drivers if d.effect_weeks is not None), key=lambda d: (-abs(d.effect_weeks), d.name))
    rest = sorted((d for d in drivers if d.effect_weeks is None), key=lambda d: (d.status != "check_only", d.name))
    return quant + rest


def _schedule_dependency(duration: float | None, source: str | None) -> ScheduleDependency:
    source = (source or "").strip() or None
    status = "missing" if duration is None else "sourced" if source else "unsourced"
    return ScheduleDependency(status=status, duration_weeks=duration, source=source)


@measured
def predict_lead_time(request: LeadTimePredictionRequest) -> LeadTimePrediction:
    """Driver-based lead-time prediction: P10/P50/P90 weeks, on-site week range, ranked sourced drivers, hand-off."""
    ref = load_reference(request.reference_path)
    policy = ref["policy"]
    req = request
    drivers: list[DriverEffect] = []
    needs: list[str] = []
    limits = [
        "Reference rows are published quoted or surveyed lead times (many via secondary aggregators), not realised deliveries.",
        "Most sources do not state whether the figure ends at the factory gate or at site.",
        "The reference range is the 10th-90th percentile of pooled published observations; it is not a calibrated coverage guarantee.",
    ]
    cohort = [h for h in req.history if h.category in (req.category, "general")]
    history, hist_excluded = _history_available(cohort, req.as_of)  # chronology filter BEFORE cohort use
    excluded_counts: dict[str, int] = {}
    chrono: list[str] = []
    mva_norm, rating_issue = normalized_rating_mva(req)
    if rating_issue:
        needs.append(rating_issue)
    elif mva_norm is not None:
        small, large = (req.category in ("power_transformer", "gsu_transformer") and mva_norm < 1.0),                        (req.category == "distribution_transformer" and mva_norm > 10.0)
        if small or large:
            needs.append(f"Size class: rating {mva_norm:g} MVA is outside the usual size class of {req.category}; "
                         "reference rows for this category are not a like-for-like comparison.")
    quote_future = req.quote_date is not None and req.as_of is not None and req.quote_date > req.as_of
    stated_slot = req.quoted_production_weeks
    if quote_future:
        stated_slot = None
        msg = (f"Quote dated {req.quote_date} is after as_of {req.as_of}: future evidence, excluded. "
               "Its stated slot was not used; re-date or re-confirm the quote.")
        chrono.append(msg)
        needs.append(msg)
    method = "none"
    p10 = p50 = p90 = None
    confidence, basis = "insufficient", ""
    sized_rows, size_matched = select_rows(ref, req, excluded=excluded_counts)
    rows_used = [{"id": r["id"], "source_url": r["source_url"], "access_date": r["access_date"]} for r in sized_rows]
    slot_slip: DriverEffect | None = None

    use_history = stated_slot is not None and len(history) >= policy["min_history_records"]
    if use_history:
        fc = forecast_lead_time(history, ForecastQuery(
            supplier_id=req.manufacturer or "unknown", quoted_weeks=stated_slot, current_week=req.order_week))
        method = "history_conformal"
        p10, p50, p90 = fc.p10_weeks, fc.p50_weeks, fc.p90_weeks
        q, ratio = stated_slot, fc.base_slip_ratio
        slot_slip = DriverEffect(
            name="stated_production_slot_and_supplier_slip", status="quantified", effect_weeks=round(q * ratio - q, 2),
            basis=f"Recency-weighted actual/quoted ratio {ratio} over {fc.observations_used} supplied records "
                  f"({fc.supplier_observations} from this supplier) applied to the {q:g}-week stated slot.",
            sources=fc.sources + fc.source_record_ids[:5])
        drivers.append(slot_slip)
        for name, eff in (("market_regime", q * ratio * (fc.regime_multiplier - 1)),
                          ("seasonality", q * ratio * (fc.seasonal_multiplier - 1)),
                          ("capacity_utilization", q * fc.capacity_adjustment)):
            if abs(eff) > 0:
                drivers.append(DriverEffect(name=name, status="quantified", effect_weeks=round(eff, 2),
                                            basis="Estimated from the supplied history, shrunk toward priors when thin.",
                                            sources=fc.sources))
        if fc.interval_status != "in_sample_conformal":
            limits.append("Supplied history is below the calibration minimum; interval is not calibrated.")
        limits.append("History interval residuals are in-sample; coverage can fall below nominal under drift.")
        n = fc.observations_used
        confidence = "medium" if n >= 30 and fc.interval_status == "in_sample_conformal" else "low"
        basis = (f"{n} supplied delivery records in this category ({fc.supplier_observations} for the supplier); in-sample conformal "
                 "interval. Never rated above medium: no independent live-outcome validation.")
    elif len(sized_rows) >= policy["min_rows_for_reference_range"]:
        method = "reference_table"
        p10, p50, p90 = reference_range(sized_rows)
        confidence = "low"
        basis = (f"{len(sized_rows)} published current-era observations "
                 f"({'size/voltage matched' if size_matched else 'category-wide; rating not matched or not supplied'}); "
                 "no usable supplied history. Capped at low.")
        if req.history:
            limits.append("Supplied history was not used: too few comparable records or no stated production slot.")
    else:
        basis = (f"Only {len(sized_rows)} published observations match this category; at least "
                 f"{policy['min_rows_for_reference_range']} are required and no sufficient history was supplied.")
        needs.append("Obtain comparable delivery history or a dated supplier commitment; no range is issued from thin evidence.")

    # ---- reference-based drivers: category/size, market backlog ----
    pre_rows, _ = select_rows(ref, req, era="pre_pandemic", excluded=excluded_counts)
    pre = reference_range(pre_rows) if pre_rows else None
    cur = reference_range(sized_rows) if sized_rows else None
    if cur is not None and pre is not None:
        if method == "reference_table":
            drivers.append(DriverEffect(
                name="equipment_category_and_rating", status="quantified", effect_weeks=round(pre[1], 2),
                basis=f"Pre-pandemic median of published observations for {req.category} (rating matched={size_matched}).",
                sources=_src(pre_rows)))
        drivers.append(DriverEffect(
            name="market_backlog", status="quantified", effect_weeks=round(cur[1] - pre[1], 2),
            basis="Current-era median minus pre-pandemic median for the same category.", sources=_src(sized_rows + pre_rows)))
    else:
        if cur is not None and method == "reference_table":
            drivers.append(DriverEffect(
                name="equipment_category_and_rating", status="quantified", effect_weeks=round(cur[1], 2),
                basis=f"Current-era median of published observations for {req.category} (rating matched={size_matched}).",
                sources=_src(sized_rows)))
        drivers.append(DriverEffect(name="market_backlog", status="not_quantified",
                                    basis="No pre-pandemic reference rows for this category, so the backlog uplift cannot be separated."))

    # ---- stated slot ----
    if stated_slot is None:
        drivers.append(DriverEffect(name="stated_production_slot", status="not_quantified",
                                    basis="Stated slot excluded: quote dated after as_of." if quote_future else "No stated slot supplied."))
    else:
        q = stated_slot
        if method == "reference_table":
            ref_rng = (p10, p50, p90)
        elif len(sized_rows) >= policy["min_rows_for_reference_range"]:
            ref_rng = reference_range(sized_rows)
        else:
            ref_rng = None
        hist_min = min((h.actual_weeks for h in history), default=None)
        row_ids = ", ".join(r["id"] for r in sized_rows[:6])
        if ref_rng is not None:
            lo, _, hi = sorted(ref_rng)
            pos = "below the P10" if q < lo else "above the P90" if q > hi else "within the P10-P90"
            drivers.append(DriverEffect(name="stated_production_slot", status="check_only",
                                        basis=f"Stated {q:g} weeks is {pos} of range {lo:.0f}-{hi:.0f} weeks.", sources=_src(sized_rows)))
            if not lo <= q <= hi:
                needs.append(f"Stated slot of {q:g} weeks is {pos} of the published range {lo:.0f}-{hi:.0f} weeks "
                             f"({'optimistic: ' if q < lo else ''}reference rows {row_ids}); confirm it with the supplier in writing.")
        elif method != "reference_table":
            drivers.append(DriverEffect(name="stated_production_slot", status="not_quantified",
                                        basis="No sufficient published reference range to test the stated slot against."))
        if hist_min is not None and q < hist_min:
            needs.append(f"Stated slot of {q:g} weeks is below the shortest delivered time in the supplied history "
                         f"({hist_min:g} weeks over {len(history)} records): optimistic; confirm it with the supplier in writing.")

    # ---- additive buyer-side items, only from caller-supplied values ----
    drawing_duration = None
    if req.drawing_approval_cycles is not None and req.drawing_cycle_weeks is not None:
        drawing_duration = req.drawing_approval_cycles * req.drawing_cycle_weeks
    dependencies = {
        "transit": _schedule_dependency(req.transit_weeks, req.transit_weeks_source),
        "drawing_approval": _schedule_dependency(drawing_duration, req.drawing_cycle_source),
    }
    missing = [name for name, dep in dependencies.items() if dep.status == "missing"]
    unsourced = [name for name, dep in dependencies.items() if dep.status == "unsourced"]
    transit_in_base = {"po_to_site": True, "po_to_factory_gate": False}.get(req.base_duration_basis)
    drawings_in_base = req.drawings_in_base
    in_base = {"transit": transit_in_base, "drawing_approval": drawings_in_base}
    # A dependency already inside the base duration is never added and never required.
    missing = [n for n in missing if in_base[n] is not True]
    unsourced = [n for n in unsourced if in_base[n] is not True]
    excludes = missing + unsourced
    unknown_basis = [n for n, v in in_base.items() if v is None]
    includes = ["equipment_delivery"]
    added = 0.0          # added only where the basis states the item is excluded from the base
    maybe_added = 0.0    # sourced durations whose basis is unknown (conditional range only)
    for name, basis_text in (
        ("transit", "Provide transit weeks and a carrier or forwarder reference."),
        ("drawing_approval", "Provide the cycle count and weeks per cycle with their source."),
    ):
        dep = dependencies[name]
        duration = dep.duration_weeks if dep.status == "sourced" else None
        state = in_base[name]
        if state is True:
            eff_text = "Stated as already included in the base lead time; not added."
        elif duration is None:
            eff_text = basis_text
        elif state is None:
            eff_text = "Duration supplied, but whether the base lead time already includes it is unknown; not added to a schedule-ready date."
        else:
            eff_text = "Duration from caller-supplied inputs and reference; base stated to exclude it."
        drivers.append(DriverEffect(
            name="drawing_approval_cycles" if name == "drawing_approval" else name,
            status="not_quantified" if (duration is None or state is not False) else "quantified",
            effect_weeks=round(duration, 2) if (duration is not None and state is False) else None,
            basis=eff_text,
            sources=[dep.source] if (duration is not None and state is False) else [],
        ))
        if state is True:
            includes.append(f"{name}(in_base)")
        elif state is False and duration is not None:
            includes.append(name)
            added += duration
        elif state is False:
            needs.append(f"{name} duration is {dep.status}. {basis_text}")
        else:
            if duration is not None:
                maybe_added += duration
            needs.append(f"{name}: the base lead time's start/end basis is unknown (set "
                         f"{'base_duration_basis' if name == 'transit' else 'drawings_in_base'}); "
                         f"{'duration ' + format(duration, 'g') + ' weeks supplied but not added' if duration is not None else 'duration ' + dep.status}.")
    if unknown_basis:
        excludes = sorted(set(excludes + unknown_basis))

    # ---- drivers with no cited numeric basis ----
    for name, value, why in (
        ("custom_vs_standard", req.custom_design, "Sources say custom arrangements queue behind standard ones but give no week figure."),
        ("liquid_vs_dry", req.cooling, "No bundled source separates liquid-filled from dry-type lead times."),
        ("manufacturer", req.manufacturer, "Only two public bids name manufacturers (Harbor Springs: 70-75 vs 194-246 weeks); that spread widens the range but is not a per-manufacturer effect."),
        ("region", req.region, "Reference rows are US observations; no regional factor is cited."),
    ):
        if name == "manufacturer" and use_history:
            continue
        drivers.append(DriverEffect(name=name, status="not_quantified", basis=why + (f" Supplied: {value}." if value is not None else "")))
    if quote_future:
        drivers.append(DriverEffect(name="quote_age", status="check_only",
                                    basis=f"Quote dated {req.quote_date} is after as_of {req.as_of}; treated as future evidence, not as an age."))
    elif req.quote_date is not None and req.as_of is not None:
        age = (req.as_of - req.quote_date).days
        drivers.append(DriverEffect(name="quote_age", status="check_only",
                                    basis=f"Quote is {age} days old; review threshold {policy['stale_quote_days']} days (policy, not a forecast effect)."))
        if age > policy["stale_quote_days"]:
            needs.append(f"Quote is {age} days old (over {policy['stale_quote_days']}); get it re-confirmed or re-dated.")
    else:
        drivers.append(DriverEffect(name="quote_age", status="not_quantified", basis="Quote date or as-of date missing."))
    if req.custom_design:
        needs.append("Custom design is flagged but its schedule effect is not quantified by the sources; obtain a supplier slot.")

    # ---- ranges and hand-off ----
    out: dict[str, Any] = {}
    thin = p10 is None
    wide = False
    if not thin:
        p10, p50, p90 = sorted((p10, p50, p90))
        ratio = (p90 - p10) / p50 if p50 else float("inf")
        wide = ratio > policy["wide_range_ratio"]
        if wide:
            needs.append(f"Range is too wide to act on (P10-P90 spans {ratio:.1f}x the median); obtain a dated supplier commitment.")
        out = dict(p10_weeks=round(p10, 1), p50_weeks=round(p50, 1), p90_weeks=round(p90, 1))
        if unknown_basis or excludes:
            hi_add = added + maybe_added
            out["conditional_on_site_week_range"] = (round(req.order_week + p10, 1), round(req.order_week + p90 + hi_add, 1))
            if unknown_basis:
                needs.append("Start/end basis of the base lead time is unknown: the on-site week is a conditional range only "
                             "and is not schedule-ready until the basis is confirmed.")
        if not excludes:
            out.update(
                delivered_p10_weeks=round(p10 + added, 1), delivered_p50_weeks=round(p50 + added, 1),
                delivered_p90_weeks=round(p90 + added, 1),
                on_site_week_range=(round(req.order_week + p10 + added, 1), round(req.order_week + p90 + added, 1)),
                on_site_week_likely=round(req.order_week + p50 + added, 1),
            )
        if method == "reference_table" and not size_matched:
            needs.append("Rating or voltage not matched to a reference size class; supply it for a tighter range.")
    if req.as_of is not None:
        excluded_counts["history_records"] = hist_excluded
        n_ref, n_hist = excluded_counts.get("reference_rows", 0), hist_excluded
        chrono.append(f"Evidence cutoff {req.as_of}: excluded {n_ref} reference rows and {n_hist} history records dated after it.")
        if thin and (n_ref or n_hist):
            needs.append(f"Too little evidence dated on or before {req.as_of} remains after excluding {n_ref} reference rows and "
                         f"{n_hist} history records from later dates; abstaining.")
    elif req.history:
        chrono.append("No as_of supplied: no chronological cutoff was applied to history or reference rows.")
    actionable = not thin and not wide and not excludes and not any(
        n.startswith(("Stated slot", "Quote is", "Quote dated", "Custom", "Conflicting", "Size class")) for n in needs
    ) and not unknown_basis
    return LeadTimePrediction(
        category=req.category, method=method, **out, added_weeks_p50=round(added, 2),
        evidence_cutoff=req.as_of, excluded_after_cutoff=excluded_counts, chronology_notes=chrono,
        on_site_includes=includes, on_site_excludes=excludes, drivers=_rank(drivers),
        not_quantified=sorted(d.name for d in drivers if d.status == "not_quantified"),
        confidence_level=confidence, confidence_basis=basis,
        interval_meaning=("In-sample conformal 10th-90th percentile on supplied delivery history." if method == "history_conformal"
                          else "10th-90th percentile of pooled published observations; a spread of the market, not calibrated coverage."
                          if method == "reference_table" else "No interval issued."),
        actionable=actionable, needs_human=needs, reference_rows_used=rows_used,
        reference_version=ref["version"], limitations=limits,
        schedule_handoff=LeadTimeScheduleHandoff(
            **dependencies, missing_dependencies=missing, unsourced_dependencies=unsourced,
            on_site_week_range=out.get("on_site_week_range"), on_site_week_likely=out.get("on_site_week_likely"),
            conditional_on_site_week_range=out.get("conditional_on_site_week_range"), unknown_basis=unknown_basis,
            review_required=bool(unknown_basis or excludes), actionable=actionable, needs_human=needs,
        ))
