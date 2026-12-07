# Pharos remediation status

This ledger covers the supplied Track 03 and local/hybrid checklists. **Verified** describes a scoped implementation and observed checks, not complete market coverage or production readiness. **Partial** means implementation or a regression exists but the original acceptance condition is not yet met. **Open** means no sufficient evidence of completion. **External** identifies required access, data, hardware, or independent review. Counts in historical reports are unchanged; regressions are not fresh blind scores.

## Current implementation scope

The original checklist still contains 314 tracked entries. The current user-directed scope excludes 11 unresolved acceptance entries requiring actual construction delivery records, outside domain-expert adjudication, or live Kaya Amber access. The active denominator is 303. The exclusions remain visible with their original status; they are not verified, and the original judging criteria and historical scores are unchanged.

The [Kaya Track 03 release brief](HACKATHON_RELEASE.md) separately identifies the narrow showcase deliverables and defers enterprise and broad-market work from this release. Local forecasting and baseline mechanics, synthetic and existing public-source fixture tests, local MCP interoperability, and the in-product human-review boundary remain in the retained repository scope. These do not substitute for observed delivery outcomes, independent expert approval, or live Amber integration.

## 1. Product discovery

1. Catalogue-independent discovery: **Verified, scoped**. Schneider and Generac public indexes; Rockwell exact product lookup. See [public catalogue](PUBLIC_CATALOGUE.md).
2. Previously unknown products: **Verified, scoped**. Official links lead to product records; model identifiers must be on exact product pages, not invented from slugs.
3. Category breadth: **Partial**. Transformers, drives, breakers, UPS, starters, stationary generators and [Multiquip dewatering pumps](MULTIQUIP_CATALOGUE.md) are covered by scoped sources; other construction and mechanical equipment is not.
4. Availability: **Verified as labeled claims or unknown** within the tested adapters. [Time-bound claim review](CATALOGUE_CLAIM_FRESHNESS.md) withholds stale or invalid listings; warehouse stock and delivery are not independently verified.
5. Freshness and revisions: **Partial**. [UTC retrieval and advertised expiry checks](CATALOGUE_CLAIM_FRESHNESS.md), source URLs, hashes and original byte capture; reviewed local document revisions where identified. General external revision discovery and expiry policy remain open.
6. Exact configuration: **Partial**. Exact model selection, variant tables, sourced Rockwell configuration and local comparative screening. Contractual configured order and accessory acceptance still needs review.
7. RV-1500-C: **Verified discrepancy**. Source impedance 6.2% is above 6.18125%; missing losses are separately stated. Frozen label/report unchanged.
8. Precision/recall: **Partial**. Reference-roster and multi-window scorer with stable roster matching. Market-wide or independent coverage is **External**.
9. Pricing: **Partial**. Source-listed exact-model prices carried with currency and retrieval time, otherwise unknown; never a binding offer.
10. Cross-manufacturer terminology: **Partial**. Category aliases and selected technical labels; general ontology and equivalent configuration mappings open.
11. Obsolete and superseded: **Verified, scoped**. US manufacturer lifecycle and explicitly labeled recommended replacement; no automatic equivalence.

## 2. Vendor discovery

1. Independent vendor discovery: **Verified, scoped**, UK Find a Tender and US USAspending public awards, both live-checked. No verified global sourcing or current availability.
2. Supplier/manufacturer directories: **Partial**, historical public contracting records are leads, not comprehensive directories. [Exact UK lot joins](VENDOR_UK_AWARD_SCOPE.md) no longer inherit unverifiable tender scope.
3. Websites and claims: **Open** for independent current vendor website and claim corroboration.
4. Freshness: **Partial** where date rules are enforced; refresh cadence and continuous revalidation open.
5. Capabilities, capacity, geography, certificates and risk ranking: **Partial**; no annotation-free ranking guarantee.
6. Identical scores: **Partial**, [citation quality and freshness rank eligible suppliers](VENDOR_EVIDENCE_RANKING.md) and true ties are surfaced; verified capacity differentiation remains open.
7. Availability versus capability: **Partial**; historical awards/capability do not establish current capacity or availability.
8. Geographic discovery: **Partial**, UK/US official awards and reported performance regions. [U.S. performance filters require compatible country and subdivision codes](VENDOR_US_PERFORMANCE_SCOPE.md). [Contradictory U.S. award rows](VENDOR_US_AWARD_CONSISTENCY.md) are withheld before location filtering. These are not worldwide distribution, recipient facilities or office locations.
9. Company identity: **Partial**, recognized publisher identifiers group [in-window aliases](VENDOR_AWARD_IDENTITY.md); independent entity, subsidiary, and cross-publisher reconciliation remain open.
10. Contact discovery: **Partial**, [official Multiquip department contact channels](VENDOR_CONTACT_CHANNELS.md) observed with exact public quotes; no delivery, response, broader directory, or current reachability claim.
11. Diversity and concentration: **Partial**, [award-by-identifier counts](VENDOR_AWARD_IDENTITY.md) within each returned window are not spend, ownership, portfolio, or market diversity.

## 3. Vendor prequalification

