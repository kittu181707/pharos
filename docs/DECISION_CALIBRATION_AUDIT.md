# Offline decision probability audit

Pharos's evidence coverage and extraction confidence are **not probability
estimates**. This audit does not consume them, assign new probabilities, train
a model, or change any procurement decision. It compares separately supplied
event probabilities and adjudicated binary outcomes under the same stated
constraints.

```sh
uv run --locked python -m eval.decision_calibration probabilities.json adjudication.json \
  --output new-report.json
```

The output path must not already exist. Both input JSON objects require the
same `cohort_id`, `cohort_kind`, and `event`. The event is
`eligible_to_approve_under_stated_constraints`. For real evaluation only,
use `adjudicated_evaluation` and the actual separate producer and adjudicator.
For tests, use `synthetic_harness_validation`; do not represent a test fixture
as independent.

| Manifest field | Probability input | Adjudication input |
| --- | --- | --- |
| `provenance` | `producer`, `probability_method`, `artifact`, `constraints` | `adjudicator`, `label_method`, `artifact`, identical `constraints`, Boolean `independence_declared` |
| `rows` | each: `id`, `probability` (number 0–1, or null to abstain) | each: `id`, Boolean `eligible`, Boolean `critical_if_incorrectly_approved` |
| Other | mandatory `approval_threshold` strictly between 0 and 1; optional `constant_baseline` | none |

Approval at or above the supplied threshold is the evaluator's classification
rule, not an operational authorization. Severity is declared only for
ineligible labels. A constant baseline requires `probability`, an `origin`
and `fixed_before_label_access: true`; it is compared on the same
nonabstained cases, never fitted to this cohort. Choose the threshold and
baseline before label access. Keep data private: reports echo provenance text
and hashes of input files, but no individual case IDs. Use neutral artifact
and cohort references when the report will be shared.

The loader rejects duplicate or unmatched IDs rather than silently reducing
the denominator. It requires identical stated constraints and, for asserted
independent evaluation, different producer/adjudicator and artifact
attribution. These checks are **not proof of independence**. Freeze outcomes
and predictions, have a qualified reviewer adjudicate risk severity without
seeing the predictions, and document possible duplicated procurement records
or other correlations before interpreting the report.

The report separates abstention from a negative classification and identifies
abstained and incorrectly approved critical negatives. It shows the
critical-false-approval denominator both over all adjudicated critical
negatives and over only scored critical negatives. Brier and log loss are
computed only for cases with a supplied probability. A wrong 0 or 1 is
reported as unbounded log loss rather than silently clipped. Equal-width
bins always show sample counts, but suppress normalized rates/gaps below
five cases. Expected calibration error (ECE) is omitted unless at least
twenty cases are scored and all occupied bins have at least five cases.
These are descriptive summaries, not certification, confidence intervals,
or proof of calibration. Zero approved cases or zero critical labels gives
an undefined corresponding rate, not an asserted zero risk.

## Synthetic check only

The [synthetic smoke](../eval/results/decision_calibration_synthetic_smoke.json)
uses the six explicitly nonindependent cases in the [unit fixtures](../tests/test_decision_calibration.py).
It exercises four scored cases, two abstentions, one intentionally critical
false approval and a deliberately wrong certainty. ECE is correctly omitted.
This checks accounting and failure paths, not model quality. No external
adjudicated cohort or independently generated set of procurement probabilities
was available for the run; checklist calibration and false-approval
acceptance remain unverified.
