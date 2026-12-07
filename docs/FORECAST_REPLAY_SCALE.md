# Forecast replay scale check

The walk-forward backtest keeps one request-local ordered market index.
Bisection bounds each candidate's own lookback, and the outcome must
still have been observed strictly before its target order date. Repeated
numerical fits for the same supplier and date reuse a small summary;
source records retain their prior ordering and are not duplicated in
the cache. No cache state is shared across calls.

Reproduce the deterministic synthetic fixture from the repository root:

```sh
PYTHONPATH=. uv run --locked python tests/test_forecast_scale_equivalence.py 200
PYTHONPATH=. uv run --locked python tests/test_forecast_scale_equivalence.py 40
```

This fixture has 3,000 history orders, including repeated order dates,
five suppliers, delayed observation dates and varying lead times. Timing
covers the serial backtest alone, excluding fixture creation, import,
HTTP, and serialization. In the local CI-like Linux/Python 3.12
workspace the corrected unindexed version took 8.021 seconds for 40
evaluation orders; indexed replay took 0.207 seconds and the full
serialized report SHA-256 matched. At the allowed 200-order cap the
unindexed run exceeded a 28-second timeout; indexed runs took 0.249,
0.391, and 0.322 seconds and produced identical digests, with all 200
rows scored. The original full 200-order digest was not observed.

The tests independently replay the forecast for 48 seeded market/date
and supplier combinations and compare points, interval decisions,
precision/eligibility counts and ordered source references. They also
lock the reference's full 40-order backtest digest. These are bounded
single-workload observations, not a concurrent capacity, production
latency, independent calibration, or SLA claim.
