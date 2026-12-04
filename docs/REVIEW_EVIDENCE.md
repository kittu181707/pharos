# Review evidence

## Buying decisions

The original report reproduced on the previous release. With no documented alternate lead time, the recovery brief returned early and missed an existing-order expedite. The current release evaluates the original order independently of the substitute. The integration test imports a current **$5,000** quote and selects it for **two weeks** of recovery while leaving the substitution on hold. Another test keeps expired and conditional quotes out of firm recommendations. The existing $15,000 and $57,000 buying decisions still replay through MCP. New tests cover a sourced handoff deadline, a keep recommendation with verified slack, and an open baseline condition that sends the buyer to the supplier. An exhaustive-path oracle agreed with the stage planner on 250 generated graphs.

The separate five-bid sample identifies a freight exclusion, a **$7,500** median planning plug and a **$7,000** subtotal discrepancy. The estimate and incorrect subtotal never enter the award comparison. Tests also cover a wrong quantity, alternate scope, expired terms and mixed currencies. The bid inputs are structured transcriptions with page citations. Confirm them against the original bid documents.

## Public manufacturer PDFs

The development labels cover ratings, units, cited pages, and deliberate withholding where a sheet gives packaging weight or omits heaviest transport weight. Two Eaton sheets and one Schneider sheet are pinned by hash. The first run had **13/17** correct checks. It missed two voltage columns and a weight in the vertically aligned Eaton table, plus an explicitly labeled VA rating on the Schneider transformer. The development retest scored **17/17** after the parser fixes. [Expected values and publisher links](../data/public_docs_manifest.json) · [First run](../eval/results/vendor-pdf-first.json).

The same three PDFs were paired on one Windows laptop. Timing below is median wall time per PDF and excludes transport. The local model was Qwen2.5 0.5B served by Ollama.

| Mode | Correct determinate checks | New verified proposals | Median per PDF | Model calls / tokens across the set | Third-party model API fees |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rules | 17/17 | — | 131 ms | 0 / 0 | $0 |
| Rules plus model review | 17/17 | 0 | 10.74 s | 3 / 2,075 | $0 via local inference |

The provider returned no charge field, so the per-run API field is `null` for these local model calls. Compute and electricity were not measured. The sample is small and the labels and fixes came from the same development pass. The score does not measure generalization, score calibration, or model performance on the historical blind set. [Raw paired runs](../eval/results/vendor-pdf-hybrid.json).

```sh
uv run --locked python scripts/fetch_public_docs.py
uv run --locked python eval/vendor_pdf_probe.py --expect-all
uv run --locked python eval/audit_blind.py
```

The optional model proposes review leads. Exact quote and numeric-unit checks reject fabricated evidence and number substrings. A real text line about the wrong part can still be misleading, so matching model proposals need human confirmation and cannot clear an engineering or buying gate. Provider errors, rejected evidence and review leads are counted by request in `meta.guardrail_log`. The model review adapter also supports explicit primary and secondary voltages, named dimensions, winding group and lead-time anchors. Named values are checked against the cited line. Scan transcription uses its own source type and a capped evidence score. Its proposed fields are review leads and the source page stays unreadable for the engineering decision.

## Independent review protocol

