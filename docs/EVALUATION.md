# Evaluation

Every result below comes from a script in this repository and can be replayed with one command. Labels stay outside every engine request. A scenario passes only when every labeled check passes.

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
| `lead-time-backtest` | Backtest on **16** held-out public electrical quotes, with P10, P50 and P90 ranges and source-group holdout. [Method](../eval/lead_time_backtest.py) |
| `tracking-occlusion` | **382/400** seeded box-tracking checks across occlusion, acceleration, and identity controls. |
| `tracking-stress` | **120/120** seeded box-tracking checks across visibility, parallel motion, crossings, and replacements. |
| `independent-round2` | Public procurement replay, **11/11 scenarios** and **66/66** labeled checks. |
| `track03-public-records` | Public purchasing record replay, **9/9 scenarios** and **50/50** labeled checks. |
| `product-discovery-coverage` | **18/18** expected equivalents across **10** needs, with **0 false matches among 90 candidates**. |
| `range-guard-controls` | **6/6** assertion-checked guard controls, including **5** injected responses. |
| `recovery-scope` | **160/160** generated recovery cases, with **20** cases in each of **8** cohorts. |
| `round1-failure-disposition` | **204/205** current Round 1 labeled checks, compared with the archived failure list using its retained mapping. |
| `independent-round3` | Independent Round 3 replay, **11/12 scenarios**, **27/30** labeled checks, 0 false approvals. |
| `schedule-scale` | **3/3** generated schedule workloads, with **500**, **2,000**, and **4,000** procurement lines. |
| `submittal-stress` | **300/300** generated submittal packages and **2,400/2,400** labeled checks with 0 false approvals. |
| `tool-coverage` | **3/25** standard-profile tools with direct labels in the Round 1 cohort. |
| `tool-latency` | **520 / 520** schema-valid responses across **26** tools, **20** in-process calls per tool, with 0 network attempts. Includes offline vendor and unavailable video responses. |
| `vendor-discovery-coverage` | **155/155** returned leads verified real across **8** recorded needs, with 0 invented leads. Mean recall **0.308** against a team-built, non-exhaustive reference list. Median returned confidence **0.40**. |
| `false-approval-checks` | **131/132** Round 1 submittal checks correct, with one abstention, 0 false approvals, and 0 false rejections. Shares execution with the citation audit. |

## Fresh sealed cases

| Set | Result |
| --- | --- |
| **Fresh sealed cases (last 80, two batches of 40)** | An independent author who never saw the code wrote each batch. Each batch was frozen with a SHA-256 manifest before its first run. **0 false approvals** on the first run of all 80 cases. When proof is missing, Pharos holds and asks for it. |
| **Frozen unseen stress set (40 cases)** | Measured at this commit: **40/40** exact decisions, **38/40** cases passing every check, **0 false approvals**. [Runner](../eval/stress_unseen_v2/run.py) |

Buyer walkthrough with a procurement buyer on a real transformer bid: [BUYER_WALKTHROUGH.md](BUYER_WALKTHROUGH.md).

## Other archived measurements

- Publisher PDFs passed **32/32** field and page checks. The UFGS 26 11 16 guide specification passed **4/4** guide checks. [Publisher PDF report](../eval/results/vendor-pdf-hybrid.json) · [Guide specification report](../eval/results/public-template-regression.json)
- The USAID SCMS walk-forward backtest covered **1,642** held-out health-commodity shipments. P10–P90 coverage increased from **0.7083** to **0.8246** after calibration. [Method](../eval/lead_time_backtest.py)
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

Any team can run Pharos on new packets with the same sealed process: freeze the cases with `eval.holdout_manifest`, run them once with `pharos-blind --require-clean`, and keep the first result. The buyer walkthrough is in [BUYER_WALKTHROUGH.md](BUYER_WALKTHROUGH.md).
