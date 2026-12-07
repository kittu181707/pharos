# Matched-year quarter diagnostics

For a local Python walk-forward replay:

```python
from datetime import date
from pharos.lead_time_forecast import Request, backtest

request = Request.model_validate_json(authorized_history_json)
result = backtest(request, date(2024, 1, 1), quarter_diagnostics=True)
print(result["quarter_diagnostics"])
```

The optional diagnostic groups the existing scored replay orders by **order
date**, not arrival, invoice or due date. The underlying fit never uses an
order outcome before it was observed. A year is included only if the evaluation
window spans January 1 through December 31 and each quarter of that year has at
least five scored orders. At least two matched years are required; every
reported quarter uses the same years. The forecast and family/region median
MAEs give each year equal weight so a busier year cannot dominate one quarter.
Per-year eligible/scored counts disclose sparse and partial cohorts.

A repeated source and identical supplier/order/delivery/observation dates in
the observed supplied market can indicate a duplicate despite different IDs.
The optional diagnostic abstains rather than guessing whether those are
independent observations. The normal replay behaves as before, including its
duplicate-ID rejection. The existing HTTP endpoint and default Python result
are unchanged by this opt-in local diagnostic.

Complete calendar windows are not proof that the supplier or buyer recorded
every transaction. Outstanding orders, late receipts, changed supplier mix
and market drift can bias the comparison. This is retrospective error
disclosure, not a test of seasonal effects, a seasonal forecasting feature, a
causal conclusion or an independently validated accuracy result. Regression
tests use synthetic orders with stated outcome sources only.
