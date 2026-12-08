# Inputs

## Document roles

| role | what it is | notes |
| --- | --- | --- |
| `spec` | the buyer's specification | requirements; "not less than", "maximum" and `±x %` tolerances are understood |
| `original` | baseline equipment documents (the approved unit) | what the alternate is compared against |
| `alternate` | the supplier's submittal for the substitute | required |
| `logistics` | site limits: freight elevator, floor loading, door, overhead clearance, cooling | or pass the same values as `project_facts` |
| `schedule` | project schedule (JSON) | needed for `decide_and_ask` to answer a recovery target |

Text-based PDFs and `.txt` are supported. A page with no text layer is marked unreadable and never guessed at.

## `manifest.json` (a package folder)

```json
{
  "id": "dev-01-oakridge",
  "title": "Oakridge data hall: transformer T1 alternate",
  "recovery_target_weeks": 4,
  "documents": [
    {"role": "spec", "path": "spec.pdf"},
    {"role": "original", "path": "original.pdf"},
    {"role": "alternate", "path": "alternate.pdf"},
    {"role": "logistics", "path": "logistics.pdf"},
    {"role": "schedule", "path": "schedule.json"}
  ],
  "revisions": [{"label": "B", "documents": [{"role": "alternate", "path": "alternate_revB.pdf", "revision": "B"}]}]
}
```

## `schedule.json`

All times are project weeks on a shared calendar. Supply `order_release_week` explicitly (including `0` when supported). An omitted release week is unknown. For delivery lead times the schedule can supply a separate `transit_weeks` offset; do not use a factory-only lead time as an on-site quote without its transit duration.

```json
{
  "milestone": {"name": "Energization", "install_test_weeks": 12},
  "order_release_week": 0,
  "submittal_approval_weeks": 4,
  "substituted_item": "T1",
  "substituted_item_label": "transformer",
  "items": [
    {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 82, "requires": true},
    {"id": "SWGR1", "name": "Main switchgear SWGR-1", "arrival_week": 80, "vendor": "Switchgear vendor", "requires": true}
  ],
  "alternate_routes": [{"description": "mobile crane lift", "ready_week": 40, "source": "Quote CR-114"}],
  "remediation": [{"description": "hatch lift", "weeks": 3, "cost": {"amount": 18500, "currency": "USD", "source": "Quote CR-114"}}],
  "recovery_target_weeks": 4
}
```

* Add the quoted duration to its sourced start event, plus any separately documented transit. Without a dated start the result is `needs_data`, with no dated milestone or purchase recommendation. If the quote does not say which event starts the clock and both dates are available, describe both as conditional scenarios.
* `alternate_routes[].ready_week` is only used when a physical blocker (for example an elevator limit) is found; without a dated alternative the recovery is reported as potential, not promised.
* For a route follow-up, add the route provider as `alternate_routes[].vendor`. If omitted, a named provider at the end of a sourced quote such as `Quote CR-114, Summit Rigging` is used; otherwise Pharos asks the route contractor without inventing a company name.
* A `cost` is reported only when it has a `source`.

### Competing expedite quotes

Add `options` entries for suppliers' proposed changes to an existing order. Give separate offers for the same PO line distinct IDs. Quote prices are incremental and should cover the same required scope.

```json
{
  "options": [
    {
      "id": "swgr-rush",
      "type": "expedite",
      "line": "SWGR1",
      "new_week": 76,
      "new_week_conservative": 79,
      "source": "Quote SG-42, page 1",
      "premium": {"amount": 42000, "currency": "USD", "source": "Quote SG-42, page 2"},
      "conditions": [{"description": "Confirm factory slot in writing", "source": "Quote SG-42, page 1"}]
    }
  ]
}
```

Omit `new_week_conservative` for a single quoted readiness week. Use both endpoints for ranges. The target cutoff is baseline handoff minus target weeks. A plan includes at most one quote per required line, only when the baseline line would miss the plan's cutoff. An expedite on the replaced line applies to the original order only. The brief compares plans at the requested target and the earliest modeled handoff under the supplied dates, with each quote and its source listed in `quote_dates`. Individual quotes still appear for reference. Duplicate option IDs and inverted or missing quoted dates return an input error.

An expedite offer can specify `valid_until` and `validity_source`. Supply `decision_as_of` in the schedule or project facts to evaluate it. Both dates use `YYYY-MM-DD` in the project's calendar. The offer is current through its stated last valid day. Expired offers stay visible with their evidence and are excluded from new plans. A documented expiry with an unavailable decision date requires human confirmation. The tool uses the supplied date so someone replaying a brief later can reproduce the decision.

### Compare scope before ranking price

Set `scope_requirements` in the schedule to a map from PO line ID to required items. Each item has an `id`, `item` and `source` from the buyer's scope. An expedite option supplies `scope` with the same IDs, a `source` from the offer, and a `status` of `included`, `excluded` or `qualified`. A required item missing from the offer is marked silent. For the alternate, supply `substitution_scope` for the replaced line.

