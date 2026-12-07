# Kaya Track 03 release candidate: requirement-to-evidence map

This checklist covers the [Track 03 statement and judging criteria](https://kaya-ai-grand-challenge.devpost.com/), the [rules](https://kaya-ai-grand-challenge.devpost.com/rules), and the [official schedule](https://kaya-ai-grand-challenge.devpost.com/details/dates). The eight specialist areas are a suggested suite, not eight separate mandatory tools. Pharos covers those areas with the scope below. “Verified” never means independently certified or approved for procurement.

| Requirement or capability | Implementation and reproducible evidence | Remaining boundary |
| --- | --- | --- |
| Callable MCP, independent specialists, structured input and output | `pharos/server.py`; `examples/mcp_verify.py` exercises the entire default registry from an external SDK client. `eval/kaya_rc_mcp.py` checks added positive and adversarial data-integrity cases; optional media profile is separate. | Actual Kaya Amber access/handshake unavailable; no claim of compatibility with every MCP implementation. |
| Sources for material answers; no built-in responses | Local document/page/row matching and quote audit in `pharos/mcp_source_claim_audit.py` and evidence-store tests; coverage ledger distinguishes mapped from unmapped tools. Schedule, forecast, and link adapters include caller-source locators and explicit provenance limits. | Content hashes and matching quotations do not prove document authenticity, semantic entailment for every claim, or issuer verification. No measured suite-wide hallucination rate. |
| Confidence and human review | Shared `ReviewedOutput`, explicit evidence semantics; human holds on conditions, missing source facts and conflicting alternatives. Estimates and simulated probabilities are not approvals. | Evidence score is not calibrated decision confidence. No formal reliability curve or false-approval estimate for industry use. |
| Clean handoffs and memory | Shared request/response schemas; Harbor replay, versioned SQLite case/revision, private restart/recovery tests; MCP adversarial checks. Schedule import returns a typed network, conditional media leads do not modify procurement facts. | No direct ERP/P6 sync, supplier inbox automation, autonomous purchasing, or proof of arbitrary orchestration. |
| Product discovery | Exact-model alternative comparison, explicit configuration/requirements review, opt-in public seeded catalogue acquisition, provenance/freshness probes, and frozen Round 1 candidates. | No reproducible whole-market recall, real-time stock/contract prices, comprehensive equivalents/discontinued-product detection, or authority for every claim. |
| Vendor discovery | Deterministic sourcing, public award leads where configured, registries, conservative category aliases and source-date contradictions; genuine MCP fixture calls. | Public past awards are leads, not availability or endorsement; coverage geography, capacity, corporate resolution and diversity are limited. |
| Vendor prequalification | Vendor evidence scoring and optional original-document/UK-list screening; adjudication/freshness guardrails; explicit screening vs qualification. | No authoritative validation of all registries, binding insurance, worldwide sanctions/licensing, audited finances, or legal/safety status. Human sign-off remains required. |
| Bid leveling | Same-scope conditional versus firm price, scope/exclusions, reviewable award shortlist, and sourced optional NPV/cash-flow and life-cycle planning. | Does not approve awards; arbitrary quotation PDF or payment/FX/tax terms need review; no estimator-validated award benchmark. |
| Schedule and delivery risk | Source-linked PO risk and dependency paths, reviewed whole-working-day XER/XML import, bounded deterministic resource planning, and separately conditional stochastic weeks. The scenario benchmark checks analytic outcomes and one deterministic 5,000-task chain. | Not full P6/MSP parity, calibrated real delivery probability, calendar-aware stochastic handling, or externally validated schedule optimization. |
| Lead-time prediction | History-only, time-ordered forecast with point-fit and residual row locators, duplicate holds and no guessing when sparse. | Supplied completed outcomes may be biased. Public health-shipment proxy is not construction data and does not show a universal forecast win. No private client data or independent domain outcomes used. |
| Document understanding and compliance | Native citation-first extraction, OCR review, change/standard/drawing warnings and fail-closed multilingual qualifications; measured in frozen and separate authored cases. | No all-layout or language guarantee, no advanced drawings/handwriting interpretation, no standards certification. Two frozen labels assume qualification facts the supplier documents do not establish. |
| Private/offline deployment | Locked offline wheel bundle and digest-checked install; no-route real MCP replay; separately provisioned local model and optional native-media profile. See `OFFLINE_INSTALL.md`, `PRIVATE_DEPLOYMENT.md`, and the RC evaluation. | No combined air-gap bundle for every OS/media/model dependency, no measured cloud parity, no hosted private rollout or real jobsite accuracy. |
| Run instructions, models, response time, runtime cost | README, exact environment, per-call model counters/latency, paid API fees separate from compute; reproducible review steps below. | Timings are descriptive, not availability/SLA, hardware-amortized or energy cost. |
| Original work, public/synthetic data, submission materials | Dataset manifests source public evidence and distinguish synthetic cases. Existing [showcase](HACKATHON_RELEASE.md) states how to record a demo. | This RC is not a submitted entry, late permission, team eligibility check, recorded demo, or pitch deck certification. |

## Reproducible checks

Use Python 3.12, the pinned production image interpreter. In a source checkout:

```sh
uv sync --locked --python 3.12
uv run --locked python examples/mcp_verify.py --json-report /tmp/kaya-contracts.json
uv run --locked python -m eval.kaya_rc_mcp --strict-registry --json-report /tmp/kaya-rc-mcp.json
uv run --locked python -m eval.kaya_rc_schedule
uv run --locked python examples/judge_release_check.py
uv run --locked pytest -q
```

To pair before and after MCP results, pass `--baseline-root` with a clean
checkout at `5937785035c41ac107d8c7dc31f2b5279a69377b`. Add `--local-media` only
with native prerequisites from [media setup](NATIVE_JOB_SITE_MEDIA.md). The
media photo smoke checks source bytes, not jobsite video model accuracy.

Round 1 replays the existing labeled dataset directly. For Round 2 and Track
03 prepare the hash-verified packs in fresh directories, then run the same
evaluator against those unchanged inputs with each revision:

```sh
uv run --locked python eval/prepare_round2.py /tmp/kaya-round2
uv run --locked python eval/prepare_track03.py /tmp/kaya-track03
uv run --locked pharos-blind --dataset eval/sealed/independent-round1 --label rc-r1 --require-clean
uv run --locked pharos-blind --dataset /tmp/kaya-round2 --label rc-r2 --require-clean
uv run --locked pharos-blind --dataset /tmp/kaya-track03 --label rc-track03 --require-clean
```

Use separate labels and clean checkouts; output files are not overwritten.
Do not treat a replay, authored adversarial test, or green contract check as an
independent holdout or real-world outcome measurement.
