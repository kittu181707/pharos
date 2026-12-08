# Evaluation

Labeled scenario replays keep labels outside engine requests. The tracked reports record past runs, and some cohorts require separately provisioned data or backends. [Archived reports](../eval/results/)

## Archived scenario replays

| Evaluation | Scenarios | Labeled checks |
| --- | ---: | ---: |
| Track 03 public-record set: Newark, Greenville Utilities, Town of Landis and Dothan purchasing records | **9 / 9** | **50 / 50** |
| Independently authored Round 1 suite | 28 / 29 (96.55%) | 204 / 205 (99.51%) |
| Public-record Round 2 suite | 11 / 11 | 66 / 66 |
| Sealed independent Round 3, first run | 3 / 12 | 14 / 30 |
| Sealed independent Round 3, post-remediation replay | 11 / 12 | 27 / 30 |
| Utility schedule records | 4 / 4 | 14 / 14 |

| Measurement | Cohort and result |
| --- | --- |
| Archived Round 1 citation audit | **269 / 269** emitted citations verified by document hash, page and verbatim quote |
| Archived Round 1 submittal audit | **132** labeled checks, 131 correct and one abstention, with zero false approvals and zero false rejections |
| Archived manufacturer and publisher PDFs | **32 / 32** field and page checks |
| Archived UFGS 26 11 16 guide specification | **4 / 4** guide checks |
| Generated submittal stress, independently repeated | **300 / 300** packages with zero false approvals |
| Default stdio scoreboard contract replay, independently repeated | **41 / 41** calls across **21** tools, including **17** mapped fixture claims checked |
| Separate `examples/mcp_verify.py` replay in the independent audit | **18 / 18** baseline checks plus four pairs of extended business and invalid-input cases |
| In-process tool latency benchmark, independently repeated | **520 / 520** schema-valid responses across **26** tools with zero network attempts. Includes offline vendor and unavailable video responses. Timing excludes MCP transport |
| Extended benchmark, archived and independently repeated | Archived **8 / 8** checks. Audit **7 / 8** with concurrent work, p95 **5,537.995 ms**, and **8 / 8** in isolation, p95 **2,414.984 ms**, against a **2,500 ms** p95 objective |
| Automated test inventory | Independent audit collected **1,956** tests and passed its **70 / 70** selection. The archived Windows full run reported **1,861 passed** and **95 skipped** |

The independent audit omitted sealed-dependent suites and used the archived results for those cohorts. Round 3 recorded one false approval on the first run and zero in the post-remediation replay. Earlier releases recorded 203/205 Round 1 checks, 10/11 Round 2 scenarios and 65/66 checks, 268/268 Round 1 citations, an MCP replay covering 14/14 tools, and 344 CI tests. The runner reports publisher and UFGS rows as skipped when their pinned PDFs are absent. [Scoreboard](../eval/results/SCOREBOARD.md) · [Round 3 notes](../eval/results/ROUND3_NOTES.md)

The archived USAID SCMS walk-forward backtest covered 1,642 held-out health-commodity shipments and measured P10–P90 coverage of 0.7083 before and 0.8246 after calibration. The independent audit reran the electrical reference-table holdout separately, scoring 16 quoted lead-time observations at 0.6875 coverage, 48.8 weeks P50 MAE and 128.71 weeks mean interval width. The pinned SCMS CSV was absent during the audit. [Lead-time prediction](LEAD_TIME_PREDICTION.md)

## Run the scoreboard

```sh
uv run --locked python scripts/run_all_evals.py --fixture-only --stdout
uv run --locked python scripts/run_all_evals.py --sealed-free --stdout
uv run --locked python scripts/run_all_evals.py --stdout
```

The fast fixture mode runs the utility procurement replay, schedule simulation, mocked range guard controls and default stdio contract replay using bundled data. The broader sealed-free mode prunes directories named `sealed` before descending into them. Both modes report policy exclusions by evaluation name and identify their thresholds as inapplicable. Add repeatable `--subset` flags to select named evaluations and `--out-dir` to keep the JSON and Markdown reports. The default mode includes sealed evaluations and applies the full set of configured thresholds. The extended benchmark row reports its own SLO outcome and breach details.

The [first Track 03 public-record run](../eval/results/blind-track03-public-records-first.json) was 7 / 9 scenarios and 47 / 50 checks; the 9 / 9 row is the replay of the same inputs after fixes.

Reports: [Track 03 public records](../eval/results/blind-track03-public-records-contract-regression.json) · [Round 1](../eval/results/blind-independent-round1-contract-regression.json) · [Round 2](../eval/results/blind-independent-round2-contract-regression.json) · [Citation audit](../eval/results/blind-procurement-evidence-verified.json) · [Publisher PDFs](../eval/results/vendor-pdf-hybrid.json) · [Guide specification](../eval/results/public-template-regression.json)

## How the sets are built

- **Track 03 public-record set.** Nine scenarios from five public purchasing records: two Newark transformer lots, two Greenville Utilities bid tabulations, a Town of Landis substation bid and Dothan's emergency transformer purchase. Each source is recorded with its publisher URL, PDF checksum and page or row. Five scenarios exercise `recovery_brief` and four exercise `assess_delivery_risk`. [Sources, inputs and labels](../eval/sealed/track03-public-records/).
- **Round 1.** Twenty-nine scenarios written by an independent author against the published input formats, covering submittal compliance and recovery decisions.
- **Round 2.** Eleven scenarios built from public procurement records. [Provenance and assumptions](../eval/sealed/independent-round2/README.md).
- **Citation audit.** Every citation in the Round 1 replay is re-read from the source document and matched on hash, role, revision, page and text.

Labels are kept outside every tool request. The evaluator checks that the prepared inputs and the engine source do not change while a set is scored.

## Speed and cost

| Path | Median time | Model calls | Third-party fees |
| --- | --- | --- | --- |
| Default deterministic engine, bundled package | **15.6 ms** per tool call (23.8 ms p95) | 0 | **$0** |
| 50-page public specification | 4.1 s | 0 | **$0** |
| Optional local Qwen2.5 0.5B review | 10.74 s per PDF | 3 calls, 2,075 tokens across three PDFs | **$0** |
| Widened public vendor discovery (8 needs, recorded fixtures) | 155/155 real leads (0 invented), mean recall 0.308 vs. team-built non-exhaustive reference list, median confidence 0.40 | 0 | **$0** |
| Widened product equivalents (`find_alternatives`, 10 needs across 4 classes) | 18/18 expected equivalents found (1.000 recall, 0 false matches across 90 candidates) | 0 | **$0** |

Every response reports its own latency, model calls, tokens and fees.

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
