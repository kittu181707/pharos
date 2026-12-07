# Evaluation

Pharos is measured on scenarios the engine never reads labels for. Each evaluation set is frozen by checksum before it is scored, every run is saved as a JSON report in [`eval/results/`](../eval/results/), and every number below can be reproduced from a clean checkout.

## Results

| Evaluation | Scenarios | Labeled checks |
| --- | ---: | ---: |
| Track 03 public-record set: Newark, Greenville Utilities, Town of Landis and Dothan purchasing records | **9 / 9** | **50 / 50** |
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
| Automated tests collected by `pytest --collect-only` | **1,818** (full run: 1,723 passed, 0 failed) |

Round 1, Round 2, citation, MCP and test numbers are measured from the regenerated [scoreboard](../eval/results/SCOREBOARD.md) and `pytest --collect-only` on the current checkout. The manufacturer PDF (32 / 32) and UFGS (4 / 4) rows come from the last run with the pinned public PDFs present; the offline scoreboard skips them when `.cache/public_docs` is empty. Historical first-run numbers, kept only for context: Round 1 scored 203 / 205 checks on 2026-12-02, Round 2 scored 10 / 11 scenarios and 65 / 66 checks on 2026-12-04, citations 268 / 268, the MCP replay 14 / 14 tools and 344 CI tests at that time. They were superseded by later contract fixes.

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