The [sealed-package procedure](BLIND_EVAL.md#procedure-for-the-next-sealed-evaluation) accepts independent labels for buyer action, selected option, governing PO lines, conservative recovery and next call. The [frozen Round 1 result and subsequent regressions](BLIND_EVAL.md#independent-round-1-frozen-result-and-regression) are published, including the remaining decision mismatches. Freeze and score a fresh unseen set before using its outcomes to tune.

Use the [practitioner packet](PRACTITIONER_REVIEW.md) to prepare the raw quote package and ask the reviewer to choose an action, owner and missing evidence before showing the brief. Record the package version, role of the reviewer, and concrete disagreements. Ask permission before publishing names or quotes. Practitioner feedback is pending.

After adding named dimensions, winding groups and lead-time anchors, a local Qwen retest still scored 17/17 with zero new verified proposals. The adapter rejected 18 invalid proposals and three evidence mismatches. The review workload took 27.8 seconds median per PDF on the same laptop during concurrent testing, compared with 988 ms for rules in that run. The three model calls used 2,932 tokens. [Expanded model run](../eval/results/vendor-pdf-expanded-model.json)

| Rules evidence group | Correct / checked |
| --- | ---: |
| Documented, evidence score below 0.85 | 12/12 |
| Documented, evidence score at least 0.85 | 1/1 |
| Unresolved, correctly withheld | 4/4 |

These small groups report observed outcomes. They are insufficient to estimate reliability by score or to calibrate delivery probabilities.

## Paired replay of the historical labels

Both runs used the same 27 scenarios across 10 packages, input and label hash, 135 expected checks and the same 135 graded outputs. The rules run used a clean worktree with the source and input stability check on. The model run used the previous evaluator, which recorded the source fingerprint at the end. The intervening source changes added evaluation provenance and changed deadline wording for cases outside this historical set. These are regression scores on the published package set.

| Mode | Complete scenarios | Correct labeled checks | Median / p95 per scenario | Model calls / tokens |
| --- | ---: | ---: | ---: | ---: |
| Rules | 21/27 | 127/135 | 80 ms / 212 ms | 0 / 0 |
| Rules plus local Qwen2.5 0.5B review | 21/27 | 127/135 | 21.5 s / 57.3 s | 56 / 27,840 |

The review adapter recorded 154 invalid proposals and eight cited-evidence mismatches. The 56 calls used local Ollama and incurred no third-party model API charge. The model provider omitted an explicit fee, so the per-call charge field remains unknown. Tool timings exclude transport.

[Stable rules replay](../eval/results/blind-clean-sealed-rehearsal.json) · [Local model replay](../eval/results/blind-review-legacy-hybrid.json)

## December 4 public evidence follow-up

Two publisher PDFs with page-level labels exposed five extraction errors before tuning. The Acme sheet lists multiple wiring voltages. Pharos had picked the last voltage from each pair. The Schneider sheet includes a product-family power range, a percent impedance label, and net weight separately from package weight. The revised parser holds unresolved voltage configurations and recognizes the supported unit ratings from the correct source lines. The team-authored page labels were derived from PDF readings. These are checks on public documents, with no independent buying-decision score.

| Publisher PDF evaluation | Field and page checks | Median tool time | Model calls |
| --- | ---: | ---: | ---: |
| Initial deterministic pass | 10/15 | See archived run | 0 |
| Revised deterministic pass | 15/15 | 1.08 s | 0 |
| Revised plus Qwen 2.5 0.5B review | 15/15 | 16.92 s | 2 |

The live local model used 2,154 tokens across the two PDFs and yielded zero correct scored review leads. There were no paid API fees. The local OpenAI-compatible runtime omitted fee data, so per-run telemetry reports `null` for that provider field. Keep the deterministic default. [Schneider Electric PDF](https://iportal.se.com/Contents/docs/SQD-EXN75T3H_DATASHEET.PDF) · [Acme Electric PDF](https://hubbellcdn.com/specsheet/ACME-T253014S-SPEC-EN.pdf) · [Measured checks and runs](../eval/results/public-evidence-review.json)

The chronological forecasting replay used public USAID health-supply delivery records from 2013 onward. It grouped line items by project and order, used a previous order only when its arrival had already been recorded by the scored order date, and restricted comparables to the same vendor, product group and fulfillment route. It produced forecasts for **846 of 902** eligible holdout orders. The upper bound covered **98.46%** at a nominal 90% setting. Point error was **2.97 days**, identical to the schedule after rounding to whole weeks. The published schedule itself had **0.24 days** mean absolute error. On-time probabilities scored **0.0290 Brier**, behind an always-on-time reference at **0.0272**. The scheduled dates in the release may have been revised. This dataset does not establish construction lead-time accuracy or calibrate the buyer decision. The workbench and API distinguish criteria coverage from the unset buying-outcome probability. [Pinned USAID SCMS release mirror](https://github.com/Tanzil-Ali-Rizvi/supply-chain-shipment-analyzer/blob/fc226564bb149a15c5e55f4b7d9e7b07056d2f09/data/raw/SCMS_Delivery_History_Dataset_20150929.csv)

```sh
uv run --locked python scripts/fetch_public_docs.py --manifest eval/manufacturer_review_manifest.json --dest .cache/review-evidence
uv run --locked python eval/vendor_pdf_probe.py --manifest eval/manufacturer_review_manifest.json --root .cache/review-evidence --expect-all
curl -L -o .cache/review-evidence/scms.csv https://raw.githubusercontent.com/Tanzil-Ali-Rizvi/supply-chain-shipment-analyzer/fc226564bb149a15c5e55f4b7d9e7b07056d2f09/data/raw/SCMS_Delivery_History_Dataset_20150929.csv
uv run --locked python eval/forecast_backtest.py .cache/review-evidence/scms.csv
```



## Five manufacturer datasheets

Three additional manufacturer PDFs now exercise an Acme multi-tap layout, an Acme 10 kVA layout and a Schneider 30 kVA sheet. Hand labels retain the expected source page and withhold a single scalar voltage where the data sheet lists multiple configurations. The expanded set matched **32/32 field-and-page checks**, including **17/17 on the three newly added PDFs**. These are development checks on publisher documents. [Pinned expanded manifest](../eval/manufacturer_review_manifest.json)

```sh
uv run --locked python scripts/fetch_public_docs.py --manifest eval/manufacturer_review_manifest.json --dest .cache/manufacturer-review
uv run --locked python eval/vendor_pdf_probe.py --manifest eval/manufacturer_review_manifest.json --root .cache/manufacturer-review --expect-all
```

The original three-PDF probe reproduced **17/17** in an empty clone after supplying the SHA-256-verified Schneider copy. On the initial fresh download Schneider returned HTTP 403, and the two fetched vendor sheets passed **12/12** with the omitted file recorded.