An explicit exclusion can be closed by an `add_on` with a nonnegative `price` in the same currency as the base premium and `ready_by_quoted_date: true`. The add-on source must document both the price and readiness. Qualified and silent items trigger a supplier question and keep the comparable total unset. Duplicate scope IDs are rejected. Lines without a buyer scope checklist use the supplied premiums on the caller's comparison basis.

`level_recovery_quote` is independently callable over MCP or as `POST /api/tools/level-recovery-quote`. It takes normalized structured terms with caller-supplied quote references. `scope_reviews` in `recovery_brief` carries those same findings, including the quoted base price, accepted adders and unresolved requirements. Coverage describes the share of requirements closed by the supplied terms. It does not estimate the likelihood that a supplier will deliver. [Complete runnable example](../samples/buyer/scope-tradeoff/schedule.json)

## `project_facts`

```json
{"elevator_capacity_kg": 3600, "slab_limit_kg_m2": 3000, "door_width_mm": 2400, "door_height_mm": 2600,
 "ceiling_clearance_mm": 3000, "cooling_capacity_kw": 20, "schedule": { "...": "as above" }}
```

If a logistics document and a project fact disagree, the value is treated as `conflicting` and not used.

## Optional delay exposure

Supply one `delay_cost_per_week` object in `schedule.json` or as a project fact. An explicit project fact overrides the schedule term. Use the exact scheduled milestone name, an integer contractual `due_week` on the project calendar, one currency and a source for both trigger and rate. `basis` must affirm **flat_uncapped_per_late_week**. See [an illustrative term and separate priced option](../examples/delay-exposure.json). Other clauses (caps, grace periods not captured in the due date, tiers, combined revenue and damages) are outside scope. A nonmatching or unsupported term yields `needs_data`; absent terms produce no financial panel.

Completion = handoff + documented installation/testing duration. Late weeks = max(0, completion − due week). For each option, avoided exposure = (baseline late weeks − option late weeks) × weekly rate, separately on best and conservative dates. A worse option can increase exposure. Net benefit subtracts the complete incremental cost in the same currency; ROI is net benefit / incremental cost × 100 and requires positive cost. Report unknowns as null. These are conditional scenarios, not guaranteed savings or an award recommendation. `buyer_action` is the next procurement step. `recommended_option_id` names a priced expedite or combined option under review. `buyer_plan_id` names the selected overall plan (`keep`, `substitute`, an expedite ID or a combined ID) even when the buyer still needs to confirm a price or condition; it is null when the buyer must ask before a plan can be selected.

## Cases accumulate

A `case_id` names one job. Documents, project facts and the recovery target given for it **accumulate**: a new document for a role is stored as a new revision and replaces the previous one for that role, but a role you do not resend keeps its last document, and facts and a target stay until overwritten. Use a new `case_id` for a different job, otherwise an old specification or schedule can silently apply. Nothing is ever overwritten in the store; every revision and every decision version is kept.

For an update based on a saved brief, pass its version as `expected_version` to `recovery_brief` or `/api/tools/decide`. A mismatch rejects the update with HTTP 409 or an MCP tool error. Reopen the current case before retrying. A brief write commits the uploaded revisions, inputs and resulting decision together. The optional `diff.buyer_before` and `diff.buyer_after` fields show changes in the target, action, selected plan, quoted price and next call. History lets the buyer download each saved brief independently.

SQLite serializes case writes within the same database, including across API and MCP processes. Document loading happens before the write transaction. Use the default offline extraction path when short write times are important.

## Pasted supplier expedite quotes

In an open case, select the required PO line and identify the source. Paste the vendor's text with these four explicit terms:

```text
On-site readiness: Weeks 77–79
Expedite premium: USD 5,000.00
Valid through: 2026-12-06
Conditions: Factory slot subject to confirmation
```

Pharos reports the exact source lines, line numbers and SHA-256 of the pasted text. Shipment dates, implicit currencies, repeated terms and undated expiry stay on hold. To save the offer, enter the as-of date and confirm the full supplier quote, including any terms that fall outside these four lines. Mark an explicit absence of conditions as `Conditions: None`. The brief stores the evidence and creates a new version when the offer changes the inputs. Existing documents and imported offers stay attached across schedule revisions. Use the most recent case version before applying a new quote.

## Commercial bid leveling

Use **Bid leveling** in the workbench or call `level_bids` over MCP or `POST /api/tools/level-bids`. [The five-bid input](../samples/buyer/commercial-bids.json) is a worked example of buyer quantities, vendor line prices, page-and-quote transcriptions, subtotal and validity. Use one bid per vendor and one status per required item. A single bid is accepted for scope and clause review (exclusions, allowances, escalation, freight and tax basis, alternates, unit prices, options): it returns the same hold or clarification as several bids, with no price ranking. These citations are supplied transcriptions, so compare them to the bidder's source before commercial approval.

The subtotal audit adds extended prices for included base-scope lines. Quote currency, quantities, units, included scope and validity must agree to produce a comparable total. Common aliases such as `ea` and `each` normalize to the same unit. Quote carry, taxes and additional scope must be resolved in the submitted base lines. For excluded or silent scope, a median plug is available when at least two current, arithmetically consistent peers quote the required quantity in the same currency. The plug is a planning amount. Use a firm incremental, delivered-scope quote for recovery economics.

