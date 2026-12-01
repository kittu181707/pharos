# Review evidence

## Buying decisions

The original report reproduced on the previous release. With no documented alternate lead time, the recovery brief returned early and missed an existing-order expedite. The current release evaluates the original order independently of the substitute. The integration test imports a current **$5,000** quote and selects it for **two weeks** of recovery while leaving the substitution on hold. Another test keeps expired and conditional quotes out of firm recommendations. The existing $15,000 and $57,000 buying decisions still replay through MCP.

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

The optional model proposes review leads. Exact quote and numeric-unit checks reject fabricated evidence and number substrings. A real text line about the wrong part can still be misleading, so matching model proposals need human confirmation and cannot clear an engineering or buying gate. Provider errors, rejected evidence and review leads are counted by request in `meta.guardrail_log`. Scan transcription is separate from the PDF text layer and keeps the unreadable status until a readable source is supplied.

## Independent review protocol

The [sealed-package procedure](BLIND_EVAL.md#next-independent-buying-decision-evaluation-not-yet-run) accepts independent labels for buyer action, selected option, governing PO lines, conservative recovery and next call. Freeze and score before using the outcomes to tune. No new independent score is available.

For a practitioner review, prepare the raw quote package and ask the reviewer to choose an action, owner and missing evidence before showing the brief. Record the package version, role of the reviewer, and concrete disagreements. Ask permission before publishing names or quotes. Practitioner feedback is pending.