1. Original documents: **Partial** for exact quote/page checks against supplied source bytes, with explicit incomplete checks; acquiring authentic originals remains separate.
2. Fabricated evidence: **Partial**; [readable same-number credential conflicts](VENDOR_CREDENTIAL_CONFLICTS.md) hold a pass, even with a validated detached signature. Quotation matching is not independent authenticity.
3. Certificate registry verification: **External** for authenticated industry registries.
4. Official licenses: **External**, varies by authority and jurisdiction.
5. Insurance binding: **External**, insurer confirmation needed.
6. Financial statement authenticity: **External**, no unsupported authenticity claims.
7. Litigation lookup: **External**, verified authoritative jurisdiction access and appropriate interpretation needed.
8. Sanctions: **Verified, scoped** for exact UK Sanctions List/OFSI checking, not global clearance, fuzzy identity resolution or a legal conclusion.
9. Safety freshness: **Partial**, policy and authoritative data availability are distinct.
10. Evidence hashes: **Partial** for verified source-byte checks; source hashes do not authenticate the issuer.
11. Digital signatures: **Partial**, offline detached Ed25519 signature checks against operator-provisioned keys. Embedded PDF signatures, authoritative issuer vetting, revocation and timestamps are not verified.
12. Jurisdiction rules: **Open**, tailored legal requirements require review.
13. Screening versus qualification: **Partial**; [exact legal-registration document binding](VENDOR_LEGAL_REGISTRATION.md) holds mixed or mismatched identity records; screening does not replace issuer verification or approval.

## 4. Specification and submittal compliance

1. Layout and semantic extraction: **Partial**, [native model-bound product dimensions](NATIVE_PRODUCT_DIMENSIONS.md) now recover three exact cited axes on pinned Eaton pages; general layouts and semantics remain open.
2. Engineering field breadth: **Open** outside the supported deterministic field set.
3. Unseen categories: **External**, independently sourced and labeled holdout.
4. Paraphrases, abbreviations and terminology: **Partial**, regression cases are not broad evaluation.
5. Arbitrary manufacturer layouts: **External** evaluation still needed.
6. Scans and OCR: **Partial**; real upright and rotated scans were tested for local review only. OCR-derived evidence stays nonauthoritative.
7. Hosted OCR: **Partial**, self-hosted Compose image includes English OCR and exposes rotation/process flags; the serverless demo does not. Hosted production rollout remains external.
8. Drawings and diagrams: **Open**.
9. Handwritten notes: **Open**, no affirmative support claim.
10. Nested and multipage tables: **Partial**, [headerless continued PDF rows hold the affected field](PDF_TABLE_CONTINUATION_REVIEW.md) rather than choosing a model or unit without support; broad natural layouts are unverified.
11. Footnotes: **Partial**, [explicitly marked buyer notes](SPEC_FOOTNOTE_COVERAGE.md) trigger a cited review hold across submittal, alternatives and recovery; deep semantic/cross-document resolution remains open.
12. Cross-document standards: **Partial**, [explicit buyer references](SPEC_REFERENCE_COVERAGE.md) hold the decision until a reviewer verifies the material; no standard retrieval or interpretation.
13. Exact standards editions: **Partial**, report only explicit printed edition years/revisions or flag absence; no edition-equivalence assumptions.
14. Extraction coverage: **Partial**; [Unselected guide voltages](GUIDE_VOLTAGE_SELECTION.md) and a [blank guide main-bus rating beside a separate DC control bus](GUIDE_BUS_CURRENT.md) are cited and held rather than treated as issued project requirements. [Unselected system-frequency requirements](GUIDE_FREQUENCY_SELECTION.md) also cannot borrow auxiliary frequency. Other unsupported and unevaluated evidence remains reviewable.
15. Tolerances: **Partial**, [contradictory buyer impedance bands](IMPEDANCE_TOLERANCE_CONFLICT.md) hold comparison instead of choosing the first; general contractual interpretation not established.
16. Units/locales: **Partial**, [mixed-axis units convert independently](DIMENSION_UNIT_COVERAGE.md) and ambiguous, negative or compound input holds review; general locale and drawing formats remain open.
17. Conflicting evidence: **Partial**; [explicit printed revision conflicts](DOCUMENT_REVISION_COVERAGE.md) hold comparison and recovery without guessing the authoritative version; arbitrary evidence conflicts remain open.
18. Partial compliance: **Partial**; unresolved requirements and [explicit same-line provisional supplier claims](PROVISIONAL_SUPPLIER_RATINGS.md) remain not cleared.
19. Qualified engineering adjudication: **External**. *Out of current scope.*
20. Multilingual support: **External** corpus and validation.

## 5. Schedule and delivery risk

