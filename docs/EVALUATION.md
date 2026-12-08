# Evaluation

Pharos is measured on scenarios the engine never reads labels for. Each evaluation set is frozen by checksum before it is scored, every run is saved as a JSON report in [`eval/results/`](../eval/results/), and every number below can be reproduced from a clean checkout.

## Results

| Evaluation | Scenarios | Labeled checks |
| --- | ---: | ---: |
| Track 03 public-record replay after fixes: Newark, Greenville Utilities, Town of Landis and Dothan purchasing records | **9 / 9** | **50 / 50** |
| Independently authored Round 1 suite | 28 / 29 | 204 / 205 |
| Public-record Round 2 suite | 11 / 11 | 66 / 66 |
| Sealed independent Round 3, after fixes (first run 3 / 12, 14 / 30) | 11 / 12 | 27 / 30 |
| Utility schedule records | 4 / 4 | 14 / 14 |

| Audit | Result |
| --- | --- |
| Source citations verified by document hash, page and verbatim quote | **269 / 269** |
| Labeled submittal checks | **132** (131 correct, 1 abstained), with **0 false approvals** and **0 false rejections** |
| Manufacturer and publisher PDFs, field and page checks | **32 / 32** |
| UFGS 26 11 16 guide specification checks | **4 / 4** |
| MCP calls by an offline client with networking disabled, default stdio profile | **41 / 41** calls, all **21** listed tools exercised |

These are results from the linked reports and [recorded scoreboard](../eval/results/SCOREBOARD.md). The [first Track 03 run](../eval/results/blind-track03-public-records-first.json) was 7 / 9 scenarios and 47 / 50 checks; the replay uses the same inputs after fixes. The manufacturer PDF and UFGS results require the pinned public PDFs. For the current branch, use the test counts from its own [CI run](https://github.com/kittu181707/pharos/actions/workflows/verify.yml).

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
