"""Chronological procurement forecast replay on the public USAID SCMS delivery history."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from math import ceil
from pathlib import Path
from statistics import mean, median

from pharos.checks import ComparableObservation, ProductionRange, WeekFact, estimate_arrival

SOURCE_SHA256 = "9cffdb4ab8c6135b0f999c91b3a5c6e88a3c3dfc28c7c85feb9e97f986e3578a"
HOLDOUT_START = date(2013, 1, 1)


@dataclass(frozen=True)
class Order:
    group: tuple[str, str, str]
    issued: date
    scheduled: date
    actual: date
    recorded: date


def parse_date(value):
    format_string = "%m/%d/%Y" if "/" in value else "%d-%b-%y"
    return datetime.strptime(value, format_string).date()


def read_events(path: Path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCE_SHA256:
        raise ValueError("Unexpected SCMS release hash.")
    groups = defaultdict(list)
    columns = ("PO Sent to Vendor Date", "Scheduled Delivery Date", "Delivered to Client Date", "Delivery Recorded Date")
    with path.open(encoding="cp1252", newline="") as handle:
        for row in csv.DictReader(handle):
            groups[row["Project Code"], row["PO / SO #"]].append(row)
    counts = Counter(order_groups=len(groups))
    orders = {}
    for key, rows in groups.items():
        try:
            traces = [tuple(parse_date(row[col]) for col in columns) for row in rows]
        except ValueError:
            counts["missing_or_invalid_dates"] += 1
            continue
        comparable = {(row["Vendor"], row["Product Group"], row["Fulfill Via"]) for row in rows}
        issued = {row[0] for row in traces}
        if len(comparable) != 1 or len(issued) != 1 or not all(next(iter(comparable))):
            counts["ambiguous_order_group"] += 1
            continue
        start = next(iter(issued))
        if any(row[1] <= start or row[2] < start for row in traces):
            counts["invalid_chronology"] += 1
            continue
        group = next(iter(comparable))
        orders[key] = Order(group, start, max(row[1] for row in traces), max(row[2] for row in traces),
                            max(max(row[2], row[3]) for row in traces))
    return counts, orders


def weeks(days):
    return ceil(days / 7)


def backtest(path):
    counts, orders = read_events(path)
    records = defaultdict(list)
    for key, row in orders.items():
        records[row.group].append((key, row))
    holdout = sorted((key, row) for key, row in orders.items() if row.issued >= HOLDOUT_START)
    errors = []
    for key, order in holdout:
        history = sorted(((identifier, item) for identifier, item in records[order.group]
                          if item.recorded < order.issued and identifier != key),
                         key=lambda pair: pair[1].recorded, reverse=True)[:100]
        elapsed = (order.actual - order.issued).days
        quote = (order.scheduled - order.issued).days
        if len(history) < 9:
            continue
        observations = [
            ComparableObservation(quoted_weeks=weeks((item.scheduled - item.issued).days),
                                  actual_weeks=weeks((item.actual - item.issued).days),
                                  source=f"SCMS {identifier[0]} / {identifier[1]}")
            for identifier, item in history
        ]
        estimate = estimate_arrival(
            ProductionRange(minimum=weeks(quote), maximum=weeks(quote), source="SCMS Scheduled Delivery Date"),
            WeekFact(value=0, source="SCMS dates cover full PO-to-client elapsed time"),
            start="order", order_week=WeekFact(value=0, source="SCMS PO Sent to Vendor Date"),
            comparable_observations=observations,
        ).empirical_forecast
        assert estimate is not None
        predicted = estimate.median_arrival_week * 7
        upper = estimate.upper_arrival_week * 7
        probability = (1 + sum(item.actual <= item.scheduled for _, item in history)) / (2 + len(history))
        errors.append((abs(predicted - elapsed), abs(quote - elapsed), elapsed <= upper, upper - quote, probability, elapsed <= quote, abs(weeks(quote) * 7 - elapsed)))
    total = len(errors)
    if total == 0:
        raise ValueError("No held-out orders had comparable observations.")
    bins = []
    for lower in range(0, 100, 20):
        bucket = [(prob, actual) for _, _, _, _, prob, actual, _ in errors if lower <= prob * 100 < lower + 20]
        if bucket:
            bins.append({"band_lower_pct": lower, "orders": len(bucket),
                         "mean_probability": round(mean(p for p, _ in bucket), 4),
                         "observed_frequency": round(mean(y for _, y in bucket), 4)})
    return {
        "source_sha256": SOURCE_SHA256, "holdout_from": HOLDOUT_START.isoformat(),
        "filter_counts": counts, "eligible_orders": len(orders), "holdout_orders": len(holdout),
        "forecast_orders": total, "insufficient_comparables": len(holdout) - total,
        "scheduled_date_mae_days": round(mean(row[1] for row in errors), 2),
        "scheduled_date_rounded_to_weeks_mae_days": round(mean(row[6] for row in errors), 2),
        "estimate_mae_days": round(mean(row[0] for row in errors), 2),
        "upper_90_coverage": round(mean(row[2] for row in errors), 4),
        "upper_days_beyond_schedule_median": median(row[3] for row in errors),
        "on_time_brier": round(mean((row[4] - row[5]) ** 2 for row in errors), 4),
        "always_on_time_brier": round(mean(not row[5] for row in errors), 4),
        "on_time_reliability": bins,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    print(json.dumps(backtest(args.csv), indent=2))