1. Richer networks: **Partial**, implemented offline dependency-network slice; integration and external review remain.
2. Primavera P6 and Microsoft Project: **Partial** fail-closed Primavera P6 XER and Microsoft Project XML subsets with reviewed calendar; no native MPP, application round-trip or parity claim.
3. Crew/equipment capacity: **Partial**, sourced overload intervals and a separate bounded, capacity-aware resource-leveling heuristic. It is not a global optimum, split-task or multi-calendar planner.
4. Shared manufacturing/logistics dependencies: **Partial**, explicit shared events/dependencies only.
5. Continuous supplier commitment monitoring: **Partial**, [reviewed atomic batches and historical snapshots](COMMITMENT_CONTINUITY.md), plus [same-source qualifications retained](PROCUREMENT_COMMITMENTS.md). Automatic monitoring is not wired.
6. Automatic schedule synchronization: **Partial**, read-only [P6 XER](SCHEDULE_REVISION.md) and [Project XML](PROJECT_XML_REVISION.md) revision diffs hold unresolved mappings; no live synchronization or automatic edits.
7. Holidays, shutdowns and work calendars: **Verified, scoped**. [HTTP and CLI project-calendar tests](PUBLIC_PROJECT_CALENDAR.md) cover a custom recurring workweek, holiday and shutdown dates taking precedence, both blackout edges, and a dependent handoff; see [exclusive boundaries](SCHEDULE_CALENDAR_BOUNDARIES.md). One-off reopening, shift calendars and enterprise parity are not verified.
8. Correlated risk: **Partial**, shared events are not independently calibrated distributions.
9. Split shipments and staged installs: **Partial**, [explicitly allocated, sourced quantities and staged readiness](SHIPMENT_STAGING.md) tested through local CLI; extraction, unit conversions, supplier verification and enterprise integration remain open.
10. Transportation disruptions: **Partial**, require sourced inputs; external live feeds open.
11. Interacting substitutions/expedites: **Partial**, modeled cases not a broad validation.
12. Thousands of PO lines: **Verified, scoped**: [4,000 synthetic PO lines](SCHEDULE_SCALE.md), 16,202 activities and 24,100 dependencies evaluated against an independent constructed oracle. Production and real-project workload validation remain open.
13. Planner validation: **External**. *Out of current scope.*
14. Contract delay structures: **Partial**, [scoped tiered/capped and named-milestone terms](CONTRACT_EXPOSURE_BOUNDS.md) with independent boundary tests; shared caps, stacking, and expert validation remain open.
15. Probabilistic critical path: **Partial**, weighted joint-case p50/p90 and path criticality; no calibrated Monte Carlo claim.

## 6. Lead-time prediction

1. Empirical forecasting: **Partial**, historical/Evidence-based offline estimator only.
2. Actual electrical equipment deliveries: **External**. *Out of current scope.*
3. Relevant target-industry data rather than USAID proxy: **External**. *Out of current scope.*
4. Supplier quote/historical median comparison: **Partial**, comparison harness; no demonstrated superiority on target data.
5. Comparable orders: **Partial**, explicit family/location/supplier filters.
6. Market drift/correlated errors: **Partial**, chronological observed error cohorts; structural change and correlated-error calibration are not validated.
7. Interval coverage: **Partial**, [historical as-of supplier/region residuals](FORECAST_INTERVAL_VALIDATION.md) prevent tested window truncation and supplier-sample bias; no target-domain calibration claim.
8. Sparse data: **Verified, scoped**. The [public-API quote-only fallback](SPARSE_ARRIVAL_FALLBACK.md) preserves a sourced conditional range when comparable history is insufficient, with no unsupported forecast bound; the historical endpoint abstains rather than borrowing unrelated histories. Synthetic verification does not establish target-domain accuracy.
9. Supplier delivery history: **Partial** when documented history supplied.
10. Seasonality: **Partial**, [retrospective matched-quarter diagnostics](FORECAST_QUARTER_DIAGNOSTICS.md) abstain on sparse and unresolved cohorts; no seasonal forecasting or sector-accuracy claim.
11. Verified plant capacity: **External**.
12. Drift monitoring: **Partial**, [descriptive backtest error and coverage changes](FORECAST_DRIFT.md) with same-row baselines; production alerting remains open.
13. Production/approval/transit/install decomposition: **Partial**, no complete empirical calibration.
14. Independently validated error and baselines: **External**. *Out of current scope.* [Synthetic replay scale](FORECAST_REPLAY_SCALE.md) verifies matching output, not accuracy on independent delivery records.

## 7. Bid leveling and commercial analysis

1. Arbitrary supplier PDFs: **Partial**, scoped extraction; unsupported conditions need review.
2. Complex commercial terms: **Partial** deterministic coverage and tests only.
3. Cash flows and staged payments: **Partial**, sourced dated share/amount arithmetic and [ambiguous duplicate clauses held](BID_CASH_FLOW_UNCERTAINTY.md); cash status and arbitrary natural offers are unverified.
4. Tax assumptions: **Partial** if supplied and sourced; no independent jurisdiction calculation.
5. Dated sourced FX: **Partial**, [strict publication dates and source digests](BID_FX_FRESHNESS.md), with [exact one-step rounding](BID_FX_PRECISION.md) for planning estimates; live ECB fetch remains unverified.
6. Exclusions and attachments/footnotes: **Partial**, [explicit packet review](BID_PACKET_REVIEW.md) surfaces sourced qualifiers; [unmatched supplier scope rows](RECOVERY_UNMATCHED_SCOPE.md) are carried into recovery questions rather than silently priced or discarded. Broader annex handling remains open.
7. Volume discounts and options: **Partial**, sourced fixed-plus-variable and explicit all-units tiers with unit, extension and firm-term reconciliation; arbitrary/marginal packages remain open.
8. Unit/lump/mixed pricing: **Partial**, fixed plus variable is supported under explicit sourced assumptions, not arbitrary commercial forms.
9. Estimates vs executable offers: **Partial**, [explicit conditional quote excerpts](BID_QUOTED_CONDITIONS.md) cannot rank as firm or contribute planning plugs; a label still does not make a binding quote.
10. Lifecycle costs: **Partial**, compare documented common-usage cost inputs as planning values; no automatic award or independent cost validation.
11. Warranties and exclusions: **Partial**, distinguish supplier declarations from validated terms.
12. Quote validity and commercial uncertainty: **Partial**, test and expand.
13. Estimator adjudication: **External**. *Out of current scope.*
14. Dozens of complex bids: **Verified, scoped**, [48- and 50-bid synthetic structured workloads](BID_LEVEL_SCALE.md) passed independent checks; natural commercial packets and production performance remain open.

