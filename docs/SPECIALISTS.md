# Pharos specialist jobs

Pharos gives Amber seven specialist jobs through 21 default MCP tools: compliance, discovery, site impact, delivery risk, commercial, vendor prequalification and the decision brief. Every tool returns structured JSON with an answer, a confidence, its citations and the items a person must check. One engine serves MCP, the REST API and the web workbench.

The registry counts below were measured at this commit by listing every tool in each configuration from the [registry exporter](../scripts/export_tool_registry.py). The generated names and counts match [TOOL_REGISTRY.json](TOOL_REGISTRY.json). Each tool returns structured JSON with review information.

| Exported profile | Tools registered |
| --- | ---: |
| Default stdio | 21 |
| Standard HTTP | 25 |
| Authenticated HTTP baseline | 18 |
| Extended stdio | 25 |
| Default stdio with native media | 22 |
| Extended stdio with native media | 26 |
| Authenticated HTTP baseline with native media | 19 |
| Authenticated HTTP specialists | 24 |
| Authenticated HTTP specialists with native media | 25 |

Measured at this commit in [pharos.api](../pharos/api.py) and [schemas/](../schemas/), there are 63 top-level `APIRoute` registrations, including 60 under `/api` across 53 unique paths. The included router adds 7 more `/api` registrations on distinct paths. Across both levels there are 70 registrations overall and 67 under `/api` across 60 unique paths. OpenAPI publishes 62 path-method pairs across those 60 API paths. The repository contains 33 matching `schemas/*.schema.json` files.

## Shared contract

Successful procurement and planning outputs use the shared review envelope; media has an explicitly review-only variant:

| Field | Meaning |
|---|---|
| `confidence` | Completeness of the evidence behind this calculation, from 0 to 1. It is **not** a probability that a supplier delivers or that a project succeeds. |
| `confidence_basis` | The exact denominator or rule used for that score. |
| `needs_human` | Named items a buyer, vendor or engineer must resolve before relying on the result. `level_recovery_quote` uses a boolean with the details in `issues`. |
| `limitations` | Scope note: what the tool leaves to a person. Always present. |

Every document value also carries document, revision, page and a verbatim quote checked against the page. A page that cannot be read is `could_not_read`, never `not_stated`. A missing value becomes a question, never a guess. No tool approves engineering, awards a contract, verifies a signature, or invents a vendor, product, model, price or date.

**Models, cost and runtime.** The default path is deterministic: zero model calls and **$0 model API fees**. Optional local-model proposals are used only to suggest evidence for human review, and every proposed quote must verify verbatim. Each response reports `meta.latency_ms`, `meta.model_calls`, `meta.models_used`, `meta.tokens`, `meta.cost_usd` and `meta.guardrail_log` for that call. In the archived bundled-package timing, wall time was **15.6 ms median / 23.8 ms p95** across 20 fresh cases on the benchmark laptop, excluding MCP transport. The 50-page public-spec probe took about 4.1 s. Local compute is not priced as an API fee.

## Confidence and handoff contract

Every tool result in every profile (default stdio, HTTP, authenticated HTTP, the opt-in specialist profile) and every matching `/api/tools/*` route exposes the same two things at top level: `confidence` and `review`. The contract is checked by `tests/test_confidence_handoff_contract.py`, which enumerates the tools from the live server for all nine exported profiles (18 to 26 tools each as measured at this commit, with 26 distinct tools overall), calls each with a valid fixture, a thin input and an empty input, and fails if the envelope is missing.

| Field | Meaning |
|---|---|
| `confidence` | A number from 0 to 1 (evidence completeness, not a probability), or null with a non-empty `confidence_basis`. Existing per-tool scores are reused unchanged. |
| `review.required` | True when the tool abstains or holds, has missing, unreadable or conflicting evidence, uses caller-stated inputs without a source, reports an error or unavailable source, has open `needs_human` items, or reports confidence below 0.7. |
| `review.reason`, `review.owner`, `review.triggers`, `review.next_call` | Why a person must decide, the routing role for the tool, machine-readable trigger codes, and the tool's own `next_call` when it names one. |

`review` is derived when the result is serialized from the result's own fields (status, verdict counts, award decision, `needs_human`, `buyer_action`, confidence), so it cannot drift from the content. A score of 0.9 or more is never reported while a hard trigger (hold, abstention, missing, unreadable, conflicting or unsourced evidence, unavailable source, error) is open: the reported score is capped at 0.89 and `confidence_basis` says so. The audit run of the existing suite showed this cap firing for `level_recovery_quote` (unmatched supplier scope at 1.0), `prequalify_vendor` (a criterion lacking data at 0.909) and `link_procurement_records` (an unlinked group at 0.972). `level_bids` awards with items awaiting sign-off are capped at 0.89 at the source, and its top-level score cannot exceed the award score.

