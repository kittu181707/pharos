# Evaluation and reproducibility

## Published runs

| Evaluation | Exact scenarios | Labeled checks |
| --- | ---: | ---: |
| Historical blind first run | 5/27 | 72/135 |
| Historical same-set regression | 21/27 | 127/135 |
| Independently authored Round 1 first run | 16/29 | 148/205 |
| Round 1 same-set contract regression | 28/29 | 203/205 |
| Round 2 first run, 11 public-record cases | 6/11 | 60/66 |
| Round 2 same-set contract regression | 10/11 | 65/66 |
| Track 03 fresh public-record holdout, 5 records | 7/9 | 47/50 |
| Track 03 same-set contract regression | 9/9 | 50/50 |

The historical first run split into 72 correct items, 44 abstentions, and 19 other mismatches. Round 1's same-set contract regression matched 132/132 submittal checks and 45/45 recovery checks. Its remaining mismatch is a 6.2% transformer impedance against a 6.18125% ceiling. The Round 2 suite was authored by an isolated AI agent using public procurement records. It scored 2/7 exact on recovery briefs and 4/4 on structured delivery risk. After reviewing the six disagreements, three general contract fixes were made without changing the labels or case inputs: a lead time anchored "after purchase order" now counts from order placement, an EXW or transport-excluded quote without transit is held for a transit time, and a keep plan reports zero recovery instead of a slower substitute's negative value or no milestone. A clean replay at `421f897` matched **6/7 recovery briefs and 47/48 brief items**, with schedule **29/29**, buying **14/14**, PO-line actions **2/2**, and next-call wording **2/3**. The remaining miss is Douglas next-call wording: the brief asks for the quoted lead time while the label expects the word "delivery". This is a same-set regression, not a new independent score. The buying labels cover keeping or asking under limited evidence. Practitioner adjudication and outcome calibration are still open.

[Historical first run](../eval/results/blind-first-run.json) · [Round 1 first run](../eval/results/blind-independent-round1.json) · [Round 1 contract regression](../eval/results/blind-independent-round1-contract-regression.json) · [Round 2 provenance and assumptions](../eval/sealed/independent-round2/README.md) · [Round 2 first run](../eval/results/blind-independent-round2-first.json) · [Round 2 contract regression](../eval/results/blind-independent-round2-contract-regression.json) · [All raw reports](../eval/results/)

## Track 03 fresh public-record holdout

The [first report](../eval/results/blind-track03-public-records-first.json) matched **7/9 scenarios and 47/50 labeled checks**: recovery briefs **3/5 exact and 24/27 checks**; structured delivery risk **4/4 exact and 23/23 checks**. The cases used the tagged `f98ebac` engine unchanged and were committed before the first prediction at `bae5f53`. They use independent public records and hand-derived scenario expectations authored by the same assistant that reviewed Pharos. This is fresh evidence on normalized inputs, not a practitioner-labeled accuracy result.

- **Newark**: Pharos matched the **9–11 week** recovery range but returned `ask` and no buyer plan instead of `switch` and `substitute`. It asked for missing impedance evidence. The public bid tab does not establish technical clearance.
- **Greenville switchgear**: Pharos reported **10 weeks conservative** in the substitute plan and milestone while leaving `best_schedule_plan` empty because technical requirements were unverified. The label expected 10 weeks in the best plan. Both the label and the response called for a human check before switching.

After reviewing the two disagreements, two general contract fixes were made without changing the labels or case inputs: an impedance (or reactance) value that the alternate omits, when neither the specification nor the original documents one, stays a vendor request but becomes a verify-before-release item instead of a blocking condition (a documented requirement or baseline still blocks); and when every improving option is on a compliance hold, the best held option is still reported as the schedule plan while the hold keeps it out of the buyer recommendation. A clean replay at `ccc0c54` [matched **9/9 scenarios and 50/50 checks**](../eval/results/blind-track03-public-records-contract-regression.json). Every other evaluation set scored exactly as before. This is a same-set regression, not a new independent score; regression tests for both rules are in `tests/test_decision_contract_fixes.py`.