## 8. Recovery decision engine

1. Clarification failure: **Verified in preserved-case regression**; missing on-site commitments now prompt for a date or documented lead time and trigger. Historical blind results were not changed.
2. Optimization of complex alternatives: **Partial**, deterministic evaluated plans.
3. Contract cost structures: **Partial**, explicit labeled types; [conflicting delay terms](DELAY_TERM_PROVENANCE.md) withhold financial exposure without erasing schedule fit; unsupported contracts abstain.
4. Sourced cost ranges: **Partial**, [exact low/high scenarios](RECOVERY_COST_RANGE.md) for a narrow sourced standalone expedite case; no firm price, improved ranking or general uncertain optimization.
5. Procurement manager evaluation: **External**. *Out of current scope.*
6. Cost/time/compliance/risk: **Partial**, tradeoff boundaries and unverified outcomes.
7. Long-running workflows: **Partial**, local sourced PO commitment revision ledger, explicit supplier reply comparison and durable local checkpoint primitive. Hosted/event orchestration remains open.
8. Supplier replies: **Partial**, exact quote/line-linked replacement or withdrawal with source-line and byte-hash evidence. Broader prose recognition, sender authentication, and automatic mailbox intake remain open.
9. Event-triggered reassessment: **Partial**, commits to the local ledger trigger immediate recalculation; no external event subscription.
10. Explanation support: **Partial**, evidence-linked focused tests; broader validation open.
11. Real recovery outcomes: **External**.

## 9. Evidence and trustworthiness

1. Coverage vs calibrated reliability: **Verified, scoped**. All 14 MCP smoke responses expose a heuristic label and an explicitly null decision-confidence field; neither is an independent reliability estimate.
2. Observed-outcome calibration: **External**.
3. Semantic citation support: **Partial**, exact quotes and scoped matching; expert evaluation open.
4. Source authenticity grades: **Partial** for inspected manufacturer/public records; not issuer signatures.
5. Caller vs independently sourced facts: **Verified, scoped** for common document evidence: caller assertions carry a separate provenance label and are not flagged as verified document quotes. Vendor evidence and external authority use distinct checks.
6. Expiry and revalidation: **Partial**. [Catalogue observations](CATALOGUE_CLAIM_FRESHNESS.md), [dated FX](BID_FX_FRESHNESS.md), and [corporate contact observations](VENDOR_CONTACT_CHANNELS.md) have bounded freshness checks. A suite-wide policy, live revalidation and third-party confirmation remain open.
7. All-tool citations audit: **Partial**, [exact source-claim smoke audit](MCP_SOURCE_CLAIM_AUDIT.md) checks 17 claim bindings across seven applicable tool fixtures, including four independently parsed bundled buyer excerpts, and explains seven unavailable paths; semantic generalization and remaining fixtures are open.
8. Conflicts: **Partial**, [native thresholds](NATIVE_LOGISTICS_THRESHOLDS.md) and [logistics claims](LOGISTICS_CONSTRAINT_PROVENANCE.md) withhold physical clearance, and [exact mass boundaries](NATIVE_LIFT_PRECISION.md) avoid clearance based on rounded display figures; [component and gross reconciliation](NATIVE_LIFT_RECONCILIATION.md) rejects conflicting loads without rounding exact sums into false conflicts; [conflicting controlling schedule inputs](SCHEDULE_INPUT_PROVENANCE.md) withhold recovery. Suite-wide tests remain open.
9. Hallucination audit: **Open** suite-wide independent verification.
10. Forged/adversarial inputs: **Partial**, test local defensive handling; independent assessment open.
11. Source authority: **Partial**, explicit source kinds do not establish universal rank.
12. Missing evidence and abstention: **Partial**, suite-wide test matrix open.
13. OCR uncertainty: **Partial**, evidence and OCR leads separated.
14. Uncertainty propagation: **Open** exhaustive handoff coverage.
15. Provenance graph: **Partial**, [typed recovery lineage](RECOVERY_PROVENANCE.md) links declared evidence and option/quote references, preserving uncited and unresolved nodes; no inferred semantic support or suite-wide graph.

## 10. MCP and Amber