Errors carry the same marker: MCP tool errors include `error.review` (default and HTTP) or `_meta["pharos/review"]` (authenticated), and `/api/tools/*` error bodies include a top-level `review`. Infrastructure responses outside `/api/tools/*` are unchanged. Output schemas in `schemas/` and `TOOL_REGISTRY.json` were regenerated.

## 1. Compliance review

### `check_submittal`

Answers, requirement by requirement: does this supplier submittal meet the buyer's specification?

- **Inputs:** a `spec` document and an `alternate` submittal, plus an optional `offered_model` when the submittal is a multi-model table.
- **Outputs:** each requirement as `complies`, `deviates`, `missing`, `unreadable`, `conflicting` or `needs_review`, with the buyer value and supplier value quoted from their pages. `missing` records which pages were searched for what; `unreadable` is kept separate.
- **Confidence:** shared requirements with a readable buyer value and a readable alternate value, divided by all evaluated requirements.
- **Handoff:** every non-`complies` item is named in `needs_human` with its basis. The result is a document comparison, not an engineering approval or a certified equivalent.
- **Refuses to:** fill a blank from a neighbouring table row, treat an unreadable page as "not stated", or call a deviation compliant.

### `compare_substitution`

Answers: what changed between the original equipment, the alternate and the specification?

- **Inputs:** `spec`, `original` and `alternate` documents.
- **Outputs:** a field-level matrix with `documented`, `not_stated`, `could_not_read` or `conflicting`; a list of documented differences; and supplier gaps.
- **Confidence:** documented alternate fields divided by all compared fields. This is coverage, not acceptance.
- **Handoff:** every supplier gap becomes a review item. A documented difference is a question for the engineer of record.
- **Refuses to:** compare fields the parser did not recognize, or convert a difference into an approval.

## 2. Discovery

### `find_alternatives`

Answers: which models in a library **the buyer supplies** could meet the specification?

- **Inputs:** a `spec` and library documents (PDF, TXT or CSV), or `library_dir` restricted to the supplied sample tree over HTTP.
- **Outputs:** candidates ranked `supported`, `needs_confirmation`, `falls_short`; requirement-by-requirement evidence; `none_supported` when nothing qualifies.
- **Confidence:** the weakest requirement evidence of the best supported candidate, scoped to the supplied library and evaluated fields.
- **Handoff:** each candidate gets a request for an exact-configuration submittal; open points are named.
- **Refuses to:** search the open market, invent a catalogue entry, or treat a listing as stock, an offer or a certified equivalent.

### `discover_vendors`

Answers: which vendors in a registry **the buyer supplies** have a sourced capability and location match?

- **Inputs:** category, required capabilities, required certifications, optional location, and a registry where every entry may carry a source URL, retrieval date and quoted claims.
- **Outputs:** shortlisted candidates with matched claims, missing requirements, score and per-candidate confidence; excluded entries with the exact reason; `none_found` when nothing qualifies.
- **Ranking:** match score 0.65 capability + 0.25 certifications + 0.10 location, only for requested dimensions. An entry must match **every** requested capability and certification before it is shortlisted, so a shortlisted entry normally scores 1.0. Ordering is newest registry retrieval date first, then legal name; omitted matches are disclosed when `max_candidates` truncates the list.
- **Quote check:** a claim value is not enough. The quoted sentence must itself contain the required terms; otherwise the entry is excluded as unsupported.
- **Confidence:** 0.6 base, +0.3 when certifications were requested and matched, +0.1 when location was requested and matched. The registry is buyer-supplied and is not independently verified.
- **Handoff:** contact each candidate to confirm availability, capacity, price, lead time and current certification.
- **Refuses to:** scrape the open market, generate a company, or shortlist an entry with no source URL or retrieval date.

## 3. Change impact

### `screen_consequences`

Answers: what does each documented change do to a specific project constraint?

