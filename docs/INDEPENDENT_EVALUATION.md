# Independent evaluation handoff

Regression fixtures, site smoke tests and contract checks are useful engineering gates, but they are not independent evidence that procurement decisions are correct. Do not conflate a passing CI run, a recovered review lead, or evidence completeness with a calibrated decision probability.

## Prepare data without contaminating development

1. Have someone who did not write the rules select natural supplier documents, delivered orders and negative cases. Keep confidential client material out of the repository and public model calls. A private target may use anonymized and authorized records only.
2. Keep the inputs and reference decisions separate. Have qualified reviewers label scope, applicable standard edition, supported requirements, observed delivery dates, and expected abstentions; independently reconcile disagreements. Record the applicable jurisdiction, units and source location. If the reviewers cannot agree, retain the unresolved case explicitly.
3. From the private evaluator's machine, record a manifest **outside** the corpus directory:

   ```sh
   python eval/holdout_manifest.py seal /private/holdout /private/holdout-manifest.json \
     --known-corpus samples --known-corpus eval/sealed
   python eval/holdout_manifest.py verify /private/holdout /private/holdout-manifest.json \
     --known-corpus samples --known-corpus eval/sealed
   ```

   The manifest records artifact hashes and reports exact-byte overlap, altered, missing, and additional files. Hashes alone cannot detect re-encoded or paraphrased duplicates; the evaluator must check source lineage separately. Don't commit the manifest or real data to a public repository without authorization.

## Report rather than tune the holdout

- Report per-tool outcomes, sourced coverage, critical false approvals, correct and incorrect abstentions, and error examples. `eval/issue_taxonomy.py` can summarize observed symptoms from an existing report; it does not establish their causes or rewrite labels.
- Forecasts need real order, delivery and observation dates plus source provenance. Compare against supplier quotes observable at order time and the historical/category median, using chronological replay. Include MAE, median signed error, achieved prediction-interval coverage and subgroup sizes; abstention does not count as a successful prediction.
- Compare deterministic, model-only diagnostic and evidence-verified hybrid runs on the *same* inputs. Report wall latency, hardware, memory, token counts, failures and API fees separately. Review leads are not authoritative outputs.
- Freeze the acceptance thresholds before revealing the holdout results. Don't relabel cases or change the thresholds to make the results look better. For fixes used to learn from the holdout, report a regression and ask the independent evaluator for a new hidden set.

There is no independent sign-off or target-domain accuracy claim in this draft. Actual Amber interoperability, hosted tenant durability and production load also require separate authorized environments and tests.