## Vendor registry and evidence packet

Vendor discovery reads a registry the caller supplies. It never searches the open market and never generates a company. Every shortlisted entry needs a registry-level `source_url` and `retrieved_at`, plus a quoted claim for each requested capability and certification:

```json
{
  "category": "Medium-voltage dry-type transformer",
  "capabilities": ["5 MVA dry-type transformers", "UL listed"],
  "certifications": ["ISO 9001"],
  "location": "Texas, US",
  "registry": [{
    "legal_name": "Northline Power Systems",
    "location": "Dallas, Texas, US",
    "categories": ["Dry-type transformers"],
    "source_url": "https://example.com/vendors/northline",
    "retrieved_at": "2026-11-30",
    "capabilities": [{"value": "5 MVA dry-type transformers", "quote": "Dry-type transformer line rated from 500 kVA to 5 MVA.", "source_url": "https://example.com/vendors/northline", "retrieved_at": "2026-11-30"}]
  }]
}
```

An entry without a source or retrieval date, a missing capability, a quoted claim whose text does not contain the required terms, or a location mismatch is excluded with its reason. If more entries match than `max_candidates`, the omitted count is disclosed. If nothing matches, the result is `none_found` and states that no open-market search occurred. See [the discovery sample](../samples/vendor/discovery-request.json). The same object is the MCP tool argument for `discover_vendors` and the HTTP body for `POST /api/tools/discover-vendors`; `python examples/vendor_mcp_demo.py` runs both vendor tools over MCP.

Vendor pre-qualification reads an evidence packet. Each legal, license, insurance, safety, financial, litigation, certification and capacity record carries a `document`, optional `page` and a verbatim `quote`. Requirements name the licenses, insurance coverages and limits, maximum EMR/TRIR, minimum revenue or bonding, required certifications and capacity. Missing evidence returns `needs_data`; an expired certificate returns `fail`; an unexplained disclosure returns `flag`. When a packet carries several records for the same license, coverage or certificate, a valid record is accepted even if an expired duplicate appears first. A named buyer still approves or rejects the vendor. See [the packet sample](../samples/vendor/prequalification-request.json); over HTTP, `POST` the same object to `/api/tools/prequalify-vendor`.

## Post-handoff stages

For a completion milestone with parallel or dependent work, supply `milestone.post_handoff_stages` instead of `install_test_weeks`:

```json
{
  "name": "Energization",
  "post_handoff_stages": [
    {"id": "rigging", "duration": {"value": 2, "source": "Schedule rev C, activity 11"}},
    {"id": "wiring", "duration": {"value": 3, "source": "Schedule rev C, activity 12"}},
    {"id": "testing", "depends_on": ["rigging", "wiring"], "duration": {"value": 1, "source": "Schedule rev C, activity 13"}}
  ]
}
```

Each required activity starts after its predecessors. In this example wiring and testing drive completion four weeks after handoff. Rigging has one week of float. The stage path models finish-to-start dependencies after handoff. Pre-handoff equipment timing and remediation stay with their supplied PO lines.

A milestone can also supply a sourced `required_handoff_week` as `{"value": 84, "source": "Master schedule, milestone E-04"}`. The buyer brief respects the stricter of that deadline and any explicit recovery target. A dated baseline with slack and no open conditions supports keeping the existing orders. Add `baseline_conditions` to a PO line when a readiness date depends on a stated approval or delivery condition.

## Reading a recovery brief

An evaluated requirement only covers its own clause. When a line states a supported rating and a separate obligation, any unevaluated obligation is cited separately and holds the substitution for review. The buyer's follow-up names the quoted requirement and its page.

`headline` and `schedule_answer` summarize the dated schedule path. `baseline_plan` gives separate results for the hard handoff deadline and requested improvement. `substitute_plan` and `substitute_headline` describe substitution alone, including evidence holds. `answer` and `milestone` summarize the best schedule plan (substitution, expedite, combined, or baseline); `substitute_answer` and `substitute_recovery_weeks` preserve the substitution-only view. The legacy `ranking` still describes the baseline PO lines.

`best_schedule_plan` can be a conditional path or the closest dated option when every current offer falls short. Its line actions and schedule follow-up apply to that plan. Each action has its own deadline and recovery margin. Resolve a documented condition before treating the same line’s late date as firm. The dated existing orders remain visible even when the alternate cannot be assessed.

`buyer_action`, `buyer_plan_id`, `recommendation` and `next_call` describe what the buyer should do. When the next buying step is to obtain a missing premium, `next_call` asks the relevant supplier for a priced quote. Open substitution evidence that can change the schedule, such as an unconfirmed rigging route, takes priority. Missing dimensions that the buyer's specification does not require are recorded as release checks, not schedule holds. If prices need to be reconciled, the buyer follow-up goes to procurement. The schedule confirmation stays under `best_schedule_plan.next_call`.

A firm accelerate-and-spend plan can meet the schedule target and still be uneconomic. If every firm target-meeting option costs more than modeled exposure avoided even on its best dates, and the baseline does not miss a supplied hard deadline, the brief recommends keeping current orders at the quoted terms.
