"""Split-conformal calibration for lead-time prediction intervals without future leakage."""
from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, Field

from .forecasting import (
    DeliveryRecord,
    ForecastQuery,
    LeadTimeForecast,
    _point_predict_ratio,
    _weighted_quantile,
    forecast_lead_time,
)


class CalibratedLeadTimeForecast(BaseModel):
    """Lead-time prediction with split-conformal P10 / P50 / P90 quantiles."""

    supplier_id: str
    quoted_weeks: float
    p10_weeks: float
    p50_weeks: float
    p90_weeks: float
    interval_width_weeks: float
    nominal_coverage: float
    calibration_method: Literal["split_conformal", "uncalibrated_fallback"]
    calibration_residuals_used: int
    raw_lower_weeks: float
    raw_p50_weeks: float
    raw_upper_weeks: float
    basis: str


def _order_stat(sorted_vals: list[float], rank_frac: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = min(len(sorted_vals) - 1, max(0, int(round(rank_frac * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


def calibrate_lead_time(
    records: list[DeliveryRecord],
    query: ForecastQuery,
    *,
    nominal_coverage: float = 0.80,
    half_life_weeks: float = 26.0,
    min_fit: int = 12,
    min_cal: int = 8,
    max_cal: int = 60,
) -> CalibratedLeadTimeForecast:
    """Calibrate P10/P50/P90 lead-time intervals using chronological split-conformal residuals.

    Strictly uses only records in `records` with `order_week <= query.current_week`.
    Splits the training window chronologically into a proper fit slice and a calibration slice,
    computes out-of-sample signed residuals on the calibration slice, and applies finite-sample
    split-conformal quantiles around the full-window P50 estimate.
    """
    if not records:
        raise ValueError("At least one DeliveryRecord is required.")
    if not (0.5 <= nominal_coverage < 1.0):
        raise ValueError("nominal_coverage must be in [0.5, 1.0).")

    # Enforce strict chronological boundary: never peek at records after query.current_week.
    eligible = sorted(
        (r for r in records if r.order_week <= query.current_week),
        key=lambda r: (r.order_week, r.record_id),
    )
    if not eligible:
        eligible = sorted(records, key=lambda r: (r.order_week, r.record_id))

    raw_fc: LeadTimeForecast = forecast_lead_time(
        eligible,
        query,
        nominal_coverage=nominal_coverage,
        half_life_weeks=half_life_weeks,
    )
    raw_p50 = max(0.1, raw_fc.p50_weeks)
    raw_lo = min(raw_p50, max(0.1, raw_fc.lower_weeks))
    raw_hi = max(raw_p50, raw_fc.upper_weeks)

    if len(eligible) < min_fit + min_cal:
        return CalibratedLeadTimeForecast(
            supplier_id=query.supplier_id,
            quoted_weeks=round(query.quoted_weeks, 4),
            p10_weeks=round(raw_lo, 4),
            p50_weeks=round(raw_p50, 4),
            p90_weeks=round(raw_hi, 4),
            interval_width_weeks=round(raw_hi - raw_lo, 4),
            nominal_coverage=nominal_coverage,
            calibration_method="uncalibrated_fallback",
            calibration_residuals_used=0,
            raw_lower_weeks=round(raw_lo, 4),
            raw_p50_weeks=round(raw_p50, 4),
            raw_upper_weeks=round(raw_hi, 4),
            basis=f"Fewer than {min_fit + min_cal} eligible training records; returned uncalibrated interval.",
        )

    # Chronological split: fit on earlier records, calibrate on most recent `cal_len` records.
    cal_len = min(max_cal, max(min_cal, int(len(eligible) * 0.4)))
    fit_end = len(eligible) - cal_len
    if fit_end < min_fit:
        fit_end = min_fit
        cal_len = len(eligible) - fit_end

    fit_slice = eligible[:fit_end]
    cal_slice = eligible[fit_end:]

    abs_residuals: list[float] = []
    for cal_rec in cal_slice:
        cal_q = ForecastQuery(
            supplier_id=cal_rec.supplier_id,
            quoted_weeks=cal_rec.quoted_weeks,
            current_week=cal_rec.order_week,
            month=cal_rec.month,
            capacity_utilization=cal_rec.capacity_utilization,
            regime=cal_rec.regime,
        )
        base_r, reg_m, seas_m, cap_a, _, fit_w = _point_predict_ratio(fit_slice, cal_q, half_life_weeks)
        cal_point = cal_q.quoted_weeks * max(0.5, base_r * reg_m * seas_m + cap_a)
        fit_signed = [
            r.actual_weeks - r.quoted_weeks * max(0.5, base_r * (1.12 if r.regime == "tight" else 1.28 if r.regime == "disrupted" else 1.0))
            for r in fit_slice
        ]
        cal_p50 = max(1.0, cal_point + _weighted_quantile(fit_signed, fit_w, 0.50))
        abs_residuals.append(abs(cal_rec.actual_weeks - cal_p50))

    abs_residuals.sort()
    n_cal = len(abs_residuals)
    q_rank = min(1.0, math.ceil((n_cal + 1) * nominal_coverage) / n_cal)
    half_width = _order_stat(abs_residuals, q_rank)

    p50 = raw_p50
    p10 = max(0.1, min(p50, p50 - half_width))
    p90 = max(p50, p50 + half_width)

    return CalibratedLeadTimeForecast(
        supplier_id=query.supplier_id,
        quoted_weeks=round(query.quoted_weeks, 4),
        p10_weeks=round(p10, 4),
        p50_weeks=round(p50, 4),
        p90_weeks=round(p90, 4),
        interval_width_weeks=round(p90 - p10, 4),
        nominal_coverage=nominal_coverage,
        calibration_method="split_conformal",
        calibration_residuals_used=n_cal,
        raw_lower_weeks=round(raw_lo, 4),
        raw_p50_weeks=round(raw_p50, 4),
        raw_upper_weeks=round(raw_hi, 4),
        basis=(
            f"Split-conformal calibration using {n_cal} out-of-sample chronological calibration "
            f"residuals (fit={len(fit_slice)}, cal={n_cal}) at {nominal_coverage:.0%} nominal coverage."
        ),
    )
