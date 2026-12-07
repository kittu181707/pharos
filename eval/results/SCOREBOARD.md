# Pharos evaluation scoreboard

Ran at 2026-12-07T20:03:13+00:00 with Python 3.12.13.
Thresholds **FAIL**.

| Evaluation | Cases | Passed | Accuracy | Citation coverage | False approvals | Model calls | Cost (USD) | Runtime (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| public-procurement | 4 | 4 | 100.00% | — | — | 0 | $0.0000 | 10.064 |
| independent-round1 | 29 | 28 | 99.51% | — | 0 | 0 | $0.0000 | 21.648 |
| submittal-accuracy-split | 132 | 131 | 99.24% | — | — | 0 | $0.0000 | 0.123 |
| blind-outcome-audit | 205 | 204 | 99.51% | — | 0 | 0 | $0.0000 | 0.003 |
| citation-audit | 269 | 269 | 100.00% | 100.00% | — | 0 | $0.0000 | 9.169 |
| extended-benchmark | 8 | 7 | 87.50% | — | — | 0 | $0.0000 | 40.262 |
| bid-level-scale | 1 | 1 | 100.00% | — | — | 0 | $0.0000 | 4.131 |
| decision-branch-footprint | 2674 | — | — | — | — | 0 | $0.0000 | 37.860 |
| issue-taxonomy | 29 | 28 | 96.55% | — | — | 0 | $0.0000 | 0.002 |
| mcp-stdio | 38 | 38 | 100.00% | 100.00% | — | — | — | 28.731 |
| schedule-simulation | 8 | 8 | 100.00% | — | — | 0 | $0.0000 | 1.865 |
| tracking-occlusion | 400 | 382 | 95.50% | — | — | 0 | $0.0000 | 0.152 |
| tracking-stress | 120 | 120 | 100.00% | — | — | 0 | $0.0000 | 0.070 |
| independent-round2 | 11 | 11 | 100.00% | — | — | 0 | $0.0000 | 3.388 |
| track03-public-records | 9 | 9 | 100.00% | — | — | 0 | $0.0000 | 3.327 |
| range-guard-controls | 6 | 6 | 100.00% | — | — | 0 | $0.0000 | 6.826 |
| recovery-scope | 160 | 160 | 100.00% | — | — | 0 | $0.0000 | 29.462 |
| round1-failure-disposition | 205 | 204 | 99.51% | — | — | 0 | $0.0000 | 0.094 |
| schedule-scale | 3 | 3 | 100.00% | — | — | 0 | $0.0000 | 39.271 |
| submittal-stress | 300 | 300 | 100.00% | — | 0 | 0 | $0.0000 | 20.936 |
| tool-coverage | 22 | — | — | — | — | 0 | $0.0000 | 4.323 |
| false-approval-checks | 132 | 131 | 99.24% | — | 0 | — | — | 0.000 |

Blind-set accuracy uses labeled checks. A scenario passes when every check passes. Citation coverage is the verified share of emitted citations in the citation audit. The MCP row uses the supported share of audited fixture claims. Cost covers model API fees. A dash marks an unavailable or inapplicable measurement.
The false-approval row shares the citation audit's engine calls and reports its own summary time.

## Evaluation availability

- **catalogue_coverage** (skipped). A separately compiled publisher reference roster and matching catalogue report are required.
- **decision_calibration** (skipped). Scoring requires paired probabilities and adjudications. The checkout includes a sample test fixture only.
- **export_recovery_adjudication** (skipped). Exports cases for adjudication.
- **forecast-backtest** (skipped). The pinned USAID SCMS delivery CSV is absent. Supply it with --forecast-csv.
- **holdout_manifest** (skipped). Creates or verifies a manifest for a caller-supplied corpus.
- **mcp_readiness** (skipped). The HTTP readiness benchmark binds to a network socket.
- **mcp_workload** (skipped). The HTTP workload benchmark binds to a network socket.
- **mutation_smoke** (skipped). The mutation runner writes disposable source copies and invokes pytest with its own cache settings.
- **native_live_browser** (skipped). The browser benchmark needs an authorized body image, browser, and an HTTP listener.
- **native_speech_comparison** (skipped). The comparison requires pinned speech binaries, model weights, and FFmpeg.
- **native_speech_stress** (skipped). The stress run requires a provisioned speech backend and FFmpeg.
- **native_vision_batch** (skipped). The batch run requires pinned vision models and an authorized full-body image.
- **guide-specification** (skipped). The pinned UFGS PDF is absent from .cache/public_docs.
- **check_v37_live** (skipped). The live control requires a configured model service.
- **_generate** (skipped). Generates Round 1 inputs and labels.
- **publisher-pdfs** (skipped). The pinned publisher PDFs are absent from .cache/public_docs.

## Failed gates

- false-approval-checks.accuracy: 0.9924242424242424 violates min_accuracy=1.