- **Inputs:** documents plus optional project facts: `elevator_capacity_kg`, `slab_limit_kg_m2`, `door_width_mm`, `door_height_mm`, `ceiling_clearance_mm`, `cooling_capacity_kw`.
- **Outputs:** one finding per constraint, labelled `conclusive`, `cleared` (that one constraint only), `needs_engineer`, `not_stated` or `could_not_read`, with requirement and supplier evidence.
- **Confidence:** mean evidence score across findings; a finding at zero lacks a documented value on one side.
- **Handoff:** each open finding carries a precise follow-up. An impedance or reactance change returns a question for the engineer of record.
- **Refuses to:** issue an electrical clearance, an arc-flash number or a coordination study, or let one cleared constraint clear the substitution.

### `check_elevator_load`

Answers: does one lift clear its documented elevator payload limit?

- **Inputs:** section mass, elevator limit, and either all additional payload or a documented gross load, each with a source.
- **Outputs:** `within_weight_limit`, `exceeds_limit`, `needs_data` or `needs_review`, plus the gross load and sources.
- **Confidence:** 1.0 only when a complete gross load is supplied; 0.0 when the lift cannot be completed; 0.5 when the declared gross conflicts with the component masses.
- **Handoff:** an incomplete lift requests the missing payload; a conflict asks for reconciliation.
- **Refuses to:** clear a lift from section weight alone, add a documented gross to rigging twice, or assess route, floor or door constraints.

## 4. Delivery risk

### `assess_delivery_risk`

Answers: how many project weeks does a changed date really recover, across every PO line needed at one handoff?

- **Inputs:** PO lines with baseline readiness and optional proposed readiness, one post-handoff duration, and optional required-handoff or recovery-target weeks, all sourced.
- **Outputs:** baseline and proposed scenarios, joint handoff, milestone, controlling lines, float and margin per line, potential recovery, target status and the action deadline.
- **Confidence:** the fraction of supplied readiness records that are dated with no open conditions. It is not a forecast probability.
- **Handoff:** undated lines are listed first; open conditions become `resolve_condition`; negative margin becomes `seek_earlier_date`.
- **Refuses to:** claim a milestone when any required line is undated, or treat a schedule gain as authorization to switch.

### `estimate_arrival`

Answers: when does a quoted production interval land on site?

- **Inputs:** a sourced production minimum and maximum, transit weeks, and an approval or order week.
- **Outputs:** an on-site week range and weeks after the starting event. Five distinct usable delivered orders add an observed slip range. At least nine can add a median estimate and a nominal 90% one-sided prediction bound, with an order-statistic rank and individual sources. The coverage assumes independent, exchangeable orders.
- **Confidence:** 1.0 when every calendar input is sourced; 0.0 when the starting week is missing, while the relative interval remains valid.
- **Handoff:** a missing anchor asks for the approval or order week; too few comparables are stated, not padded.
- **Refuses to:** invent a start date, treat duplicate or conflicting observations as independent, or call a quote a committed delivery date.

### `assess_stage_path`

Answers: what is the sourced post-handoff critical path, and where is the float?

- **Inputs:** stages with sourced durations and dependencies.
- **Outputs:** total weeks after handoff, critical stage IDs, per-stage earliest and latest start/finish, float, and cycles or missing dependencies as errors.
- **Confidence:** 1.0 when the graph is complete and sourced; lower or `needs_data` when a stage is missing or a cycle is detected.
- **Handoff:** unsourced durations and unresolved dependencies are named.
- **Refuses to:** estimate a missing duration, invent a dependency, or turn a plan into a commitment.

## 5. Commercial leveling

### `level_bids`

Answers: which bid is comparable after scope, arithmetic and currency are leveled?

- **Inputs:** structured bids with itemized prices, stated totals, inclusions/exclusions, currency, validity and buyer scope requirements.
- **Outputs:** a scope matrix, re-added arithmetic, flags for excluded or missing scope, median planning plugs from comparable same-currency bids, and a comparable price order.
- **Confidence:** clean reviews divided by all reviews; an arithmetic or scope hold lowers it.
- **Handoff:** every hold is named; a bid with an unexplained total or unresolved scope stays out of the comparable list.
- **Refuses to:** treat a planning plug as a quote, compare different currencies without a disclosed basis, or silently repair a bid.

### `level_recovery_quote`

Answers: what does a recovery premium actually buy against the required delivered scope?

- **Inputs:** buyer scope requirements, quoted inclusions and exclusions, cited prices and timing, and an optional base price.
- **Outputs:** base price, incremental cost, currency, coverage, price sources, findings and issues.
- **Confidence:** scope coverage when the base premium is documented, otherwise 0.
- **Handoff:** uncovered items and missing prices are listed as issues for procurement.
- **Refuses to:** price an unknown add-on, compare currencies without a basis, or call a partial offer delivered scope.

