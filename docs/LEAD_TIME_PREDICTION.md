# Lead-Time Prediction and Conformal Calibration

Pharos forecasts supplier delivery lead times (`P10`, `P50`, `P80`, `P90`) from historical purchase-order records (`pharos.forecasting.forecast_lead_time`) and calibrates interval coverage chronologically via split-conformal residuals (`pharos.lead_time_calibration.calibrate_lead_time`).

## Real shipment backtest

- **Data source:** USAID *Supply Chain Shipment Pricing Data* (`SCMS_Delivery_History_Dataset.csv`, **US Government public domain**; pinned in [`eval/scms_source.json`](../eval/scms_source.json), reproducible via `scripts/fetch_scms.py`).
- **Scope note:** SCMS is a **health-commodity logistics** dataset (`10,324` total rows; `4,235` eligible shipments with valid PO, scheduled, and delivered dates from `2006-04-19` to `2015-08-04`). It is used here to validate the **forecasting calibration and driver-effect methodology**, not as electrical-equipment lead times.
- **Walk-forward method:** Chronological replay (`eval/scms_walkforward.py`) from `2013-01-01` onward (`n = 1,642` held-out shipments). At each order's PO week, only strictly completed deliveries (`delivered_week < order_week`, rolling window of up to 120 shipments) are visible. For calibration, the training window is split chronologically into a proper fit slice and a calibration slice, and finite-sample split-conformal quantiles on out-of-sample `|actual - cal_p50|` residuals are applied around `P50` with **zero future leakage**.

### Overall Before vs. After Calibration (`nominal_coverage = 0.80`)

| Metric | Before Calibration (In-Sample Residuals) | After Split-Conformal Calibration |
| --- | ---: | ---: |
| **Evaluated shipments (`n`)** | 1,642 | 1,642 |
| **P10–P90 empirical coverage** | **0.7083** (70.83%) | **0.8246** (82.46%) |
| **P50 MAE (weeks)** | 0.1706 | 0.1706 |
| **Mean interval width (weeks)** | 0.3447 | 0.7034 |

### Per-Segment Breakdown (`eval/results/lead_time_scms_backtest.json`)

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
