# Lead-time intervals and sparse histories

The lead-time estimator uses same-family, same-region completed order
outcomes observed strictly before the current order date. A point fit never
sees purchases outside its configured lookback. For an empirical interval,
the estimator considers at most the 100 most recent eligible outcomes; for
a supplier fit, the supplier filter applies **before** the 100-candidate cap.
It replays each of those orders with its own original lookback relative to
that order date. This avoids truncating historical training to the current
order's lookback. Outcomes observed on or after each replay date remain
unavailable to that replay, and residuals must come from the same fit level.

The current point may be a half day (a statistical median); the interval is
outer-rounded to whole positive days, the support of the completed-order
input. The report gives candidate and reused residual counts and explains
why it returned no interval: fewer than eight comparable residuals, or a
target rank above the finite sample. Neither case implies zero uncertainty.
A sparse current history can also return no point at all; unrelated families
and regions are not borrowed to fill missing evidence.

Walk-forward results report empirical coverage on scored intervals only,
with per-row interval availability and counts. They do not show coverage on
all orders or demonstrate calibration for a target market. Completed orders
exclude pending, canceled and unresolved deliveries; repeated supplier
exposures and correlated or delayed reporting remain material limitations.
No industry procurement calibration, timely-alert guarantee, or quoted
availability follows from these local regressions.
