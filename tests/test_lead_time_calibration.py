from __future__ import annotations

import random

from pharos.forecasting import DeliveryRecord, ForecastQuery
from pharos.lead_time_calibration import calibrate_lead_time


def _make_records(n: int = 40, *, seed: int = 7, slip: float = 1.25, noise: float = 1.5) -> list[DeliveryRecord]:
    rng = random.Random(seed)
    out: list[DeliveryRecord] = []
    for i in range(n):
        quoted = 10.0 + (i % 5) * 2.0
        actual = max(1.0, quoted * slip + rng.uniform(-noise, noise))
        out.append(
            DeliveryRecord(
                record_id=f"rec-{i:03d}",
                supplier_id="sup-a" if i % 2 == 0 else "sup-b",
                quoted_weeks=quoted,
                actual_weeks=round(actual, 3),
                order_week=i * 2,
                month=(i % 12) + 1,
                source="unit-test",
            )
        )
    return out


def test_calibrated_quantiles_are_monotone():
    records = _make_records(36)
    q = ForecastQuery(supplier_id="sup-a", quoted_weeks=14.0, current_week=80, month=3)
    res = calibrate_lead_time(records, q, nominal_coverage=0.80)
    assert res.calibration_method == "split_conformal"
    assert res.calibration_residuals_used >= 8
    assert res.p10_weeks <= res.p50_weeks <= res.p90_weeks
    assert res.interval_width_weeks >= 0.0


def test_no_future_leakage_from_records_after_current_week():
    base = _make_records(30, seed=11, slip=1.1, noise=0.5)
    # Inject extreme future records strictly after query.current_week (=60)
    future_poison = [
        DeliveryRecord(
            record_id=f"future-{i}",
            supplier_id="sup-a",
            quoted_weeks=10.0,
            actual_weeks=500.0,
            order_week=65 + i,
            month=1,
            source="future",
        )
        for i in range(15)
    ]
    q = ForecastQuery(supplier_id="sup-a", quoted_weeks=12.0, current_week=60, month=2)
    clean_res = calibrate_lead_time(base, q, nominal_coverage=0.80)
    poisoned_res = calibrate_lead_time(base + future_poison, q, nominal_coverage=0.80)

    assert poisoned_res.p10_weeks == clean_res.p10_weeks
    assert poisoned_res.p50_weeks == clean_res.p50_weeks
    assert poisoned_res.p90_weeks == clean_res.p90_weeks


def test_heldout_split_conformal_coverage_in_target_band():
    records = _make_records(90, seed=21, slip=1.2, noise=2.0)
    covered = 0
    total = 0
    for i in range(35, len(records)):
        train = records[:i]
        test = records[i]
        q = ForecastQuery(
            supplier_id=test.supplier_id,
            quoted_weeks=test.quoted_weeks,
            current_week=test.order_week,
            month=test.month,
        )
        fc = calibrate_lead_time(train, q, nominal_coverage=0.80)
        assert fc.p10_weeks <= fc.p50_weeks <= fc.p90_weeks
        if fc.p10_weeks <= test.actual_weeks <= fc.p90_weeks:
            covered += 1
        total += 1

    coverage = covered / total
    assert 0.70 <= coverage <= 0.92