[Reproduce the run and inspect the source pages, assumptions and labels](../eval/sealed/track03-public-records/).

## Citation and compliance audit

The [Round 1 evidence replay](../eval/results/blind-procurement-evidence-verified.json) verified **268/268** native citations against source hash, role, revision, page, and original text. On its 132 labeled submittal items, it found **zero false approvals**, **zero false rejections**, and **10 expected abstentions**. Citation matching measures traceability. Compliance labels and independent outcome checks measure distinct questions. Evidence scores describe supported input and requirement coverage.

```sh
uv run --locked python eval/audit_procurement.py
```

## Publisher documents

The original three-PDF development regression matched **17/17** field checks. The paired local Qwen2.5 0.5B run matched the same checks and added no verified proposals. Median tool time was **131 ms** for rules and **10.74 s** for rules plus local review. The model used 2,075 tokens across three local calls. Both paths incurred zero third-party model API fees. Local compute and electricity are outside the fee measurement. The expanded five-PDF probe matched **32/32** field-and-page checks, including **17/17** from the three added PDFs.

```sh
uv run --locked python scripts/fetch_public_docs.py --allow-blocked schneider-470r480.pdf
uv run --locked python eval/vendor_pdf_probe.py --expect-all --allow-missing schneider-470r480.pdf
uv run --locked python scripts/fetch_public_docs.py --manifest eval/manufacturer_review_manifest.json --dest .cache/manufacturer-review
uv run --locked python eval/vendor_pdf_probe.py --manifest eval/manufacturer_review_manifest.json --root .cache/manufacturer-review --expect-all
```

When Schneider returns HTTP 403, the original probe reports the omitted file and checks the other 12 fields. The full original score was reproduced from a copy verified against the pinned SHA-256.

The UFGS 26 11 16 guide probe matched 4/4 checks after the parser learned to separate editor-note values from blank project ratings. See the [recorded guide checks](../eval/results/public-template-regression.json).

[Data provenance](DATA.md) · [Original manifest](../data/public_docs_manifest.json) · [Expanded manifest](../eval/manufacturer_review_manifest.json) · [Paired model measurements](../eval/results/vendor-pdf-hybrid.json)

## Public procurement records and forecasting

The utility schedule probe matched **14/14** checks in four structured cases transcribed from three public records. The forecasting replay uses a chronological holdout from USAID health-supply deliveries. It produced 846 forecasts across 902 eligible orders, with 98.46% upper-bound coverage at a nominal 90% setting. Whole-week point error matched the published schedule at the same granularity. The replay measures health-supply delivery history. Construction lead times and buying probabilities require their own calibration.

[Utility source records and assumptions](../eval/public-procurement/) · [Forecasting method and measurements](https://github.com/kittu181707/pharos/blob/9bff405fc900321941f6ac0d6092d190a8a3a354/docs/REVIEW_EVIDENCE.md#december-4-public-evidence-follow-up)

## Reproduce the sealed evaluation

Run from a clean checkout. The evaluator creates a separately labeled report and preserves the recorded first run.

```sh
uv run --locked python eval/prepare_round2.py .cache/round2-local
uv run --locked pharos-blind --dataset .cache/round2-local --label round2-local-replay --require-clean
```

[Full evaluation history and protocol](https://github.com/kittu181707/pharos/blob/9bff405fc900321941f6ac0d6092d190a8a3a354/docs/BLIND_EVAL.md) · [Delivered-scope and planner checks](https://github.com/kittu181707/pharos/blob/9bff405fc900321941f6ac0d6092d190a8a3a354/docs/RECOVERY_SCOPE_EVAL.md) · [Practitioner review protocol](https://github.com/kittu181707/pharos/blob/9bff405fc900321941f6ac0d6092d190a8a3a354/docs/PRACTITIONER_REVIEW.md)

The [original development evaluation](https://github.com/kittu181707/pharos/blob/9bff405fc900321941f6ac0d6092d190a8a3a354/docs/EVAL.md) is also available as a local report via `uv run --locked python scripts/render_eval.py`.
