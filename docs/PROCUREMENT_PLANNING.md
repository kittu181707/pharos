# Local procurement planning

The existing `assess_delivery_risk` interface is unchanged. The optional planning CLI runs locally and needs no model or network.

```sh
uv run --locked python -m pharos.procurement_planning network network.json
uv run --locked python -m pharos.procurement_planning project-xml project.xml --reviewed-calendar calendar.json
uv run --locked python -m pharos.procurement_planning forecast orders.json
uv run --locked python -m pharos.procurement_planning backtest orders.json --test-from 2025-04-01
```

## Procurement dependency network

Supply a project start date, activities with unique IDs, integer working durations, sources, optional release dates and finish-to-start predecessor IDs, plus an optional project calendar, plans or required finish. Calendar weekdays are integers 0 (Monday) through 6 (Sunday); shutdown dates are ISO dates. Finish boundaries are **exclusive**: one working day starting Friday hands over at the next working day, not on Friday. Model split shipments as separate sourced lot activities and link each installation stage to the lot it consumes. Plans can change duration or release for multiple activities and apply shared risks to explicit activity IDs.

For a scenario-weighted analysis, provide mutually exclusive joint `risk_cases` with probabilities summing to exactly 1 and a separate source for each probability. A shared carrier delay belongs in a single joint case, rather than being multiplied as independent delays. Outputs include the weighted median/p90 finish, probability of missing the deadline, and each activity's scenario-weighted criticality. They are conditional on the scenario assumptions, not calibrated forecasts. Allocation of a shared crew, equipment leveling and sourced automatic synchronisation are **not** performed.

Example:

```json
{
  "project_start": "2026-12-07",
  "calendar": {"weekdays": [0, 1, 2, 3, 4], "shutdowns": ["2026-12-25"]},
  "activities": [
    {"id": "lot1", "duration": 5, "source": "Supplier lot 1 allocation"},
    {"id": "lot2", "duration": 8, "source": "Supplier lot 2 allocation"},
    {"id": "install1", "duration": 2, "source": "Planner approved staged installation", "predecessors": ["lot1"]},
    {"id": "commission", "duration": 1, "source": "Installation logic", "predecessors": ["install1", "lot2"]}
  ],
  "required_finish": "2026-12-22",
  "risk_cases": [
    {"id": "normal", "probability": "0.8", "probability_source": "Illustrative planning case only"},
    {"id": "freight", "probability": "0.2", "probability_source": "Illustrative planning case only",
     "delays": [{"activities": ["lot1", "lot2"], "days": 3, "source": "Shared freight scenario"}]}
  ]
}
```

Microsoft Project import is intentionally narrow: UTF-8 Microsoft Project XML with whole working-day tasks, internal finish-to-start predecessors and zero lag, no project resource allocations, no advanced constraints or task calendars. Supply a separately reviewed calendar JSON as shown above; the tool does not silently construct the original project calendar. Task UID and source XML SHA-256 travel with imported activities. This is not support for MPP, Primavera P6, progress-aware updates, or arbitrary MS Project files. [Microsoft Project predecessor schema](https://learn.microsoft.com/en-us/office-project/xml-data-interchange/predecessorlink-element?view=project-client-2016).

## Historical lead-time baseline

`orders.json` takes `family`, `region`, `supplier`, `as_of`, and `history`. History records have `id`, `family`, `region`, `supplier`, `ordered`, `delivered`, `observed_at`, and a `source` reference. Optional supplier-quote baselines require both `quoted_days` and `quote_observed_at`; the latter must be on or before the order date. All estimates use calendar days, not working days. The median uses same-family, same-region orders, switching to a supplier-specific median only above the configured minimum. It abstains on sparse cross-region or cross-family data, and does not silently fill delivery dates for incomplete orders.

Chronological residuals are calculated by replaying only observations available before each historical order. The interval is omitted when there is too little comparable residual history. The backtest reports observation counts and abstentions, MAE, median signed error, category-median MAE, paired quote and forecast errors, achieved interval coverage, and a descriptive earlier-versus-recent error comparison when enough observations exist. Real construction-order data, validated manufacturing capacity or seasonal effects, planner review, continuous monitoring and independent calibration are **not** demonstrated. Synthetic tests check computation, not performance in the procurement market.

### Optional resource conflict check

Supply `resources` at network level, e.g. `[{"id":"crane","units":1,"source":"Plant allocation record"}]`, and add `"resource_demand":{"crane":1}` to each activity that holds it. Units are positive whole numbers in the same measure for a resource. The calculation uses the **existing CPM earliest dates** and reports shared-capacity overloads on working days. It does not delay activities, optimize the schedule, model separate crew calendars or prove that omitted demands fit. Zero-length milestones do not consume capacity. An activity finishing at a boundary releases capacity before another activity starts there.

Review `resource_capacity.status`, each resource's peak demand and the concrete overload intervals. Details are capped at 50 intervals with omitted counts reported, and each interval lists a bounded sample of active IDs. Scenario probability sums report the supplied joint case weight associated with at least one overload, not a calibrated probability. Compare a separately authored staggered plan to see whether it clears the conflicts and how much time the trade-off costs.

The API also provides bounded JSON wrappers at `POST /api/planning/network`, `POST /api/planning/lead-time`, and `POST /api/planning/lead-time/backtest`. They run the same offline calculators, do not contact suppliers, and inherit private HTTP controls when enabled. The historical backtest accepts `{"request": { ... }, "test_from": "YYYY-MM-DD"}`. Larger jobs remain local CLI operations. This adds no MCP tool and does not change the existing 14-tool registry.
