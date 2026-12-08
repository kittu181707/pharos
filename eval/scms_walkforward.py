"""Walk-forward backtest on USAID SCMS shipment history before and after split-conformal calibration."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from pharos.forecasting import DeliveryRecord, ForecastQuery, forecast_lead_time
from pharos.lead_time_calibration import calibrate_lead_time

HOLDOUT_START = date(2013, 1, 1)


def _parse_date(val: str | None) -> date | None:
    v = (val or "").strip()
    if not v or v in {"Pre-PQ Process", "Date Not Captured", "N/A", "NA"}:
        return None
    for fmt in ("%m/%d/%y", "%m/%d/%Y", "%d-%b-%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def load_scms_shipments(csv_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with csv_path.open(encoding="utf-8-sig", errors="replace", newline="") as handle:
        for idx, r in enumerate(csv.DictReader(handle)):
            po = _parse_date(r.get("PO Sent to Vendor Date"))
            sched = _parse_date(r.get("Scheduled Delivery Date"))
            deliv = _parse_date(r.get("Delivered to Client Date"))
            if not (po and sched and deliv):
                continue
            q_days = (sched - po).days
            a_days = (deliv - po).days
            if q_days <= 0 or a_days <= 0:
                continue
            rows.append({
                "idx": idx,
                "po_date": po,
                "deliv_date": deliv,
                "quoted_weeks": round(q_days / 7.0, 4),
                "actual_weeks": round(a_days / 7.0, 4),
                "vendor": (r.get("Vendor") or "unknown").strip(),
                "product_group": (r.get("Product Group") or "unknown").strip(),
                "shipment_mode": (r.get("Shipment Mode") or "unknown").strip(),
                "country": (r.get("Country") or "unknown").strip(),
            })
    rows.sort(key=lambda x: (x["po_date"], x["idx"]))
    return rows


def _summarize_segment(items: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(items)
    return {
        "n": n,
        "before_coverage": round(mean(x["raw_covered"] for x in items), 4),
        "before_p50_mae_weeks": round(mean(x["raw_ae"] for x in items), 4),
        "before_mean_width_weeks": round(mean(x["raw_width"] for x in items), 4),
        "after_coverage": round(mean(x["cal_covered"] for x in items), 4),
        "after_p50_mae_weeks": round(mean(x["cal_ae"] for x in items), 4),
        "after_mean_width_weeks": round(mean(x["cal_width"] for x in items), 4),
        "baseline_scheduled_mae_weeks": round(mean(x["base_ae"] for x in items), 4),
    }


def _top_segments(rows: list[dict[str, Any]], key: str, top_k: int = 8) -> dict[str, Any]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[row[key]].append(row)
    ranked = sorted(buckets.items(), key=lambda kv: len(kv[1]), reverse=True)[:top_k]
    return {name: _summarize_segment(items) for name, items in ranked}


def run_scms_backtest(
    csv_path: Path,
    *,
    nominal_coverage: float = 0.80,
    holdout_start: date = HOLDOUT_START,
    window_size: int = 120,
) -> dict[str, Any]:
    raw_bytes = csv_path.read_bytes()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    shipments = load_scms_shipments(csv_path)
    if not shipments:
        raise ValueError("No eligible SCMS shipments found.")

    epoch = shipments[0]["po_date"]
    records: list[tuple[int, int, DeliveryRecord, dict[str, Any]]] = []
    for s in shipments:
        ow = max(0, (s["po_date"] - epoch).days // 7)
        dw = max(ow + 1, (s["deliv_date"] - epoch).days // 7)
        rec = DeliveryRecord(
            record_id=f"scms-{s['idx']}",
            supplier_id=s["vendor"],
            quoted_weeks=s["quoted_weeks"],
            actual_weeks=s["actual_weeks"],
            order_week=ow,
            month=s["po_date"].month,
            category=s["product_group"],
            source="SCMS",
        )
        records.append((ow, dw, rec, s))

    holdout_week = (holdout_start - epoch).days // 7
    eval_rows: list[dict[str, Any]] = []
    # Maintain strictly completed training pool (deliv_week < current order_week)
    completed: list[DeliveryRecord] = []
    comp_ptr = 0
    # Index records by delivery week for leak-free chronological release into `completed`
    by_deliv = sorted(records, key=lambda x: (x[1], x[0]))

    for ow, _dw, rec, s in records:
        while comp_ptr < len(by_deliv) and by_deliv[comp_ptr][1] < ow:
            completed.append(by_deliv[comp_ptr][2])
            comp_ptr += 1
        if ow < holdout_week:
            continue
        if len(completed) < 30:
            continue
        train_win = completed[-window_size:]
        q = ForecastQuery(
            supplier_id=rec.supplier_id,
            quoted_weeks=rec.quoted_weeks,
            current_week=ow,
            month=rec.month,
        )
        raw_fc = forecast_lead_time(train_win, q, nominal_coverage=nominal_coverage)
        cal_fc = calibrate_lead_time(train_win, q, nominal_coverage=nominal_coverage)
        actual = rec.actual_weeks
        eval_rows.append({
            "product_group": s["product_group"],
            "vendor": s["vendor"],
            "shipment_mode": s["shipment_mode"],
            "country": s["country"],
            "raw_covered": int(raw_fc.lower_weeks <= actual <= raw_fc.upper_weeks),
            "raw_ae": abs(actual - raw_fc.p50_weeks),
            "raw_width": raw_fc.upper_weeks - raw_fc.lower_weeks,
            "cal_covered": int(cal_fc.p10_weeks <= actual <= cal_fc.p90_weeks),
            "cal_ae": abs(actual - cal_fc.p50_weeks),
            "cal_width": cal_fc.interval_width_weeks,
            "base_ae": abs(actual - rec.quoted_weeks),
        })

    return {
        "dataset": "USAID Supply Chain Shipment Pricing Data (SCMS)",
        "license": "US Government public domain",
        "csv_sha256": sha256,
        "eligible_shipments": len(shipments),
        "holdout_start": holdout_start.isoformat(),
        "evaluated_shipments": len(eval_rows),
        "nominal_coverage": nominal_coverage,
        "overall": _summarize_segment(eval_rows),
        "by_product_group": _top_segments(eval_rows, "product_group"),
        "by_shipment_mode": _top_segments(eval_rows, "shipment_mode"),
        "by_vendor_top8": _top_segments(eval_rows, "vendor"),
        "by_country_top8": _top_segments(eval_rows, "country"),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scms-csv", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("eval/results/lead_time_scms_backtest.json"))
    args = ap.parse_args()
    report = run_scms_backtest(args.scms_csv)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("OVERALL:", json.dumps(report["overall"], indent=2))
    print("Wrote", args.out)


if __name__ == "__main__":
    main()
