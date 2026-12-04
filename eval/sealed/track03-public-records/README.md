# Track 03 public-record holdout

Nine new scenarios use five public purchasing records: two Newark transformer lots, two Greenville Utilities bid tabs, a Town of Landis substation bid tab, and Dothan's emergency transformer purchase summary. [The dataset](cases.json) records the publisher URL, original PDF checksum and page/row for each source. It includes the normalized inputs, rationale, and hand-calculated or evidence-based expectations for each scenario. No confidential data or published award recommendation is passed to a tool.

Pharos `v0.2.0-kaya-track03` (`f98ebac`) was tagged before these scenarios were assembled. The same assistant that reviewed Pharos authored this holdout. The public records provide independent source facts; the scenario labeling is not independently authored or practitioner-adjudicated. The inputs and labels were committed and checksum-frozen before the first prediction. No engine changes were made for the evaluation.

- Five cases exercise `recovery_brief` on short normalized transcriptions, including a priced substitution, an unbounded lead time, an unconfirmed quote clock, a delivery range that straddles a deadline, and an explicitly undated offer.
- Four cases exercise `assess_delivery_risk` on structured PO lines, including a second controlling line, missing dates and an exact deadline. Related scenarios reuse a source, so the nine cases are not nine independent procurements.

The cases check schedule arithmetic, evidence holds, and scenario-level buying guidance. They do not measure extraction from the original PDFs, historical award accuracy, actual arrival dates, or new-input accuracy across the full suite. Dates and deadlines introduced for the modeled cases are marked as assumptions; a bid comparator is not presented as an actual existing order.

```sh
uv run --locked python eval/prepare_track03.py .cache/track03-holdout
uv run --locked pharos-blind --dataset .cache/track03-holdout --label track03-public-records-local-replay --require-clean
```

Use a new destination and label for each replay. Preparation verifies the checksum, and the evaluator checks that the prepared inputs and source do not change during scoring. Labels are kept outside tool requests. The original PDFs remain with their publishers; a replay does not download them.