1. Authenticated remote MCP: **Partial**, local/server implementation distinct from public deployment.
2. Independent external agent: **Verified, scoped**. A standalone policy agent used local MCP and dynamically stopped or handed off based on evidence and availability. No Amber or production supply verification.
3. Real Kaya Amber: **External**, live access and verification needed. *Out of current scope.*
4. Multi-specialist workflows: **Partial** existing/replayed paths not exhaustive.
5. Malformed and missing handoffs: **Partial**, separate agent tests hold on mismatched evidence/model or malformed options; full specialist matrix is open.
6. Handoff contracts: **Partial**, [authenticated MCP replay matrix](MCP_HANDOFF_MATRIX.md) covers selected scheduling, quotes/recovery, and supplier qualification paths and failure cases; full matrix remains open.
7. Simultaneous sessions: **Partial**, [measured local authenticated workload](LOCAL_MCP_WORKLOAD.md) ran 936 mixed tool calls across up to eight clients with no observed mismatch; production load and independent tenant isolation remain open.
8. Timeout/recovery: **Partial**, keyed recovery replay and [local snapshot recovery after process loss](SQLITE_OPERATIONS.md#local-restore-drill); broad interruption coverage and production failover remain open.
9. Protocol/tool versioning: **Partial** baseline schemas, compatibility policy open.
10. Tool selection and routing: **Partial**, evidence-driven local policy demo. Unfamiliar-task and real agent routing validation remain external.
11. Idempotency: **Partial**. Keyed MCP recovery briefs replay the originally committed result after a lost response, with one write across concurrent retries, tenant/case scoping, and rollback if the receipt cannot be persisted. The same recovery mechanism is available to [authenticated private HTTP](PRIVATE_HTTP_RECOVERY_RETRIES.md). Other stateful actions are not covered. See [private deployment](PRIVATE_DEPLOYMENT.md#retrying-a-recovery-brief).
12. Independent clients: **Verified, scoped** local raw JSON-RPC and SDK clients exercised authenticated MCP; public Amber and deployment remain external.
13. Negotiated authentication: **Open** for OAuth/discovery and issuer integration.
14. Actionable errors: **Partial** across added paths, contract-wide audit open.

## 11. Private deployment

1. Cloud/local accuracy parity: **External** comparative run.
2. Broader local-PDF benchmark: **Partial** two real local runs on a small synthetic fixture; representative documents and independent outcomes remain external.
3. Network-disabled model-assisted run: **Partial**, standalone provisioned CPU model ran in a network namespace with no external route; full isolated Pharos HTTP workflow remains unverified.
4. Reproducible offline artifacts: **Partial**, two prior clean no-index installs and a [target wheel/dependency preflight](OFFLINE_WHEEL_PREFLIGHT.md). Cross-platform provisioning, model redistribution, and full air-gap deployment are not claimed.
5. Hardware profiling: **External** representative CPU/RAM/GPU access.
6. Concurrent workloads: **Partial**, [one synthetic local authenticated run](LOCAL_MCP_WORKLOAD.md) exercised up to eight clients; private production capacity and realistic workloads are unverified.
7. Private access: **Partial**, scoped HTTP/MCP tenant protections; full identity and browser flow open.
8. Secure offline updates: **Partial**, [read-only comparison of two explicitly trusted wheel bundles](OFFLINE_UPDATE_PREFLIGHT.md); no automated install, release signature validation or rollback claim.
9. Backup and restore: **Partial**, SQLite verification, not live restore drill.
10. Health/logs/metrics: **Partial**, [private SQLite readiness](PRIVATE_HTTP.md#local-health-and-readiness) distinguishes schema reads from liveness; operation-wide monitoring and SLO validation remain open.

## 12. Persistence and reliability

1. Hosted durable database: **External/Open**, provisioned target and migration.
2. Authorized uploaded history: **Partial** durable file deployment; ephemeral hosts not made durable by code.
3. Real uploads over restart: **Partial**, actual local MCP document uploads and authenticated restore of an isolated synthetic case; hosted verification open, no sample rehydration as persistence.
4. Durable revisions: **Partial**, local database and backup plus [review and parse generations](RECOVERY_REVIEW_GENERATIONS.md); historical briefs are not silently rewritten. Serverless persistence remains unverified.
5. Multi-instance consistency: **Partial**, [two authenticated MCP workers on one local SQLite file](MCP_SHARED_SQLITE.md) agreed on saved history, stale writes and retry receipts; shared production database and distributed tests remain external.
6. Concurrent updates: **Partial** local transaction tests; multi-host coordination open.
7. Disaster recovery: **Partial**, [local restore drill](SQLITE_OPERATIONS.md#local-restore-drill) plus [read-only backup diagnostics](SNAPSHOT_DIAGNOSTIC.md) distinguish age, hash and schema failures; off-host recovery remains open.
8. Long-running checkpoints: **Partial**, local transactional leases, checkpoint/retry, fenced reclaim and a runnable CLI for deterministic planning jobs; hosted worker wiring is open.
9. Network interruptions and resume: **Partial**, [local worker interruption drill](JOB_WORKER_INTERRUPTION.md) verifies planned-job checkpoint replay and finite retries; network and distributed workload validation remain open.
10. Failure injection: **Partial**, scoped local termination/rollback; DB outage and storage matrix open.
11. Availability SLO: **Partial**, [local authenticated readiness and restart measurement](MCP_READINESS_DRILL.md) only; no production objective or service uptime established.
12. Versioned migrations: **Partial**, SQLite handling, production migration review open.

## 13. Security and privacy

1. Enterprise authentication: **Partial**, opt-in private bearer verification, not full enterprise identity.
2. Case authorization: **Verified, scoped** HTTP private mode case/evidence isolation; demo is not private.
3. Tenant isolation: **Partial** local separate stores and tests; cross-instance isolation certification open.
4. Confidential bid protection: **Partial** isolation; managed key encryption not configured.
5. Upload limits and quotas: **Partial**, request caps, local private throttling and [authenticated MCP envelope admission](MCP_REQUEST_LIMITS.md); public edge and distributed quotas remain open.
6. Document processing isolation: **Partial**, opt-in process-level PDF CPU/memory/output/time caps and deterministic failure handling; network/filesystem sandbox and independent assessment remain open.
7. Resource exhaustion: **Partial**, [MCP request admission limits](MCP_REQUEST_LIMITS.md) and [aggregate parsed pages per case](case-page-budget.md) complement per-document limits; no production saturation or memory-bound claim.
8. Embedded instructions: **Partial**, defensive local-model verification; suite-wide adversarial evaluation open.
9. Secrets management/history: **Open** complete history and operational secret audit.
10. Vulnerability scanning: **Verified, scoped** runtime Python and npm dependency checks. No known advisories in the local runtime scans; development, image and secret scanning are separate.
11. Supply chain: **Partial**, commit-pinned actions, runtime advisory checks and [locked Python/npm inventories](RUNTIME_INVENTORY.md); signed attestations, model and image inventories and wider policy remain open.
12. Audit trail: **Partial**, [optional private API audit events](PRIVATE_AUDIT_LOG.md) persist minimal records with a [read-only pair-completeness check](PRIVATE_AUDIT_COMPLETENESS.md); no distributed audit, tamper protection, or automated retention.
13. Retention/deletion: **Partial**, private case delete requires a current preview and removes case documents/history atomically. Automatic retention and backup/exports erasure remain operational work.
14. Transport/storage encryption: **External** target TLS/at-rest validation.
15. Independent assessment: **External**, defensive code review is not that sign-off.
16. Browser headers/CORS/CSRF: **Partial**, API defensive headers; browser auth and full review open.
17. Evidence authorization: **Verified, scoped** in HTTP private mode, including [exact role, filename and revision selection](EVIDENCE_PAGE_IDENTITY.md) for case-bound source pages; retain coverage as providers are added.

## 14. Evaluation integrity

1. All 14 tools: **Open** fully independent suite; the [coverage audit](TOOL_EVALUATION_COVERAGE.md) explicitly reports just four labeled tools across retained runs and ten without labels.
2. Public scenarios: **Partial**, more scoped source demonstrations without broad accuracy claim.
3. Round 1 recorded failures: **Partial**, [archived-tree failure disposition](ROUND1_FAILURE_DISPOSITION.md) accounts for the misses but the input digest differs from both reports. Preserved results unchanged.
4. Round 2 known failure: **Verified, regression only**: 11 scenarios/66 labels passed in the retained case set, not a fresh blind score.
5. Sealed holdout: **Partial**, artifact sealing and exact-byte plus opt-in [normalized text/JSON overlap](HOLDOUT_NORMALIZED_OVERLAP.md) guards are implemented; fresh independent data and labels remain external. See [independent evaluation handoff](INDEPENDENT_EVALUATION.md).
6. AI-authored labels: **External**, human domain validation. *Out of current scope.*
7. External benchmark: **External**, independent authorship and evaluation.
8. Natural documents: **Partial**, scoped live and repository sources.
9. Requirement and branch coverage: **Partial**, [conditional-edge footprint](DECISION_BRANCH_FOOTPRINT.md) measured for four modules and six selected test files; comprehensive source-level coverage and requirement auditing remain open.
10. Mutation testing: **Partial**, [three selected arithmetic mutations](ARITHMETIC_MUTATION_SMOKE.md) were caught by a clean baseline test set; no broad mutation coverage score.
11. Calculation invariants: **Partial**, generated networks exercise delay monotonicity, weighted percentile ordering and probability bounds; other calculators need broader property coverage.
12. Fuzzing: **Open** comprehensive defensive coverage.
13. Negative/adversarial cases: **Partial**, expansion and independent review pending.
14. Per-tool accuracy: **Partial**, [per-tool retained label results and error dispositions](TOOL_EVALUATION_COVERAGE.md); full independent benchmarks remain open, not inferred from regression scores.
15. Final message item was truncated at “No systematic error”. **Partial**: `python eval/issue_taxonomy.py REPORT` now classifies observed mismatches by tool and syndrome without altering scores or assuming their causes. Root-cause adjudication and additional unseen scenarios remain open.

## Hybrid 1. Local model integration

1. Models stronger than Qwen2.5 0.5B: **Partial**, [publisher-pinned 3B](MINISTRAL_3B_CPU_SMOKE.md) and [7B CPU development runs](QWEN7B_CPU_SMOKE.md); wider model coverage and independent labels remain open.
2. 0.5B/3B/7B/8B/14B comparison: **Partial** CPU smokes for 360M, 0.5B, 3B and 7B on tiny synthetic fixtures, not a controlled cross-run ranking. 8B/14B remain untested.
3. Accuracy/latency/memory/cost model selection: **Partial**, [3B](MINISTRAL_3B_CPU_SMOKE.md) and [7B](QWEN7B_CPU_SMOKE.md) synthetic wall time and runtime peak RSS recorded; the 7B added a single review-only lead, not an authority or default change. Independent accuracy, energy and production costs remain unmeasured.
4. Document reasoning beyond review leads: **Partial**, source-verified extraction; authoritative approval remains deterministic.
5. Cross-specialist integration: **Open** evaluation and rollout.
6. Automatic routing by model/hardware: **Open**.
7. Interchangeable model configuration: **Partial**, configured local endpoint and model; runtime matrix needed.
8. Quantization comparison: **External**.
9. Commercial and redistribution licenses: **Partial**, official publisher terms checked for evaluated local artifacts; redistribution and other configurations require their own review.

## Hybrid 2. Architecture

1. Semantic extraction: **Partial**, strict verification and no unsupported decision overrides.
2. Selective fallback on weak extraction: **Partial**, test scoped cases.
3. Deterministic default: **Verified, scoped** local baseline; no model needed for core tools.
4. Fallback policy: **Partial** ambiguity/unsupported input coverage.
5. Verify model values: **Partial**, [mixed-unit ambiguity in cited lines blocks optional review leads](MODEL_REVIEW_MIXED_UNITS.md); not comprehensive field semantics or independently measured model accuracy.
6. Deterministic arithmetic: **Partial** baseline preserved; suite-wide proof pending.
7. Prevent unverified overrides: **Partial**, model output is review-only in supported path.
8. Rule/model disagreements: **Partial**, expand formal comparison.
9. Human escalation: **Partial** explicit abstentions, workflow integration open.
10. Model unavailable: **Verified, scoped**. [Differential replay](MODEL_ENTRY_REPLAY.md) contains 79 injected provider connection errors on tested local review paths without changing deterministic outputs. It does not test an actual deployed outage.
11. Cache verification: **Partial** pinned local results only, multi-instance evidence open.

## Hybrid 3. Document understanding

1. Semantic field/entities: **Partial**, supported fields only.
2. Engineering synonyms: **Partial**, selected aliases and parser tests.
3. Obligations/exceptions/conditions: **Open** full evaluation.
4. Long documents and page-aware chunks: **Partial** bounded retrieval.
5. Cross-page evidence: **Open** validated reasoning.
6. Complex tables: **Partial**, existing deterministic layout plus scoped review.
7. Footnotes and exclusions: **Partial**, [explicit buyer footnotes](SPEC_FOOTNOTE_COVERAGE.md) and [quote-packet exclusions](BID_PACKET_REVIEW.md) receive bounded review flags; broader semantic extraction remains open.
8. Local OCR: **Partial** OCR and verified transcriptions; operational tests open.
9. Local drawings/diagrams: **External** model evaluation and licenses.
10. Handwriting: **Open** safe recognition/abstention evaluation.
11. Multilingual: **External** corpus.
12. Semantic revision comparison: **Open**.
13. Coverage gaps: **Partial** explicit unevaluated fields.
14. Mandatory/optional/conditional: **Partial**; [explicit provisional source wording](PROVISIONAL_SUPPLIER_RATINGS.md) holds numeric comparisons; tests and classification are not exhaustive.

## Hybrid 4. Specialist intelligence

- Product: semantic requirement matching **Open**; normalization **Partial**; retrieved catalogues **Partial**; no invented entities in implemented scoped tool **Verified, scoped**.
- Vendor: semantic capability ranking **Open**; format normalization **Partial**; independently sourced entities **Partial**; retrieval separated from private inference **Partial**.
- Prequalification: extracting directly from source docs **Partial**; financial/legal semantics **External**; authoritative verification and review **External**.
- Bid leveling: quotations/tables **Partial**; hidden exclusion recall **Open**; semantic scope normalization **Open**; deterministic totals **Partial**.
- Schedule: supplier message interpretation **Partial** for [recognized source-scope and condition holds](SUPPLIER_REPLY_SCOPE_HOLDS.md); general unstructured interpretation still open; conditional/committed dates **Partial**; dependencies need supporting evidence **Partial**; separate forecasting validation **Partial** and target dataset **External**.
- Recovery: grounded clarifications **Partial**; trade-off explanation verification **Open**; deterministic compliance gates **Partial**; human approval boundary **Partial**, deployment workflow open.

## Hybrid 5. Hallucination and evidence

1. Quote verification: **Partial** exact-source check.
2. Semantic relevance: **Partial** field/evidence constraints.
3. Page identity: **Partial** scoped page references.
4. Sourced products/vendors: **Partial** actual catalogue records only, broader provider tests open.
5. Unverified numbers: **Partial** blocked on scoped path, downstream audit open.
6. Confidence reliability: **External** observed outcomes.
7. Evidence-backed uncertainty language: **Partial**.
8. Abstention: **Partial** focused paths.
9. Embedded document instructions: **Partial** local defensive tests.
10. Strict schema: **Partial** model extraction contract, all consumers unaudited.
11. Provenance gate before downstream use: **Partial** review-only path.
12. Model audit trail: **Partial** telemetry; complete decision/version tracking open.

## Hybrid 6. Deployment

1. One-command installation: **Partial** Compose workflow, target run not verified.
2. Offline artifacts: **Partial**, deterministic runtime wheel bundle tested; larger model provisioning and redistribution still require separate license/runtime review.
3. Network-disabled inference: **Partial**, standalone inference verified without an external route; full network-isolated HTTP workflow was not exercised.
4. Availability/degradation: **Partial** bounded local path.
5. CPU/GPU/RAM: **External**.
6. Cold/warm latency: **External**.
7. Resource profiles: **Open** measured profiles.
8. Concurrent model capacity: **External** workload benchmark.
9. Version/checksum pinning: **Partial** configuration; all redistributable weights not pinned/verified.
10. Endpoint access and limits: **Partial** local network restrictions.
11. Hosted-large-model architecture: **Open** evaluated deployment options.
12. Download/init failures: **Partial**, more real runtime diagnostics needed.

## Hybrid 7. Cost and performance

1. No API fees versus operating cost: **Partial**, separated in reporting, not zero total cost.
2. Energy per request: **External** hardware measurement.
3. Hardware amortization: **External** assumptions and costs.
4. Selective inference: **Partial** policy and cache.
5. Median/p95/p99: **Partial** local median and p95 from small inference smokes; reliable p99 and broader hardware measurement are external.
6. Token throughput: **Partial**, [stage profiler](HYBRID_STAGE_PROFILE.md) and [3B](MINISTRAL_3B_CPU_SMOKE.md) and [7B](QWEN7B_CPU_SMOKE.md) smokes report wall time and model tokens on tiny synthetic cases; server CPU and representative throughput remain unmeasured.
7. RAM/VRAM: **Partial** local CPU peak RSS observed on a few bounded configurations; wider CPU/GPU measurement is external.
8. Cost/accuracy tradeoff: **External**.
9. End-to-end latency: **External** workload benchmark.
10. Fallback frequency: **Partial**, scoped replay/cache instrumentation; representative frequency remains unmeasured.
11. Cost accounting: **Partial** explicit fields, measured compute still open.
12. Accuracy and latency thresholds: **External** baseline and agreed targets.

## Hybrid 8. Ablations and evaluation

1. Representative local docs: **External** broader sample.
2. Deterministic/model-only/hybrid comparison: **Partial**, measured local arms on small synthetic fixtures. This is not an independent benchmark or a model ranking.
3. Incremental gains by model: **Partial**, [7B hybrid 2/3 versus deterministic 1/3](QWEN7B_CPU_SMOKE.md) on three synthetic positives, with the added value only a review lead; domain holdout remains external.
4. Identical model inputs: **Partial**, 3B and 7B ran the same five-file synthetic fixture and pre-V35 evaluator snapshot; full candidate matrix remains open.
5. Sealed fresh data: **External**.
6. Applicable tools: **Open** full matrix.
7. Field precision/recall: **Partial** metrics instrumentation; external evidence pending.
8. Critical false approvals: **Open** full holdout measurement.
9. Fabrication: **Open** comparative rate.
10. Abstentions: **Partial** counted normal paths; true error rates unverified.
11. Resource tradeoff: **External** larger runs.
12. Quantization: **External**.
13. Expert labels: **External**. *Out of current scope.*
14. Explanation factual consistency: **Open** separate evaluation.
15. Out-of-distribution docs: **External** unseen sample.
16. Cloud versus local: **External** nonconfidential baseline and evaluated deployment.
17. Existing deterministic safeguards: **Partial** current tests; confirm integrated branch.

## Hybrid 9. MCP and Amber

1. MCP exposure of verified model capability: **Partial**, applicable existing pipeline only.
2. Model-use metadata: **Partial** telemetry and stable contracts.
3. Structured model errors: **Partial** local paths and safe degradation.
4. End-to-end multi-specialist handoffs: **Open** evaluated model-assisted paths.
5. Stable schemas: **Partial** scoped schema validation.
6. Confidence terminology: **Partial**, not calibrated decision reliability.
7. External MCP timing: **External** live client/model workload.
8. Amber orchestration: **External** access and demo. *Out of current scope.*

## Hybrid 10. Stress test matrix

- Unseen manufacturer samples, unfamiliar terms, unsupported categories, complex requirements: **External/Open** comprehensive holdout.
- Scans and rotated PDFs, multipage tables, hidden exclusions: **Partial** focused repository fixtures, broader verification open.
- Conflicting values and revisions, misleading genuine quotes, fabricated sources/models/vendors: **Partial** local safeguards, general rate unverified.
- Embedded instructions, long inputs, missing and ambiguous facts: **Partial** bounded defensive tests and abstention.
- Malformed responses, invalid JSON and hallucinated calculation values: **Partial** strict extraction tests with arithmetic kept outside model; [review-only range guard](MODEL_REVIEW_RANGE_GUARD.md) rejects an endpoint presented as a scalar. [Injected and live negative controls](../eval/range_negative/RANGE_NEGATIVE_DEVELOPMENT_CHECK.md) separate verifier rejection from model abstention.
- Unavailable endpoint, timeouts and OOM: **Partial** failure handling; actual OOM tests open.
- Concurrent requests, complete disconnection and cold start: **Partial**, standalone offline inference proved on a provisioned artifact; full HTTP isolation and deployment-load/cold-start results remain external.
- Repeated consistency, deterministic-vs-model disagreement, incorrect confidence, human escalation: **Partial** focused tests; full comparative run open.

## Hybrid 11. Final acceptance

1. Deterministic fallback without LLM: **Verified, scoped**; retain tests in integrated CI.
2. Strong model selection: **Partial**, [3B](MINISTRAL_3B_CPU_SMOKE.md) and [7B](QWEN7B_CPU_SMOKE.md) local smokes are not a reliable ranking or selection; no default change.
3. Measured hybrid improvement: **Partial**, [one additional source-matched review lead for 7B](QWEN7B_CPU_SMOKE.md) on synthetic fixtures; no authority change or domain validation.
4. Selective inference: **Partial** focused policy.
5. Zero third-party model API fees offline: **Partial** local route prevents third-party forwarding; end-to-end offline run still needed.
6. Actual compute costs: **External**.
7. Verify or label material facts: **Partial** scoped model path.
8. No unverified model facts in engineering calculations: **Verified, scoped**. [Differential replay](MODEL_ENTRY_REPLAY.md) compares authoritative projections across 45 local API, MCP and core entry/branch cases and checks a model-assisted handoff. Verified leads remain review-only; wider deployments and inputs are not assessed.
9. Zero fabricated entities on final evaluation: **External** blind evaluation.
10. Zero critical false approvals on final evaluation: **External**.
11. Agreed accuracy threshold on fresh independent holdout: **External**, no threshold/result assumed.
12. Preserve deterministic safeguards: **Partial** pending integrated CI and full evaluation.
13. Final input truncated at “Every applicable MCP”; full model-assisted MCP acceptance remains **Open**.
