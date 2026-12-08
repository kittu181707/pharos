# Evaluation

Labeled scenario replays keep expected outcomes outside engine requests. A scenario passes when every labeled check passes. The current scoreboard and the archived evidence include replays of cases used during development.

## Scoreboard measured at this commit

The full runner reported **PASS** on Windows with Python 3.12.13 at 2026-12-08 10:43:34 UTC. The source and case inputs came from `ad7e683125fa5e064d10044429dae89ae499908a`. Deterministic rows that reported model usage returned zero model calls and zero model API fees. [Runner](../scripts/run_all_evals.py) · [Archived reports](../eval/results/)

| Scoreboard row | Cohort and result |
| --- | --- |
| `public-procurement` | Utility schedule records, **4/4 scenarios** and **14/14** labeled checks. |
| `independent-round1` | Independently authored Round 1 replay, **28/29 scenarios** and **204/205** labeled checks with 0 false approvals. |
| `submittal-accuracy-split` | Round 1 submittal labels, **131/132** correct with one abstention. |
| `blind-outcome-audit` | Round 1 labeled outcomes, **204/205** correct with 0 false approvals. |
| `citation-audit` | Emitted Round 1 citations verified against source text, **269/269**. |
| `extended-benchmark` | **8/8** benchmark checks. Latency SLO **PASS**, p95 **793.483 ms** across **24** requests against a **2,500 ms** objective. The full pytest suite was running on the same host. |
| `bid-level-scale` | **1/1** repeated bid matrix benchmark, with 0 violations across **25** runs of **48** bids against **36** scope lines. |
| `decision-branch-footprint` | **1,680/3,512** observed conditional bytecode edges in the audited modules (47.84%). |
| `issue-taxonomy` | **28/29** Round 1 scenarios matched the expected issue taxonomy. |
| `mcp-stdio` | **41 / 41** calls across **21** tools on the default stdio profile, including **17** mapped fixture claims checked. |
| `schedule-simulation` | **8/8** assertion-checked schedule simulation runs. |
| `lead-time-backtest` | **16/17** held-out public electrical quotes scored. One had too little comparison data. P10–P90 covered **11/16** (68.75%) with a **128.71-week** mean width. P50 MAE was **48.8 weeks**. The separate chronological baseline was **51.24 weeks** on the same 16 quotes. [Method](LEAD_TIME_PREDICTION.md#reference-table-backtest) |
| `tracking-occlusion` | **382/400** seeded box-tracking checks across occlusion, acceleration, and identity controls. |
| `tracking-stress` | **120/120** seeded box-tracking checks across visibility, parallel motion, crossings, and replacements. |
| `independent-round2` | Public procurement replay, **11/11 scenarios** and **66/66** labeled checks. |
| `track03-public-records` | Public purchasing record replay, **9/9 scenarios** and **50/50** labeled checks. |
| `product-discovery-coverage` | **18/18** expected equivalents across **10** needs, with **0 false matches among 90 candidates**. |
| `range-guard-controls` | **6/6** assertion-checked guard controls, including **5** injected responses. |
| `recovery-scope` | **160/160** generated recovery cases, with **20** cases in each of **8** cohorts. |
| `round1-failure-disposition` | **204/205** current Round 1 labeled checks, compared with the archived failure list using its retained mapping. |
| `independent-round3` | Post-remediation replay of the original sealed cohort, **11/12 scenarios**, **27/30** labeled checks, 0 false approvals and one false rejection. |
| `schedule-scale` | **3/3** generated schedule workloads, with **500**, **2,000**, and **4,000** procurement lines. |
| `submittal-stress` | **300/300** generated submittal packages and **2,400/2,400** labeled checks with 0 false approvals. |
| `tool-coverage` | **3/25** standard-profile tools with direct labels in the Round 1 cohort. |
| `tool-latency` | **520 / 520** schema-valid responses across **26** tools, **20** in-process calls per tool, with 0 network attempts. Includes offline vendor and unavailable video responses. |
| `vendor-discovery-coverage` | **155/155** returned leads verified real across **8** recorded needs, with 0 invented leads. Mean recall **0.308** against a team-built, non-exhaustive reference list. Median returned confidence **0.40**. |
| `false-approval-checks` | **131/132** Round 1 submittal checks correct, with one abstention, 0 false approvals, and 0 false rejections. Shares execution with the citation audit. |

### Scoreboard availability

- **`catalogue_coverage`** (skipped). A separately compiled publisher reference roster and matching catalogue report are required.
- **`claude_cli_openai_shim`** (skipped). Evaluation adapter that serves the Claude Code CLI as an OpenAI-compatible endpoint for the hosted benchmark arm.
- **`decision_calibration`** (skipped). Scoring requires paired probabilities and adjudications. The checkout includes a sample test fixture only.
- **`export_recovery_adjudication`** (skipped). Exports cases for adjudication.
- **`forecast-backtest`** (skipped). The pinned USAID SCMS delivery CSV is absent. Supply it with `--forecast-csv`.
- **`holdout_manifest`** (skipped). Creates or verifies a manifest for a caller-supplied corpus.
- **`local_model_benchmark`** (skipped). The comparison needs a local model server or a hosted endpoint; its rules-only mode is a baseline, not a scored evaluation.
- **`mcp_readiness`** (skipped). The HTTP readiness benchmark binds to a network socket.
- **`mcp_workload`** (skipped). The HTTP workload benchmark binds to a network socket.
- **`mutation_smoke`** (skipped). The mutation runner writes disposable source copies and invokes pytest with its own cache settings.
- **`native_live_browser`** (skipped). The browser benchmark needs an authorized body image, browser, and an HTTP listener.
- **`native_speech_comparison`** (skipped). The comparison requires pinned speech binaries, model weights, and FFmpeg.
- **`native_speech_stress`** (skipped). The stress run requires a provisioned speech backend and FFmpeg.
- **`native_vision_batch`** (skipped). The batch run requires pinned vision models and an authorized full-body image.
- **`guide-specification`** (skipped). The pinned UFGS PDF is absent from `.cache/public_docs`.
- **`check_v37_live`** (skipped). The live control requires a configured model service.
- **`scms-walkforward`** (skipped). The pinned USAID SCMS delivery CSV is absent. Supply it with `--forecast-csv`.
- **`_generate`** (skipped). Generates Round 1 inputs and labels.
- **`run`** (skipped). Replays the frozen unseen stress cases through the HTTP API and writes its own report; run it directly.
- **`publisher-pdfs`** (skipped). The pinned publisher PDFs are absent from `.cache/public_docs`.

## Fresh sealed sets and development sets

| Cohort | Result and status |
| --- | --- |
| **Round 3 sealed** | Archived first run **3/12** scenarios, **14/30** checks, one false approval. Archived post-remediation replay **11/12** scenarios, **27/30** checks, zero false approvals. [Run notes](../eval/results/ROUND3_NOTES.md) |
| **Frozen unseen stress set v2 (40 cases)** | Development set used to find and fix errors. Archived first run **23/40** exact decisions, zero false approvals. Replay measured at this commit **40/40** exact decisions, **38/40** cases passing all checks, zero false approvals. [Runner](../eval/stress_unseen_v2/run.py) |
| **30-case sealed holdout** | Archived maintainer record. First run **13/30**, with **3 false approvals**. Used for development after the first run. All three false approvals were fixed. |
| **40-case sealed batch** | Archived maintainer record. First run **18/40**, with **0 false approvals**. Used for development after the first run. |
| **Final fresh sealed batch (40 cases)** | Written by an independent author who never saw the code, then frozen with a sha256 manifest. First and only run, at the final code: **25/40** exact decisions, **20/40** cases passing all checks, **0 false approvals**. The 12 misses before the final decision were all false holds (Pharos held a packet that should have cleared). None were false clearances. Not used for development. |

Across the three fresh sealed batches (30 + 40 + 40 cases), the last two produced **0 false approvals** on their first run. All three false approvals in the 30-case holdout were fixed before the later batches were written. We report first-run numbers only; replays after fixes are labeled as development.

Buyer walkthrough with one procurement reviewer: [BUYER_WALKTHROUGH.md](BUYER_WALKTHROUGH.md) (qualitative; no time savings claimed).

## Other archived measurements

- Publisher PDFs passed **32/32** field and page checks. The UFGS 26 11 16 guide specification passed **4/4** guide checks. These PDF cohorts were skipped in the current scoreboard because their pinned files were absent. [Publisher PDF report](../eval/results/vendor-pdf-hybrid.json) · [Guide specification report](../eval/results/public-template-regression.json)
- The USAID SCMS walk-forward backtest covered **1,642** held-out health-commodity shipments. P10–P90 coverage increased from **0.7083** to **0.8246** after calibration. The pinned SCMS CSV was absent for this run. [Lead-time prediction](LEAD_TIME_PREDICTION.md)
- The separate `examples/mcp_verify.py` audit replay passed **18/18** baseline checks and four extended business/error pairs. [Archived private-deployment evidence](PRIVATE_DEPLOYMENT.md#verify-offline)
- The paired rules/local/hosted benchmark scored **194/195** sample field checks and **50/50** Track 03 decision checks per arm. [Comparison and per-call times](PRIVATE_DEPLOYMENT.md#paired-hosted-comparison)

## Automated tests

Measured at this commit on Windows. Collected 2,456 tests. Full suite: **2,360 passed, 96 skipped, 0 failed**.

```powershell
$env:PYTHONPATH = (Get-Location).Path
& C:/pharos-venvs/int/Scripts/python.exe -m pytest --collect-only -q -p no:cacheprovider --basetemp C:/pharos-venvs/tmp-docs/c
& C:/pharos-venvs/int/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp C:/pharos-venvs/tmp-docs/full
```

## Run the scoreboard

```sh
uv run --locked python scripts/run_all_evals.py --fixture-only --stdout
uv run --locked python scripts/run_all_evals.py --sealed-free --stdout
uv run --locked python scripts/run_all_evals.py --stdout
```

The fast fixture mode runs the utility procurement replay, schedule simulation, mocked range guard controls, default stdio contract replay and recorded vendor and product discovery using bundled data. The broader sealed-free mode prunes directories named `sealed` before descending into them. Both modes report policy exclusions by evaluation name and identify their thresholds as inapplicable. Add repeatable `--subset` flags to select named evaluations and `--out-dir` to keep the JSON and Markdown reports. The default mode includes sealed evaluations and applies the full set of configured thresholds. The extended benchmark row reports its own SLO outcome and breach details.

The archived [first Track 03 public-record run](../eval/results/blind-track03-public-records-first.json) was 7 / 9 scenarios and 47 / 50 checks; the 9 / 9 row is the replay of the same inputs after fixes.

Archived reports are available for [Track 03 public records](../eval/results/blind-track03-public-records-contract-regression.json) · [Round 1](../eval/results/blind-independent-round1-contract-regression.json) · [Round 2](../eval/results/blind-independent-round2-contract-regression.json) · [Citation audit](../eval/results/blind-procurement-evidence-verified.json) · [Publisher PDFs](../eval/results/vendor-pdf-hybrid.json) · [Guide specification](../eval/results/public-template-regression.json)

## How the sets are built

- **Track 03 public-record set.** Nine scenarios from five public purchasing records: two Newark transformer lots, two Greenville Utilities bid tabulations, a Town of Landis substation bid and Dothan's emergency transformer purchase. Each source is recorded with its publisher URL, PDF checksum and page or row. Five scenarios exercise `recovery_brief` and four exercise `assess_delivery_risk`. [Sources, inputs and labels](../eval/sealed/track03-public-records/).
- **Round 1.** Twenty-nine scenarios written by an independent author against the published input formats, covering submittal compliance and recovery decisions.
- **Round 2.** Eleven scenarios built from public procurement records. [Provenance and assumptions](../eval/sealed/independent-round2/README.md).
- **Citation audit.** Every citation in the Round 1 replay is re-read from the source document and matched on hash, role, revision, page and text.

Labels are kept outside every tool request. The evaluator checks that the prepared inputs and the engine source do not change while a set is scored.

## Reproduce

```sh
# Track 03 public-record set
uv run --locked python eval/prepare_track03.py .cache/track03
uv run --locked pharos-blind --dataset .cache/track03 --label track03-replay --require-clean

# Round 2 public-record suite
uv run --locked python eval/prepare_round2.py .cache/round2
uv run --locked pharos-blind --dataset .cache/round2 --label round2-replay --require-clean

# Citation and compliance audit
uv run --locked python eval/audit_procurement.py

# Publisher PDFs (downloads pinned public files first)
uv run --locked python scripts/fetch_public_docs.py --allow-blocked schneider-470r480.pdf
uv run --locked python eval/vendor_pdf_probe.py --expect-all --allow-missing schneider-470r480.pdf
```

Each replay writes a new, separately labeled report and never overwrites an earlier one.

## Fresh practitioner review

Use new public or team-authored packets. Give the reviewer the inputs and source pages before showing Pharos output or prior labels. Ask them to record the buyer action, controlling PO, schedule impact, delivered cost and currency, next call, and the evidence and conditions that support them. Include routine cases and cases that should hold for contradictory or unreadable evidence, scope gaps, or an unconfirmed date. For each hold, agree in advance what would count as a false clearance.

Put each reviewed case in its own folder under `.cache/practitioner-cases`. For recovery cases use a package `manifest.json` and a `labels.json` with `kind: "decide"`, the case `id` and `package`, and an `expected` object. The [archived evaluation layout](../eval/sealed/independent-round2/) shows the supported formats. Score the reviewer’s action, plan, schedule, and handoff with the blind runner; assess delivered cost and exact citations against the documents separately. Record the reviewer’s role, date and source references with the sealed cases. Keep the run's outputs outside the cases directory.

```sh
git rev-parse HEAD
uv run --locked python -m eval.holdout_manifest seal .cache/practitioner-cases .cache/practitioner-manifest.json --known-corpus blind --known-corpus samples --known-corpus demo --known-corpus eval/sealed --normalized-overlap
uv run --locked pharos-blind --dataset .cache/practitioner-cases --label practitioner-first --require-clean
uv run --locked python -m eval.holdout_manifest verify .cache/practitioner-cases .cache/practitioner-manifest.json --known-corpus blind --known-corpus samples --known-corpus demo --known-corpus eval/sealed
```

Keep the first result at `eval/results/blind-practitioner-first.json`. Report exact cases, labeled checks, and false clearances across the whole set. The overlap check catches copies and some formatting-only variations; the reviewer still checks that the underlying source records and decisions are fresh. An internal target of 90% exact cases and zero false clearances is a release goal, separate from Kaya's rubric. No practitioner result is claimed until that review is complete.

For the buyer walkthrough, record the reviewer's manual result before showing Pharos, then note whether the brief changed the action, what still needed manual work, and whether the citations were sufficient. Claim time savings only if both workflows were timed on the same packet with comparable starting conditions.
