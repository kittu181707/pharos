# Product verification and operating limits

Pharos is a procurement workbench and local MCP service. This page describes
what the product actually does, how to reproduce those results, and what
has not been verified. A covered tool is not a claim of real-world accuracy.

## Start the workbench

Use Python 3.12+ and `uv`. From the repository root:

```sh
uv sync --locked
uv run --locked pharos-api
```

Open `http://127.0.0.1:8000` and select the synthetic Harbor Exchange case.
Use a persistent local database for restart recovery; do not upload confidential
documents to the public demo. No model, token or cloud account is required for
the default deterministic local path. First-time dependency provisioning may
require downloads.

Run the independent MCP workflow and strict contract checks:

```sh
uv run --locked python examples/judge_release_check.py
uv run --locked python examples/mcp_verify.py --json-report /tmp/pharos-contract.json
uv run --locked pytest -q tests/test_product_runtime_restart.py tests/test_mcp_structured_recovery.py
```

The contract run checks that all 14 callable tools accept the documented
fixtures, return native structured output matching a published field-level
schema, and include source and confidence context. The fixture citation audit
checks known source references, not the accuracy of all answers. For local
authenticated HTTP and state placement, see
[the MCP deployment instructions](MCP_READINESS_DRILL.md) and
[structured recovery behavior](MCP_STRUCTURED_RECOVERY.md).

## What each specialist covers

| Product area | Observable behavior | Limit to keep visible |
| --- | --- | --- |
| Bid leveling | Normalize submitted scope, reveal exclusions, distinguish ranked bids from planning estimates, and cite amount and donor sources. | An incomplete or conditional offer is not an award recommendation. |
| Schedule and delivery risk | Rank controlling handoffs and distinguish schedule fit from permission to proceed; revise the same versioned case. | Quoted dependencies and dates are not independent supplier commitments. |
| Spec and submittal | Return requirement-level findings with both buyer and supplier evidence. | Unreadable, absent, conflicting or provisional values do not establish compliance. |
| Product discovery | Compare exact equipment records and show why a candidate matches, falls short or needs confirmation. | A catalogue listing does not establish stock or a certified equivalent. |
| Lead time | Return a sourced conditional arrival range, or abstain rather than borrowing unrelated history. | The scope does not establish calibrated accuracy on actual construction deliveries. |
| Vendor discovery | Rank sourced matches, keep geographic constraints and availability separate, and identify what was not checked. | Search coverage and research records are not a live stock or global market guarantee. |
| Vendor pre-qualification | Check exact cited legal records and buyer-selected requirements; hold contradictory or missing evidence. | A document pre-screen is not verification from an issuer, insurer or authority. |
| Private operation | Run Pharos locally with versioned SQLite and no default cloud inference. One [provisioned model workflow](PROVISIONED_OFFLINE_CPU_SMOKE.md) ran the real application and model in an isolated Linux network namespace with no external route. | Not proof of air-gapped installation, production hardening, every tool running offline, or local/cloud accuracy parity. |

## Decision and evidence semantics

- **Accuracy:** the frozen Harbor reference checks independently stated
  expectations and source evidence across two revisions, including a negative
  release case that still models 29 weeks of recovery. Older retained reports
  are not presented as fresh blind evaluations.
- **Customer value:** a revision clears a lift finding without wiping out an
  unrelated cooling hold or resending a request. A cold-process test recovers
  case versions, the sent flag, and the cited page using the same local SQLite
  data. A stale write receives a conflict instead of overwriting the revision.
- **Trust:** the confidence score measures evidence coverage or strength. It
  is not a calibrated probability. An absent decision-confidence value is not
  silently replaced with a percentage. A stored question is not proof it was
  sent outside the product, and a schedule that meets a target is not a release.
- **Build:** the deterministic default makes zero paid model API calls.
  [The timed local replay](KAYA_DEMO_TIMING.md) reports what was measured
  separately from unmeasured computing and energy cost. Optional model results
  are review-only; see [the measured local 7B smoke](QWEN7B_CPU_SMOKE.md).
  Local MCP interoperability does not amount to a connection to Kaya Amber.

The [specialist discovery evidence](SPECIALIST_DISCOVERY_EVIDENCE.md) also verifies local product and vendor contracts using recorded or synthetic fixtures, including a conflicting insurance cancellation that cannot produce an affirmative qualification.

Cross-specialist data originates in the shared case and versioned tool results,
not invented matches. The Harbor acceptance demonstrates one submittal and
alternate finding passing into a cited recovery decision; separate commercial
fixtures are not attributed to Harbor. Tool/decision traces and saved versions
show what the demonstrated workflow did; they are not a comprehensive audit
trail for all tools. Multimodal field intake for speech, photos and video and
local/cloud accuracy parity are not established by this verification.
