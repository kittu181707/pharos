# Labeled procurement tool coverage

[Coverage report](../eval/results/tool_coverage.json) lists every tool from the
live MCP inventory and measures only checks already labeled in retained
reports. It is a descriptive, **nonblind** review, not a new holdout or an
expert validation. The same case can appear in more than one run, so the
runs and their denominators are deliberately not pooled. The historical
`decide` case kind calls the shared application core used by the MCP
`recovery_brief` tool; it is not a protocol test.

| Retained input | Delivery-risk checks | Recovery checks | Submittal checks | Alternatives checks |
| --- | ---: | ---: | ---: | ---: |
| Track 03 public records, original first run | 23/23 | 24/27 | — | — |
| Same nine Track 03 records-based scenarios, current deterministic replay | 23/23 | 27/27 | — | — |
| Round 1, original first run | — | 18/45 | 108/132 | 22/28 |
| Round 2, original first run | 18/18 | 42/48 | — | — |

The public Track 03 replay covers **2 of 14 tools**, and the report set
collectively contains labels for **4 of 14**. The other 10 have zero labeled
coverage in this report, not 0% or 100% accuracy. Checks, cases and source
packages are separately counted. Examples drawn from the same source record
are not independent outcomes. No coverage for hosted services, live buyers,
company authorship, or unseen natural formats is inferred.

For categorical outputs, each matrix cell counts a retained expected and
observed category pair. JSON strings are quoted; special tokens distinguish
a null result, an execution failure or an invalid categorical type. Explicit
deferrals (such as `needs_dates`, `needs_data` or `ask`) are measured
separately from output nulls and tool failures. A conditional result is not
automatically a deferral. Example: the historical public recovery run
correctly used `ask` for both checks where it was expected but used it once
where another buying action was labeled; the replay matched all labeled
buying actions. This describes agreement with retained labels, not the value
or safety of a live transaction.

Numeric errors are reported only over available expected and observed
numbers and do not replace the historical check's tolerance or result.
Set reports are counts of matched, missing and unexpected members, never
guessing a true-negative population. Phrase checks preserve the source
report's Boolean result; the audit does not invent phrase classes. Error
taxonomy labels are observed symptoms, not diagnoses.

## Reproduce or regenerate

Aggregate the published inputs exactly:

```sh
uv run --locked python -m eval.tool_coverage \
  eval/results/blind-track03-public-records-first.json \
  eval/results/track03-public-records-postremediation-replay.json \
  eval/results/blind-independent-round1.json \
  eval/results/blind-independent-round2-first.json
```

To make a new deterministic public replay, use
`python eval/prepare_track03.py <new-case-directory>` with the locked
Python environment. This refuses a changed frozen manifest. Disable model
review and run `pharos-blind --dataset <new-case-directory> --label
<new-label>`; use a new output label and leave all retained reports intact.
The [included replay](../eval/results/track03-public-records-postremediation-replay.json)
was run on a stable but modified remediation checkout: its reported checkout
HEAD is the base, not the tested tree. Its per-file fingerprints identify the
source inspected; both dataset and source were unchanged during that run.
The report stores a SHA-256 of each input and its reported source-fingerprint
list when available.
