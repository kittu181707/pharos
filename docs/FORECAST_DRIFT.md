# Lead-time backtest and drift readout

Call `POST /api/planning/lead-time/backtest` with a lead-time `request` and
`test_from`. Use completed orders with dates for ordering, delivery, and when
delivery became known, along with traceable source references. Quote comparisons
require a recorded quoted lead time observed no later than its order. The replay
only trains on outcomes observed strictly before each evaluated order date.

## Reading the results

- `rows` gives the observed calendar-day delivery lead time, its source/date,
  forecast and family-region median estimates, the quote when present,
  interval bounds and hit when provided, plus signed errors. Negative
  error indicates that the estimate was shorter than the observed lead time.
- `drift_monitor` splits eligible orders near the chronological midpoint at
  an order-date boundary chosen before examining errors. It keeps same-day
  orders together and retains abstentions in cohort counts. The split date
  is the first date of the recent cohort.
- Both cohorts show MAE, median absolute and signed error, interval sample and
  observed coverage, and forecast and baseline MAEs. The family-region median
  is compared on the same scored rows as the forecast. Quote MAEs compare
  against forecasts on the exact paired quote rows, not the full cohort.
- `change` is recent minus earlier. Changes in forecast-minus-baseline MAE
  report whether the forecast's error relative to the baseline worsened
  (positive) or improved (negative). A cohort needs at least ten scored orders
  for the report to emit a change. Quote-relative and coverage changes each
  need ten of their own eligible scored observations in both cohorts. Missing
  quantities are null, not zero.

This is a descriptive readout on supplied completed orders, not a statistical
drift alarm or industry calibration. Order mix, delayed reporting and pending
deliveries can change results. Review cohort composition and denominators
before acting; never treat lack of a reported change as evidence of stability.
