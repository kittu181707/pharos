# Sparse-history arrival planning

Use `estimate_arrival` (HTTP `POST /api/tools/estimate-arrival`) for a
conservative, **conditional supplier-quote estimate** when there is no
credible historical forecast. Supply the vendor-quoted production range,
transit duration, and an order or approval week, each with its source.
For example, a sourced 22–24 production weeks and two transit weeks from
project week 6 give an on-site window of weeks 30–32. Without the sourced
start week, the result preserves the elapsed 24–26 weeks but gives no
on-site calendar week. It does not add an unexplained contingency or
invent a precise date, a probability, or a firm supplier commitment.
Dated-input completeness is not delivery confidence.

This tool does not discover or import other histories. It counts supplied
identical observations once, discards contradictory duplicates and
requires positive quoted durations for usable ratios. With fewer than five
usable observations it returns neither an observed spread nor a prediction
bound. Five to eight usable observations may produce an explicitly
descriptive spread, never a claimed percentile. An empirical prediction
bound requires at least nine usable observations, actual calendar inputs,
and the stated comparability and exchangeability assumptions. The
fallback calculation preserves the original quote window even if a
descriptive spread is available.

The separate chronological `POST /api/planning/lead-time` endpoint
abstains when data for the requested family and region do not meet its
fit threshold. It does not treat supplier quotes on historical orders
as a current quote, blend unrelated families or regions, or emit an
unsupported interval. When caller-provided comparable history is already
sufficient at family-and-region level, it can still emit that explicitly
labeled estimate; it does not guarantee supplier-specific history.

Synthetic public-API tests check zero, few, duplicate, contradictory and
unusable comparables, absent calendar anchors, the descriptive-only
range, and rejection of wrong-family/wrong-region data. This verifies the
fallback behavior, not calibration, construction-sector accuracy,
supplier reliability, or the authenticity of caller-supplied quotes and
comparables. If no usable quote is available, there is no fallback
estimate on this path.