### `preview_expedite`

Answers: what exactly does this expedite quote say, and can it be imported?

- **Inputs:** the vendor text, source label and intended PO line.
- **Outputs:** readiness week, premium, validity, conditions, exact source lines and a text hash; `ready_for_review` or `needs_data`.
- **Confidence:** required terms found divided by all required terms.
- **Handoff:** missing or ambiguous terms become specific questions; nothing is saved until a human confirms.
- **Refuses to:** save an unverified quote, infer a currency or validity date, or attach a quote to the wrong PO line.

## 6. Vendor pre-qualification

### `prequalify_vendor`

Answers: does this vendor's supplied evidence packet meet the buyer's pre-qualification criteria?

- **Inputs:** a packet with legal registration, licenses, insurance, safety, financial, litigation, certification and capacity records, each carrying document, optional page and verbatim quote; plus buyer requirements.
- **Outputs:** one criterion per requirement with `pass`, `flag`, `fail` or `needs_data`, evidence, finding and confidence; counts; packet hash; and an overall `pass`, `pass_with_flags`, `fail` or `needs_data`.
- **Status precedence:** any `fail` makes the packet `fail`; otherwise any `needs_data` makes it `needs_data`; otherwise any `flag` makes it `pass_with_flags`; only an all-pass packet is `pass`.
- **Duplicates:** if the packet contains several records for the same license, coverage or certificate, a valid record is accepted; an expired duplicate does not override it.
- **Confidence:** criteria with supplied evidence divided by all criteria. It is evidence completeness, not a probability of performance.
- **Handoff:** every flag, fail and missing item is named with its finding.
- **Refuses to:** treat a missing certificate as a pass, verify a signature or issuer database, compare different currencies without a basis, or award a contract.

## 7. Recovery decision

### `recovery_brief`

Answers: which recovery option should the buyer pursue for this target, and who should they call?

- **Inputs:** the project documents, an optional recovery target, and optional revised documents to update the same case.
- **Outputs:** compliance gate, options (substitute, expedite, combined) compared at the same milestone with sourced costs, PO lines ranked by effect, a target-aware recommendation, drafted vendor and engineer questions, and a version diff.
- **Confidence:** the minimum evidence score across assessed findings, also reduced by open compliance checks. Supplier delivery certainty comes from the dated range and open conditions, not this score.
- **Handoff:** open items, missing facts and every non-compliant requirement are named. `buyer_action` is `ask`, `keep`, `switch`, `expedite` or `switch_and_expedite`; none is an authorization to buy.
- **Refuses to:** recommend an option that fails the compliance gate, price an uncited cost, or present a rerun as a blind result.

## Cross-job handoffs

1. `check_submittal` finds a deviation → `screen_consequences` names the project constraint → `assess_delivery_risk` says whether the date moves.
2. `find_alternatives` or `discover_vendors` produces candidates → `check_submittal` verifies the chosen submittal → `prequalify_vendor` checks the company behind it.
3. `level_bids` or `level_recovery_quote` levels the commercial offer → `preview_expedite` captures the exact quote → `recovery_brief` compares options at one milestone.
4. `assess_stage_path` supplies the post-handoff path; `estimate_arrival` supplies the quoted window; both feed the same decision.

Every transition keeps the source, the confidence and the open questions. No tool silently upgrades another tool's evidence.

## Release-candidate planning and records

| Tool | Required evidence | The output is not |
| --- | --- | --- |
| `forecast_lead_time` | Dated supplied orders and observed outcomes, original source locators, and family/region. It withholds on sparse or duplicated evidence. | A supplier commitment or a market forecast validated on construction records. |
| `import_project_schedule` | Inline XER or XML, supplied reviewed calendar, and source locator. Returns a source-hashed whole-working-day network or holds. | Any-format or full-fidelity Primavera/MS Project ingestion. |
| `simulate_schedule_risk` | Typed dependencies, duration assumptions, scenario resources and any deadline source. | Calibrated construction risk or a committed date. |
| `link_procurement_records` | A declared project scope and source locators. Only exact tag, serial or qualified order-line anchors are used; conflicts are quarantined. | Identity verification or a writeback/merge. |

See the [Track 03 compliance map](TRACK03_COMPLIANCE.md) for
runtime evidence and gaps. The [optional jobsite media profile](NATIVE_JOB_SITE_MEDIA.md)
does not enrich a case silently and never establishes the identity of a worker.
