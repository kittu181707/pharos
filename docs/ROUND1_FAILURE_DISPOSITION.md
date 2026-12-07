# Round 1 replay and failure disposition

**Partial.** The checked-in historical fixture can be replayed, but its
digest does not match the digest embedded in either historical report.
This replay is not a fresh blind result or evidence that all historical
failures are resolved. No prior report, fixture or label was changed.

## What was replayed

Read-only fetches of GitHub commits
`7f7be0d14336d03394f12bd9493b758c72a1c967` (first report) and
`28f70631299c6c9b724c3926eb12aa28591ac963` (retained regression)
both resolved `eval/sealed/independent-round1` to Git subtree
`60d3179741794bbf4489ccea3e82049172d8ec67`. An archive of that
subtree had 135 files, all byte-identical to the local tracked fixtures.

Both the first report's checked-in evaluator and the current evaluator
hash the files under scenario directories containing `labels.json`.
In sorted scenario/file traversal, they append each UTF-8
dataset-relative POSIX path, a NUL byte, then the raw SHA-256 digest of
the exact file bytes to an outer SHA-256. Root-level author and index
files are outside the digest. The resulting archive digest was
`049bcf2ddc4a396483a5e0074ee51f1cbcf0c93343e7875a3c428127f717db38`,
but both retained reports say
`84c603a3a982581ab024aa8580c6559894d8b8f2d393b56ba5e2a0297eed3415`.
The historical run inputs that produce the reported hash have not been
recovered; identical-input comparison is not established.

## Recorded outcome

| Report | Scenario checks passed | Field/item checks passed | Scope |
| --- | ---: | ---: | --- |
| Original historical run | 16/29 | 148/205 | Published historical record |
| Historical contract regression | 28/29 | 203/205 | Published historical record |
| Archived Git fixtures, integrated-source snapshot | 26/29 | 201/205 | Current diagnostic; different input digest |

The exact scenario/check keys and expected values match across the three
reports. The [comparison utility](../eval/round1_failure_disposition.py)
retains every original failed check and every new mismatch. Of 57 original
failed checks, 55 pass on the archived checkout and two are the same
Larkspur-02 classification deltas. Two checks which passed in both
previous reports mismatch the current labels. These are observations, not
attributed improvements on the original runtime inputs.

- **Larkspur-02:** The synthetic spec (`spec.txt`, p. 1) says
  “Impedance: 5.75 % (tolerance +/-7.5 %).” The synthetic RV-1500-C
  sheet (`datasheet-4.txt`, p. 1) says “Impedance: 6.2 %.” The relative
  upper boundary is exactly 6.18125%. Actual `find_alternatives` returned
  `falls_short` with the impedance deviation and retained `missing`
  losses as a separate open point. In-memory variations of the same packet
  at 6.18124%, 6.18125%, and 6.18126% returned compliant, compliant, and
  deviating impedance respectively; only the last was `falls_short`.
  Losses remained missing for all three, so the others still needed
  confirmation. The historical expected lists remain unchanged.
- **Brindle-03:** Actual `check_submittal` retained a provisional 17.4 kW
  supplier value and returned `needs_review`, not labeled `missing`,
  citing “Note 3: Total losses at rated load shall not exceed 18 kW.”
  (`spec.pdf`, p. 1). This is a footnote review hold, not confirmation
  that the supplier's figure satisfies the note.
- **Flint-03:** Actual `check_submittal` retained a provisional 2,000 A
  supplier value and returned `needs_review`, not labeled `missing`,
  citing “Note 1: Continuous current rating shall be at least 2,000 A at
  40 C ambient.” (`spec.pdf`, p. 1). The numerical match is not an
  ambient-temperature qualification.

To reproduce the current-fixture diagnostic from a checkout, call
`pharos.blind_eval.run` on `eval/sealed/independent-round1`, serialize
the result to a **new** report outside the historical results, then run
`python eval/round1_failure_disposition.py FIRST RETAINED REPLAY`.
The utility explicitly reports `comparable_same_dataset: false` on
different hashes; a matching scenario/check key cannot bypass this warning.
