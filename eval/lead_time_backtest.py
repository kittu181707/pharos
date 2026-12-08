"""Held-out backtest of the driver-based lead-time predictor (pharos.forecasting.predict_lead_time).

Two validations, both reporting P10-P90 interval coverage (nominal 80%) and error:

1. reference_table_group_leave_out: every public bid / procurement-record observation in
   data/lead_time_reference.json is predicted from the table with its whole source group removed
   (same bid tab or article), so correlated bids cannot leak. Outcome = midpoint of the published
   range. These are quoted lead times, not realised deliveries.
2. scms_walk_forward (optional, needs the public USAID SCMS delivery CSV via --scms-csv): chronological
   replay; each held-out order is predicted only from orders already delivered before it was issued.
   Without the file this section is written as not_run.

Usage:  python eval/lead_time_backtest.py [--scms-csv PATH] [--max-holdout N] [--out PATH]
The default output is a NEW file; an existing results file is never overwritten.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pharos.forecasting import (  # noqa: E402
    DeliveryRecord, ForecastQuery, forecast_lead_time, load_reference, reference_range,
)

DEFAULT_OUT = ROOT / "eval" / "results" / "lead_time_driver_backtest_2026-12.json"
OBSERVATION_KINDS = {"bid", "procurement_record"}
NOMINAL = 0.80


def _outcome(row: dict) -> float:
    values = [row[k] for k in ("low_weeks", "high_weeks", "typical_weeks") if row.get(k) is not None]
    return (min(values) + max(values)) / 2


def _summary(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    return {
        "n": len(rows),
        "nominal_coverage": NOMINAL,
        "p10_p90_coverage": round(mean(r["hit"] for r in rows), 4),
        "p50_mae_weeks": round(mean(abs(r["p50"] - r["actual"]) for r in rows), 2),
        "p50_median_abs_error_weeks": round(median(abs(r["p50"] - r["actual"]) for r in rows), 2),
        "mean_interval_width_weeks": round(mean(r["p90"] - r["p10"] for r in rows), 2),
        "below_p10": sum(r["actual"] < r["p10"] for r in rows),
        "above_p90": sum(r["actual"] > r["p90"] for r in rows),
    }


def _chronological_baseline(rows: list[dict], scored: list[dict]) -> dict:
    """Training-only naive baseline: median outcome of same-category rows observed strictly BEFORE each scored row.

    Never uses the scored outcomes themselves, later observations, or the target's own source group.
    Targets with no earlier training row get no baseline and are excluded from this comparison (counted).
    """
    by_id = {r["id"]: r for r in rows}
    errs_base, errs_pred, no_history = [], [], 0
    for s in scored:
        t = by_id[s["id"]]
        group = (t["source_name"], t["observed_on"])
        train = [_outcome(r) for r in rows if r["categories"][0] == t["categories"][0]
                 and r["observed_on"] < t["observed_on"] and (r["source_name"], r["observed_on"]) != group]
        if not train:
            no_history += 1
            continue
        errs_base.append(abs(median(train) - s["actual"]))
        errs_pred.append(abs(s["p50"] - s["actual"]))
    return {"definition": "median of same-category rows observed strictly before the scored row (training-only, chronological)",
            "n_compared": len(errs_base), "n_no_earlier_training_rows": no_history,
            "baseline_mae_weeks": round(mean(errs_base), 2) if errs_base else None,
            "predictor_p50_mae_weeks_same_rows": round(mean(errs_pred), 2) if errs_pred else None,
            "note": "The predictor's own pool is leave-source-group-out but not chronological, so it may see later rows; "
                    "the baseline is the strictly chronological comparator."}


def reference_group_leave_out(path: str | None = None) -> dict:
    ref = load_reference(path)
    rows = [r for r in ref["rows"] if r["era"] == "current" and r["observed_on"] >= ref["current_era_from"]]
    held = [r for r in rows if r["kind"] in OBSERVATION_KINDS]
    scored, skipped = [], []
    for target in held:
        group = (target["source_name"], target["observed_on"])
        # Category-wide training rows: the target's own source group is removed.
        pool = [r for r in rows if r["categories"][0] == target["categories"][0] and (r["source_name"], r["observed_on"]) != group]
        band = reference_range(pool) if len(pool) >= ref["policy"]["min_rows_for_reference_range"] else None
        if band is None:
            skipped.append(target["id"])
            continue
        actual = _outcome(target)
        scored.append({"id": target["id"], "category": target["categories"][0], "actual": actual,
                       "p10": band[0], "p50": band[1], "p90": band[2], "hit": band[0] <= actual <= band[2],
                       "source_url": target["source_url"]})
    by_cat = {c: _summary([s for s in scored if s["category"] == c]) for c in sorted({s["category"] for s in scored})}
    return {"method": "reference_table_group_leave_out", "reference_version": ref["version"],
            "held_out_rows": len(held), "scored": len(scored), "skipped_thin_pool": skipped,
            "overall": _summary(scored), "by_category": by_cat,
            "chronological_baseline": _chronological_baseline(rows, scored),
            "rows": scored,
            "caveat": "Outcomes are published quoted lead times (midpoint of a stated range), not realised deliveries; samples are small and category-specific."}


def backtest_records(records: list[DeliveryRecord], available_week: dict[str, int], *, holdout_from_week: int,
                     min_history: int = 8, max_holdout: int = 500, history_cap: int = 100, coverage: float = 0.90) -> dict:
    """Walk-forward replay of forecast_lead_time on delivery records.

    available_week[record_id] is the week an outcome became known; a record is history only if that is
    strictly before the held-out record's order week. Records with the same supplier are the history.
    """
    held = sorted((r for r in records if r.order_week >= holdout_from_week), key=lambda r: (r.order_week, r.record_id))
    step = max(1, len(held) // max_holdout) if max_holdout else 1
    scored = []
    for target in held[::step]:
        prior = [r for r in records if r.supplier_id == target.supplier_id and r.category == target.category
                 and r.record_id != target.record_id and available_week[r.record_id] < target.order_week]
        prior = sorted(prior, key=lambda r: (available_week[r.record_id], r.record_id))[-history_cap:]
        if len(prior) < min_history:
            continue
        fc = forecast_lead_time(prior, ForecastQuery(supplier_id=target.supplier_id, quoted_weeks=target.quoted_weeks,
                                                     current_week=target.order_week, month=target.month),
                                nominal_coverage=coverage)
        scored.append({"id": target.record_id, "actual": target.actual_weeks, "quoted": target.quoted_weeks,
                       "p10": fc.p10_weeks, "p50": fc.p50_weeks, "p90": fc.p90_weeks,
                       "hit": fc.p10_weeks <= target.actual_weeks <= fc.p90_weeks})
    summary = _summary(scored)
    if scored:
        summary["quoted_mae_weeks"] = round(mean(abs(s["quoted"] - s["actual"]) for s in scored), 2)
    return {"held_out_candidates": len(held), "sampled_every": step, "scored": len(scored),
            "insufficient_history": len(held[::step]) - len(scored), **summary}


def scms_walk_forward(csv_path: Path, max_holdout: int) -> dict:
    sys.path.insert(0, str(ROOT / "eval"))
    import forecast_backtest as fb  # noqa: WPS433  (hash-verified SCMS reader)

    counts, orders = fb.read_events(csv_path)
    epoch = date(2000, 1, 3)
    records, available = [], {}
    for key, o in orders.items():
        rid = "|".join(key)
        records.append(DeliveryRecord(
            record_id=rid, supplier_id="|".join(o.group), quoted_weeks=max((o.scheduled - o.issued).days / 7, 0.1),
            actual_weeks=max((o.actual - o.issued).days / 7, 0.1), order_week=(o.issued - epoch).days // 7,
            month=o.issued.month, category="general", source="USAID SCMS delivery history"))
        available[rid] = (o.recorded - epoch).days // 7
    cutoff = (fb.HOLDOUT_START - epoch).days // 7
    report = backtest_records(records, available, holdout_from_week=cutoff, max_holdout=max_holdout)
    return {"method": "scms_walk_forward", "status": "run", "source_sha256": fb.SOURCE_SHA256,
            "holdout_from": fb.HOLDOUT_START.isoformat(), "filter_counts": dict(counts), **report,
            "interval_nominal_coverage": 0.90, "reported_interval": "P10-P90 (nominal 80%)"}


def main(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scms-csv", type=Path, default=None)
    parser.add_argument("--max-holdout", type=int, default=300)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    if args.out.exists():
        raise SystemExit(f"{args.out} exists; choose a new --out name (existing results are never overwritten).")
    if args.scms_csv and args.scms_csv.exists():
        scms = scms_walk_forward(args.scms_csv, args.max_holdout)
    else:
        scms = {"method": "scms_walk_forward", "status": "not_run",
                "reason": "The public USAID SCMS delivery CSV is not bundled in the repository and was not downloaded; "
                          "run with --scms-csv <path> (SHA-256 checked by eval/forecast_backtest.py)."}
    report = {"generated_for": "Pharos driver-based lead-time predictor", "nominal_interval": "P10-P90 (80%)",
              "reference_table": reference_group_leave_out(), "scms": scms}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({"reference_overall": report["reference_table"]["overall"], "scms": scms.get("status")}, indent=1))
    return report


if __name__ == "__main__":
    main()
