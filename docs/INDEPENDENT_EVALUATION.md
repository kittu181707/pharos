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

## External access and data still needed

**Delivered orders.** The December 7 public-source check found no reusable
construction electrical-equipment dataset with a verified join between
purchase-order lines and actual receipt observations. The [MSEDCL transformer
tender](https://www.mahadiscom.in/supplier/wp-content/uploads/2023/08/FILE_MMD_T-HTM1-05_0823_version_2_1690972051612-2.pdf#page=25)
illustrates a receipt template and ERP capture, not a populated receipt
dataset. The [Portland publication mapping](https://www.portland.gov/business-opportunities/ocds/pdx-ocds-publication-policy)
distinguishes its published due date and invoice-based completion status
from a receiving record. Do not substitute an award, due, invoice, or
planned completion date for observed receipt.

A usable private evaluation needs a permitted de-identified join with order
and line IDs, equipment family, region, order date, first observation date,
actual delivery/receipt dates and quantities, partial versus final delivery,
and optional contemporaneous quote and observation date. Record source
lineage and any left/right censoring. Keep original records and labels out
of this public repository.

**Amber.** The [official challenge page](https://kaya-ai-grand-challenge.devpost.com/)
and [rules](https://kaya-ai-grand-challenge.devpost.com/rules) document the
MCP integration goal. The December 7 public review did not identify a
challenge-issued workspace or documented client enrollment plus specific
transport/auth settings. A real compatibility test needs access authorized
by the workspace owner and client configuration supplied through an approved
channel, not credentials posted on a public issue. Local SDK and HTTP
replays are not a substitute for an Amber call.

**Production and independent assessment.** A target deployment is needed
to verify durable storage, TLS, authentication, backup restore, concurrency
and operating objectives. A separate adjudicator must supply reviewed labels
for the sealed holdout; existing benchmark replays are not a substitute.
