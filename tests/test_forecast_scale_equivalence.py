import hashlib
import json
from datetime import date, timedelta
from math import ceil, floor
from random import Random
from statistics import median
from sys import argv
from time import perf_counter

import pytest

from pharos.lead_time_forecast import Order, Request, backtest, forecast


def _reference(request):
    """Independent direct replay (V20's filtering rules, no index/memo)."""
    def eligible(order, as_of):
        return (order.family.casefold() == request.family.casefold()
                and order.region.casefold() == request.region.casefold()
                and 0 < (as_of - order.ordered).days <= request.lookback_days
                and order.observed_at < as_of)

    def fit(as_of, supplier):
        market = sorted((item for item in request.history if eligible(item, as_of)),
                        key=lambda item: (item.ordered, item.observed_at, item.id))
        supplier_history = [item for item in market if item.supplier.casefold() == supplier.casefold()]
        if len(market) < request.minimum_fit_orders:
            return None
        rows = supplier_history if len(supplier_history) >= request.minimum_supplier_orders else market
        return "supplier" if rows is supplier_history else "family_region", rows, median([o.days for o in market])

    as_of = request.as_of
    matches = [o for o in request.history if eligible(o, as_of)]
    current = fit(as_of, request.supplier)
    if current is None:
        return {"status": "insufficient_comparable_history", "estimate_days": None,
                "interval_days": None, "eligible_orders": len(matches)}
    scope, sourced, category = current
    center = median([o.days for o in sourced])
    calibration = [o for o in matches if scope != "supplier" or o.supplier.casefold() == request.supplier.casefold()]
    calibration.sort(key=lambda item: (item.ordered, item.id))
    calibration = calibration[-100:]
    residuals = []
    for order in calibration:
        replay = fit(order.ordered, order.supplier)
        if replay and replay[0] == scope:
            residuals.append(abs(median([o.days for o in replay[1]]) - order.days))
    k = ceil((len(residuals) + 1) * request.coverage)
    interval = None
    if len(residuals) < 8:
        reason = "insufficient_route_residuals"
    elif k > len(residuals):
        reason = "target_coverage_exceeds_finite_rank"
    else:
        err = sorted(residuals)[k - 1]
        interval = [max(1, floor(center - err)), ceil(center + err)]
        reason = "available"
    return {"status": "estimated" if interval else "estimate_without_interval", "estimate_days": center,
            "category_median_days": category, "fit": scope,
            "source_records": [{"order_id": row.id, "source": row.source} for row in sourced],
            "interval_days": interval, "interval_target_coverage": request.coverage if interval else None,
            "interval_calibration_rows": len(residuals), "interval_candidate_rows": len(calibration),
            "interval_reason": reason, "eligible_orders": len(matches)}


@pytest.mark.parametrize("seed", [0, 17, 64, 910])
def test_index_matches_reference_for_mixed_markets_and_observation_boundaries(seed):
    gen = Random(seed)
    today = date(2026, 12, 7)
    orders = []
    for i in range(180):
        ordered = today - timedelta(days=gen.randrange(-2, 230))
        delivery = ordered + timedelta(days=gen.randrange(1, 30))
        orders.append(Order(id=f"PO-{i:03}", family=gen.choice(["Transformer", "TRANSFORMER", "Switch"]),
                            region=gen.choice(["US", "us", "CA"]),
                            supplier=gen.choice(["Supplier A", "supplier A", "Other"]),
                            source=f"Buyer register row {i}", ordered=ordered, delivered=delivery,
                            observed_at=delivery + timedelta(days=gen.randrange(0, 15))))
    gen.shuffle(orders)
    request = Request(family="transformer", region="US", supplier="supplier A", as_of=today, history=orders)
    for horizon in (30, 61, 109, 730):
        for supplier in ("supplier A", "Other", "Unknown"):
            settings = request.model_copy(update={"lookback_days": horizon, "supplier": supplier, "coverage": 0.95})
            expected = _reference(settings)
            result = forecast(settings)
            assert {key: result[key] for key in expected} == expected


def _capsize(rows):
    start = date(2000, 1, 1)
    orders = []
    for index in range(3000):
        ordered = start + timedelta(days=index // 2)
        delivered = ordered + timedelta(days=4 + index % 34)
        orders.append(Order(id=f"P{index:04}", family="transformer", region="US", supplier=f"supplier-{index % 5}",
                            ordered=ordered, delivered=delivered, observed_at=delivered + timedelta(days=index % 7),
                            source=f"PO report row {index}"))
    request = Request(family="transformer", region="US", supplier="supplier-1", lookback_days=1460,
                      as_of=start + timedelta(days=1550), history=orders)
    begun = perf_counter()
    result = backtest(request, start + timedelta(days=1500 - rows // 2))
    elapsed = perf_counter() - begun
    raw = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    return result, elapsed, hashlib.sha256(raw).hexdigest()


def test_forty_row_walk_forward_matches_full_reference_digest():
    _, _, digest = _capsize(40)
    assert digest == "d1cb373070a203b05530cc568a5cfc0d6a2a5f5bad3bc35c482fc2d30f0e70a3"


def test_allowed_cap_walk_forward_emits_all_rows():
    result, _, _ = _capsize(200)
    assert result["eligible_rows"] == result["scored_rows"] == 200
    assert all(row["interval_days"] for row in result["rows"])
    assert result["rows"][0]["outcome_source"] == "PO report row 2800"
    assert result["rows"][-1]["outcome_source"] == "PO report row 2999"


if __name__ == "__main__":
    report, elapsed, checksum = _capsize(int(argv[1]) if len(argv) > 1 else 200)
    print(f"{elapsed:.3f} s; {report['scored_rows']} rows; sha256 {checksum}")
