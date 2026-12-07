# Lead-time prediction (driver model)

`pharos.forecasting.predict_lead_time` is the single predictor. It reuses the existing history engine
(`forecast_lead_time`, itself built on `pharos.lead_time_forecast`) and adds a sourced reference table.
Existing tool names and outputs are unchanged; `LeadTimeForecast` gained an optional `p10_weeks`.

## Output
P10/P50/P90 weeks (never a single point), an on-site week range (`order_week` + range + caller-supplied
transit and drawing-approval weeks), ranked drivers with effect in weeks and source URLs, a confidence level
with basis, and `needs_human` / `actionable`. An unquantified driver reports `not_quantified`; nothing is invented.

## Evidence
- **Supplied history** (at least 8 records in the category and a stated slot): recency-weighted actual/quoted
  slip, regime, seasonality and capacity effects, conformal interval. Confidence is at most `medium`, because the
  residuals are in-sample and there is no independent live-outcome validation.
- **Reference table** `data/lead_time_reference.json` (versioned; every row has a source URL and access date):
  Wood Mackenzie, IndustrialSage (citing Terrapin), municipal bid tabs, and the public records in
  `eval/public-procurement`. Range = 10th/50th/90th percentile of the pooled published values for the category
  (size/voltage matched when possible). Confidence is at most `low`. Many rows reach us through secondary
  aggregators and are published quoted or surveyed lead times, not realised deliveries.
- **Market backlog** = current-era median minus pre-pandemic median for the category, where both exist.
- **Not quantified** (no cited numeric basis): custom vs standard, liquid vs dry, manufacturer, region,
  transit mode and distance, drawing-approval cycles. Transit weeks and cycles x weeks-per-cycle are added only when
  the caller supplies them with a source.

## Hand-off
`needs_human` is raised for: fewer than 3 matching reference rows and no usable history; (P90-P10)/P50 above
1.5; a stated slot outside P10-P90; a quote older than 90 days; a custom design; unsourced transit; and an on-site
range that excludes transit or drawing approval. The 1.5 and 90-day values are policy thresholds in the data file.

## Backtest
`python eval/lead_time_backtest.py [--scms-csv PATH] --out NEW_FILE` writes a new report (it refuses to overwrite).
Results: `eval/results/lead_time_driver_backtest_2026-12.json`.
- Reference table, whole-source-group leave-out on 16 public bid/procurement observations: P10-P90 coverage
  **0.6875** against 0.80 nominal, P50 MAE 48.8 weeks, mean interval width 128.7 weeks. The table is a market
  spread, not a calibrated interval, and N is small.
- USAID SCMS walk-forward (each order predicted only from orders delivered before it was issued): harness is
  implemented and tested on constructed fixture records; the CSV is not bundled, so the report records it as `not_run`.
