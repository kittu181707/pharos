# Lead-time prediction (driver model)

The `forecast_lead_time` MCP tool and `POST /api/tools/forecast-lead-time` accept two modes.
The default `history` mode estimates calendar days from completed order outcomes.
Opt in to `market` with an equipment category, for example
`{"mode":"market","category":"distribution_transformer","rating_kva":500}`.
The published reference projection appears in `market_prediction`.
Python callers of `pharos.forecasting.predict_lead_time` can also supply records for the driver model's
actual-to-quoted ratio fit.

## Output
The driver model reports P10/P50/P90 weeks, ranked drivers with their sources, and review items.
It adds transit and drawing-approval weeks to the baseline and `order_week` to project site arrival
only when both durations have source references. An unquantified driver reports `not_quantified`.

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

## Chronology, units and basis
- With `as_of`, reference rows observed after it and supplied history not yet delivered by it (order week + actual weeks) are excluded
  before any cohort selection. The cutoff and excluded counts are in `evidence_cutoff` and `excluded_after_cutoff`; too little
  remaining evidence abstains. A quote dated after `as_of` is future evidence: it and its stated slot are not used.
- `rating_kva` and `rating_mva` are normalized (1000 kVA = 1 MVA); a disagreement is flagged and no size match is made.
- `base_duration_basis` (`po_to_factory_gate`, `po_to_site`, `unknown`) and `drawings_in_base` say where the base duration ends. Transit and drawing
  weeks are added only when the base excludes them. If unknown, only `conditional_on_site_week_range` is given and review is required.
- Schedule simulation: `prob_on_time` carries `deadline_scope`; `milestone_prob_on_time` and `milestone_criticality` are per milestone.

## Hand-off
`schedule_handoff` carries both dependency statuses, supplied durations and sources, and the review items.
A missing or unsourced transit or drawing-approval duration leaves the site-arrival fields empty.
Use cited zero durations for dependencies confirmed to add no time. Review thin or wide ranges, outlying or
stale quotes, and custom designs. Confirm the supplier's timing and the reference range's start and end milestones.

## Reference-table backtest
`python eval/lead_time_backtest.py [--scms-csv PATH] --out NEW_FILE` writes a new report (it refuses to overwrite).
Results: `eval/results/lead_time_driver_backtest_2026-12.json`.
- The archived JSON and the replay measured at this commit use whole-source-group leave-out on 16 public bid/procurement observations: P10-P90 coverage
  **0.6875** against 0.80 nominal, P50 MAE 48.8 weeks, mean interval width 128.7 weeks. The table is a market
  spread, not a calibrated interval, and N is small.
- Naive comparator (chronological, training-only: median of same-category rows observed strictly before each scored row,
  own source group removed): MAE 51.24 weeks against 48.8 for the P50 on the same 16 rows. The predictor's own pool is
  leave-group-out but not chronological, so this is not a forward-looking validation. An earlier comparator took its median
  over the scored outcomes themselves and is withdrawn.
- USAID SCMS walk-forward (each order predicted only from orders delivered before it was issued): harness is
  implemented and tested on constructed fixture records; the CSV is not bundled, so the report records it as `not_run`.

## Calibration on real shipment history (USAID SCMS)

Method references: Bent Flyvbjerg, [*From Nobel Prize to Project Management: Getting Risks Right*](https://www.pmi.org/learning/library/nobel-project-management-reference-class-forecasting-8068), describes forecasting from comparable past outcomes. Anastasios N. Angelopoulos and Stephen Bates, [*A Gentle Introduction to Conformal Prediction and Distribution-Free Uncertainty Quantification*](https://arxiv.org/abs/2107.07511), describe split conformal calibration. The chronological SCMS replay below reports observed coverage; it does not establish a coverage guarantee for new construction orders.

The archived SCMS run measures interval calibration on held-out health-commodity shipments. On this dataset the scheduled date alone is a strong point estimate: its MAE is 0.075 weeks, against 0.171 weeks for the P50. Pharos therefore reports the P10–P90 band and its measured coverage, and keeps the scheduled or quoted date as the point reference. Calibration widens the band: the mean P10–P90 width goes from 0.34 to 0.70 weeks to reach 0.82 coverage.


- **Data source:** USAID *Supply Chain Shipment Pricing Data* (`SCMS_Delivery_History_Dataset.csv`, **US Government public domain**; pinned in [`eval/scms_source.json`](../eval/scms_source.json), reproducible via `scripts/fetch_scms.py`).
- **Scope note:** SCMS is a **health-commodity logistics** dataset (`10,324` total rows; `4,235` eligible shipments with valid PO, scheduled, and delivered dates from `2006-04-19` to `2015-08-04`). It is used here to validate the **forecasting calibration and driver-effect methodology**, not as electrical-equipment lead times.
- **Walk-forward method:** Chronological replay (`eval/scms_walkforward.py`) from `2013-01-01` onward (`n = 1,642` held-out shipments). At each order's PO week, only strictly completed deliveries (`delivered_week < order_week`, rolling window of up to 120 shipments) are visible. For calibration, the training window is split chronologically into a proper fit slice and a calibration slice, and finite-sample split-conformal quantiles on out-of-sample `|actual - cal_p50|` residuals are applied around `P50` with **zero future leakage**.

#### Overall Before vs. After Calibration (`nominal_coverage = 0.80`)

| Metric | Before Calibration (In-Sample Residuals) | After Split-Conformal Calibration |
| --- | ---: | ---: |
| **Evaluated shipments (`n`)** | 1,642 | 1,642 |
| **P10–P90 empirical coverage** | **0.7083** (70.83%) | **0.8246** (82.46%) |
| **P50 MAE (weeks)** | 0.1706 | 0.1706 |
| **Mean interval width (weeks)** | 0.3447 | 0.7034 |

#### Per-Segment Breakdown (`eval/results/lead_time_scms_backtest.json`)

| Dimension | Segment | `n` | Before Cov | After Cov | P50 MAE (wks) | After Width (wks) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Product Group** | `ARV` | 1,086 | 0.6805 | **0.8554** | 0.1425 | 0.6960 |
| **Product Group** | `HRDT` | 549 | 0.7596 | **0.7614** | 0.2274 | 0.7062 |
| **Product Group** | `ANTM` | 7 | 1.0000 | **1.0000** | 0.0809 | 1.6490 |
| **Shipment Mode** | `Air` | 1,295 | 0.7707 | **0.8286** | 0.1587 | 0.6943 |
| **Shipment Mode** | `Truck` | 240 | 0.3250 | **0.7542** | 0.3018 | 0.7860 |
| **Shipment Mode** | `Ocean` | 89 | 0.7865 | **0.9326** | 0.0229 | 0.7477 |
| **Shipment Mode** | `Air Charter` | 18 | 0.9444 | **0.9444** | 0.0083 | 0.0435 |
| **Top Vendor** | `Orgenics, Ltd` | 292 | 0.7158 | **0.6781** | 0.3396 | 0.7885 |
| **Top Vendor** | `HETERO LABS LIMITED` | 192 | 0.6875 | **0.8542** | 0.0858 | 0.7444 |
| **Top Vendor** | `Aurobindo Pharma Limited` | 179 | 0.8603 | **0.8380** | 0.0808 | 0.5000 |
| **Top Country** | `South Africa` | 236 | 0.3136 | **0.7500** | 0.3065 | 0.7959 |
| **Top Country** | `Vietnam` | 227 | 0.7004 | **0.8811** | 0.1755 | 0.7446 |
| **Top Country** | `Haiti` | 191 | 0.8115 | **0.9267** | 0.0507 | 0.8416 |
