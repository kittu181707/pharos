# Pharos evaluation scoreboard

Ran at 2026-12-07T23:17:12+00:00 with Python 3.12.13.
Thresholds **PASS**.

| Evaluation | Cases | Passed | Accuracy | Citation coverage | False approvals | Model calls | Cost (USD) | Runtime (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| public-procurement | 4 | 4 | 100.00% | — | — | 0 | $0.0000 | 0.437 |
| independent-round1 | 29 | 28 | 99.51% | — | 0 | 0 | $0.0000 | 3.021 |
| submittal-accuracy-split | 132 | 131 | 99.24% | — | — | 0 | $0.0000 | 0.006 |
| blind-outcome-audit | 205 | 204 | 99.51% | — | 0 | 0 | $0.0000 | 0.000 |
| citation-audit | 269 | 269 | 100.00% | 100.00% | — | 0 | $0.0000 | 2.068 |
| extended-benchmark | 8 | 8 | 100.00% | — | — | 0 | $0.0000 | 9.210 |
| bid-level-scale | 1 | 1 | 100.00% | — | — | 0 | $0.0000 | 31.657 |
| decision-branch-footprint | 3024 | — | — | — | — | 0 | $0.0000 | 9.513 |
| issue-taxonomy | 29 | 28 | 96.55% | — | — | 0 | $0.0000 | 0.001 |
| mcp-stdio | 41 | 41 | 100.00% | 100.00% | — | — | — | 5.061 |
| schedule-simulation | 8 | 8 | 100.00% | — | — | 0 | $0.0000 | 0.406 |
| lead-time-backtest | 16 | — | — | — | — | 0 | $0.0000 | 0.024 |
| tracking-occlusion | 400 | 382 | 95.50% | — | — | 0 | $0.0000 | 0.038 |
| tracking-stress | 120 | 120 | 100.00% | — | — | 0 | $0.0000 | 0.019 |
| independent-round2 | 11 | 11 | 100.00% | — | — | 0 | $0.0000 | 0.465 |
| track03-public-records | 9 | 9 | 100.00% | — | — | 0 | $0.0000 | 0.324 |
| range-guard-controls | 6 | 6 | 100.00% | — | — | 0 | $0.0000 | 0.614 |
| recovery-scope | 160 | 160 | 100.00% | — | — | 0 | $0.0000 | 7.036 |
| round1-failure-disposition | 205 | 204 | 99.51% | — | — | 0 | $0.0000 | 0.021 |
| independent-round3 | 12 | 11 | 90.00% | — | 0 | 0 | $0.0000 | 0.717 |
| schedule-scale | 3 | 3 | 100.00% | — | — | 0 | $0.0000 | 9.160 |
| submittal-stress | 300 | 300 | 100.00% | — | 0 | 0 | $0.0000 | 4.767 |
| tool-coverage | 25 | — | — | — | — | 0 | $0.0000 | 0.114 |
| tool-latency | 520 | 520 | 100.00% | — | — | 0 | $0.0000 | 3.856 |
| false-approval-checks | 132 | 131 | 99.24% | — | 0 | — | — | 0.000 |

Blind-set accuracy uses labeled checks. A scenario passes when every check passes. Citation coverage is the verified share of emitted citations in the citation audit. The MCP row uses the supported share of audited fixture claims. Cost covers model API fees. A dash marks an unavailable or inapplicable measurement.
The false-approval row shares the citation audit's engine calls and reports its own summary time.

## Evaluation availability

- **catalogue_coverage** (skipped). A separately compiled publisher reference roster and matching catalogue report are required.
- **decision_calibration** (skipped). Scoring requires paired probabilities and adjudications. The checkout includes a sample test fixture only.
- **export_recovery_adjudication** (skipped). Exports cases for adjudication.
- **forecast-backtest** (skipped). The pinned USAID SCMS delivery CSV is absent. Supply it with --forecast-csv.
- **holdout_manifest** (skipped). Creates or verifies a manifest for a caller-supplied corpus.
- **local_model_benchmark** (skipped). The comparison needs a local model server or a hosted endpoint; its rules-only mode is a baseline, not a scored evaluation.
- **mcp_readiness** (skipped). The HTTP readiness benchmark binds to a network socket.
- **mcp_workload** (skipped). The HTTP workload benchmark binds to a network socket.
- **mutation_smoke** (skipped). The mutation runner writes disposable source copies and invokes pytest with its own cache settings.
- **native_live_browser** (skipped). The browser benchmark needs an authorized body image, browser, and an HTTP listener.
- **native_speech_comparison** (skipped). The comparison requires pinned speech binaries, model weights, and FFmpeg.
- **native_speech_stress** (skipped). The stress run requires a provisioned speech backend and FFmpeg.
- **native_vision_batch** (skipped). The batch run requires pinned vision models and an authorized full-body image.
- **guide-specification** (skipped). The pinned UFGS PDF is absent from .cache/public_docs.
- **check_v37_live** (skipped). The live control requires a configured model service.
- **scms-walkforward** (skipped). The pinned USAID SCMS delivery CSV is absent. Supply it with --forecast-csv.
- **_generate** (skipped). Generates Round 1 inputs and labels.
- **publisher-pdfs** (skipped). The pinned publisher PDFs are absent from .cache/public_docs.
