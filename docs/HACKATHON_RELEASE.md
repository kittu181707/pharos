# Pharos: Kaya Track 03 release brief

**Product:** A procurement recovery specialist for a late electrical package.
**Buyer decision:** Should we hold, substitute, or expedite, and what needs to
be confirmed before committing money or approving the submittal?

The [official challenge](https://kaya-ai-grand-challenge.devpost.com/) judges
accuracy, customer value, trustworthiness and build quality. This is the
hackathon release scope, not a claim of exhaustive production readiness.
The [full engineering ledger](REMEDIATION_STATUS.md) remains a record of what
was and was not verified. Repository improvements do not update a Devpost entry.

## What the judges should see

| Criterion | Proof to show | What it does not establish |
| --- | --- | --- |
| Accuracy | Run the existing buyer packet and a separately labeled fresh case. Check known deviation, unknown data, physical limit, controlling milestone and conditional price against the actual fixture sources. | Construction-industry accuracy, expert adjudication or a new blind score. |
| Customer value | Show the action the buyer can take, the party to call, the exact question, and how a supplier revision changes a finding without erasing the initial decision. | Autonomous purchasing, external outreach or automatic project updates. |
| Trustworthiness | Open evidence at the relevant page or row, show scope and date assumptions, and make a plausible provisional or conflicting input stop the recommendation. Distinguish evidence coverage from measured confidence. | Issuer authentication, individual stock promises, or calibrated error probability. |
| Build quality | Run local setup from the README; replay an actual structured MCP client call; report current CI, observed end-to-end timing, model selection and paid API fees separately from compute cost. | Live Amber, production uptime, cloud parity or full air-gap certification. |

Required for the showcase: submittal and exact product comparison, physical
constraints, one normalized commercial comparison, and one shared recovery
decision with an external MCP-compatible client. Vendor discovery and
pre-screening, quote-only lead time and optional local model review support
that core workflow. Keep the deterministic default. Do not present the original
benchmark as a new result or let sample fixture identifiers influence decisions.

## Five-minute storyboard

1. **0:00–0:35 — Decision.** Open **Fictional Harbor Exchange: late transformer
   package**. The buyer asks for 20 weeks of recovery. Show the modeled baseline
   energization at week 82.
2. **0:35–1:35 — Fit.** Open the QE-1600 exact-model/spec check. The five
   electrical requirements have cited matches. Show why this does not establish
   lift or cooling clearance; those use separate site evidence.
3. **1:35–2:30 — Risk and revision.** Revision A weighs 3,500 kg against a
   3,300 kg lift limit. Revision B drops the lift to 3,050 kg. Switchgear still
   controls the schedule, and energization could move to week 53, 29 weeks
   sooner. The buyer still sees **Ask** because rated-load heat loss has not
   been verified against the cited 17 kW cooling allowance.
4. **2:30–3:20 — Money (separate sample).** Aster's $108,000 quote excludes
   freight, so the $115,500 figure with a sourced freight estimate is planning
   only. Show the comparable quotes separately; do not fold them into Harbor.
5. **3:20–4:15 — Buyer handoff.** In Harbor, open the prior revision and the
   cited cooling document. The next action is to request rated-load heat-loss
   data, not select a buyer plan or authorize a switch.
6. **4:15–5:00 — Integration and limits.** From the repository root, replay
   both documented tracks in a structured report:
   `uv run --locked python examples/judge_release_check.py`. Harbor runs
   end-to-end in one in-memory MCP case; commercial fixtures run separately.
   Show the recorded local timing, model-off fees, and human-approval
   boundary. Do not imply a live Amber connection.

Use the [existing walkthrough and run steps](../README.md#demo-video) and
[demo packets](../demo/) for context. This storyboard is a recording plan,
not a newly recorded video. The [fresh Harbor case](HARBOR_TRANSFORMER_ACCEPTANCE.md)
and [commercial controls](KAYA_COMMERCIAL_PROOF.md) are synthetic, while the
[timing note](KAYA_DEMO_TIMING.md) states exactly what was measured and what
the result does not establish.

## Nine-slide pitch outline

1. Pharos and the specific procurement decision.
2. Why a fast alternate can still miss energization.
3. Inputs and one realistic buyer packet.
4. Evidence-linked compliance and alternative decisions.
5. Schedule and commercial handoff, with the controlling milestone.
6. One supplier revision, before/after and buyer next step.
7. MCP contracts, abstention and human approval boundary.
8. Reproducible accuracy, test scope, measured timing and fees.
9. Run/demo links, team, Track 03, division, and honest limitations.

## Deferred from the hackathon release

- Whole-market catalogs, stock/contract-price confirmation, directory
  coverage and cross-jurisdiction registry/insurance verification.
- Outside expert or planner adjudication, real delivery records and live
  Amber. Show local interoperability, not first-party integration.
- Exhaustive OCR/layout handling, engineering drawings, handwriting,
  multilingual document parity and every synonym or revision format.
- Live supplier inbox or schedule synchronization, enterprise schedule
  parity, large optimization studies and purchasing actions.
- Production hosting, enterprise tenancy/operational attestations,
  disaster-recovery drills at scale, production load and global rollouts.
- Larger-model and quantization sweeps, hosted/offline accuracy equivalence,
  industrial accuracy claims and measured end-to-end operating cost beyond
  the specifically documented environment and calls.

The [official rules](https://kaya-ai-grand-challenge.devpost.com/rules) show
Round 1 closed December 6. A late-submission link on Devpost is not an
acceptance or judging confirmation. The participant retains control of the
submission, account and any upload.
