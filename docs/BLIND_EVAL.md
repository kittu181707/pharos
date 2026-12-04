# Blind evaluation

**What it is.** 27 scenarios in 10 fictional packages (`blind/`), written and labelled by a separate author (an independent agent) who was
told the field names and decision semantics but never saw the Pharos source, tests or earlier results. 13 are `check_submittal`
(10 transformer, 3 switchgear), 8 are `decide`, 6 are `find_alternatives`. Layouts include wrong-column tables, models-in-rows catalogues,
Unit-column tables, EU number formats, short tons and lb, values only in notes, a conflicting submittal and an image-only page.

**How it was run.** Source tree clean at commit `a8e68f6`, scenarios committed, then one run with `pharos-blind`.
The result is `eval/results/blind-first-run.json` (the tool refuses to overwrite it).

## First run (frozen code)

| Kind | Scenarios fully correct | Labelled items correct |
|---|---|---|
| check_submittal | 1 / 13 | 47 / 95 |
| decide | 3 / 8 | 10 / 16 |
| find_alternatives | 1 / 6 | 15 / 24 |
| **Total** | **5 / 27** | **72 / 135** |

That is the honest blind number. It was poor.

## What the failures showed

- **Layouts, not logic.** Requirement tables with a Unit column; a Standard-design column beside the Offered one; catalogue tables with one
  model per row; wrapped table headers.
- **Number formats and units.** `1.600 kVA` / `6,0 %` (European), `4.9 short tons`.
- **Qualifiers on weights.** "maximum 3,100 kg" was compared as an exact match: two verdicts were right only by luck.
- **Tapping ranges** inside a voltage line were read as a ceiling.
- **find_alternatives** offered the buyer's own original model back, and could not read a model from a datasheet title.

## Fixes and the second score

Each fix is in git history after `a8e68f6`. Because they were made while looking at this set, **the after-fix score is not blind**.
It is a regression check (`tests/test_blind_regression.py`), kept as `eval/results/blind-after-fixes-3.json`.

| Kind | Scenarios fully correct | Labelled items correct |
|---|---|---|
| check_submittal | 12 / 13 | 93 / 95 |
| decide | 3 / 8 | 10 / 16 |
| find_alternatives | 6 / 6 | 24 / 24 |
| **Total** | **21 / 27** | **127 / 135** |

## Failures that remain (and why we did not "fix" them)

| Scenario | Disagreement | Our call |
|---|---|---|
| eskerhal-04 | Page 1 gives `1.600 kVA` and `20.000 V` with no decimal comma anywhere, so locale cannot be proven. | Refused to guess; reported "could not read reliably, confirm by hand". Conservative by design. |
| fenwick-01, kestrel-01 | Label says a section within the elevator limit clears the lift. | Pharos's rule: a section weight alone never clears an elevator; gross lift is required. We keep the rule and report `only_if`. The label author was not told of it. |
| fenwick-03, kestrel-04 | Label assumes crane-route remediation weeks are inside the route's ready date. | Pharos adds documented remediation weeks after the route is ready (conservative). Both readings are defensible; the label author flagged this as uncertain. |
| kestrel-03 | Label uses schedule keys (`expedite_arrival_week`) that are not part of the schedule format. | Out of contract; expedite options belong under `options` with a source. |

So of the six open scenarios, one is a deliberate refusal, four concern disputed lift/route semantics, and one is an out-of-contract
input. None is a hidden parsing error that we know of, but this is our reading; treat it as such.

On Nov 27 the regression rerun on Windows reproduced **21/27 scenarios and 127/135 items** with byte-preserved PDF fixtures. Git must check out PDFs as binary: newline conversion invalidated cross-reference offsets in several previously ASCII-only fixtures. The recorded first blind result and all 27 labels remain unchanged. A new generalization score still requires independently labeled, previously unseen packages.

## Wording robustness (generated, not an accuracy score)

[`eval/stress_submittal.py`](../eval/stress_submittal.py) builds one canonical transformer requirement and one offered unit, then renders both through randomly chosen independent phrasings: value-first and label-first ratings, kVA/MVA, V/kV, kg/lb/t, W/kW, `±`, `+/-`, "plus or minus", `minimum`/`not less than`/`at least`, `maximum`/`not to exceed`, thousands separators, shuffled row order. The expected verdict is computed from the canonical numbers, so a different definite verdict is an error and a refusal is counted separately. It measures whether wording changes a judgement; it is **not** a field-accuracy measure, because the template pool is ours and was extended after failures.

| Run | Items | Correct | Refused | Wrong |
| --- | ---: | ---: | ---: | ---: |
| Before the fixes (300 cases, seed 7) | 2,400 | 2,010 (83.8 %) | 101 (4.2 %) | 289 (12.0 %) |
| After the fixes (6 seeds × 200 cases) | 9,600 | 9,600 (100 %) | 0 | 0 |

Every wrong item in the first run was a maximum-type requirement read as an exact value: "Total weight shall not exceed 7,000 kg" was compared as `= 7,000 kg`, so a lighter offer was called a deviation. The same happened to the heaviest section and total losses. The fix teaches the qualifier reader "not exceed / does not exceed / not to exceed / no greater than", and also accepts `Rated power (kVA): 2,500` and clause-scoped windings such as `delta primary, wye secondary`. [`tests/test_stress_phrasing.py`](../tests/test_stress_phrasing.py) keeps a 320-item slice in the suite and fails on any flipped verdict.

## Precision when answering, separately from refusals

[`eval/accuracy_split.py`](../eval/accuracy_split.py) separates "answered with a verdict" from "declined to judge" on the frozen first run and the tuned regression run. A refusal is `needs_review`, `conflicting`, `unreadable` or no row; a separate bucket records `missing`.

| Run | Answered | Correct of those | Wrong | Precision when answering | Refused | Reported missing |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First run (frozen code) | 46 | 42 | 4 | 91.3 % | 33 | 11 |
| Tuned regression run | 84 | 84 | 0 | 100 % | 2 | 0 |

The frozen run had zero false approvals and four false alarms. The tuned 100 % is on documents the rules were adjusted against; it is not an independent accuracy claim.

## Limits

27 scenarios from one author is small. Documents are synthetic. Real public PDFs are checked only for invariants
(`tests/test_real_documents.py`: every documented value has a verified quote), not for accuracy. Re-author a fresh set before trusting any of these numbers.

## Independent Round 1: frozen result and regression

An [independent AI author](../eval/sealed/independent-round1/AUTHOR.md) prepared 29 scenarios across 12 fictional packages without access to the extractor, tests or previous results. The set was committed before scoring. The [frozen first run](../eval/results/blind-independent-round1.json) at `7f7be0d` matched **16/29 scenarios and 148/205 labeled items**. The [ruled-table regression](../eval/results/blind-independent-round1-ruled-table-regression.json) at `3d9a3bf` matched **20/29 scenarios and 179/205 items** on the same dataset hash. Both ran with clean source and zero model calls. The labels and frozen report are unchanged; the regression measures fixes made after seeing the misses.

- **Submittal checks:** 11/15 scenarios and 108/132 items on the frozen run; 14/15 and 130/132 in regression. Neither run returned a false `complies` among the labeled checks. Both wrapped multi-model catalogues now match all labels. In the remaining case (`evercrest-02`), Pharos reads the offered table but omits two requirements from the buyer's prose: primary voltage and total weight.
- **Recovery decisions:** 0/7 fully matched in either run, with item matches rising from 18/45 to 23/45. Open installation evidence kept some decisions conditional, and other mismatches concern PO-line actions, next-call ownership, and a recovery estimate for an expedite with a premium above avoided exposure.
- **Catalogue alternatives:** 5/7 scenarios and 22/28 items on the frozen run; 6/7 and 26/28 in regression. The remaining label expects confirmation for an offer with missing losses and 6.2% impedance. The stated tolerance puts the upper bound at 6.18125%, so Pharos reports a deviation. The original label and mismatch are retained.

Intermediate regressions are archived at [153/205](../eval/results/blind-independent-round1-regression.json) and [158/205](../eval/results/blind-independent-round1-regression2.json). These results cover synthetic inputs. Accuracy on previously unseen packages after these fixes still needs a new sealed run.

The follow-up handoff and wrapped-prose fixes were scored in a clean [decision-handoff regression](../eval/results/blind-independent-round1-decision-handoff-regression.json) at `a11ca3d`: **21/29 scenarios and 184/205 items** on the same dataset hash, with zero model calls. By kind: `check_submittal` **15/15 scenarios, 132/132 items**; `decide` **0/7, 26/45**; `find_alternatives` **6/7, 26/28**. There were no false `complies` verdicts among the labeled submittal checks.

The remaining decision disagreements are not a safe target for score-driven changes: `granite-01` asks for four weeks of recovery despite a later handoff deadline, while the label keeps the baseline because it meets that deadline; `hollowbrook-01` labels a switch despite no alternate overall dimensions to check against the supplied site limits; and the expedite case `ironwood-02` labels the answer and maximum-recovery fields from the best existing-order expedite, while Pharos's milestone fields report the alternate-substitution scenario and its buyer action asks for a lower premium when the sourced net benefit is negative. Several labels also expect a different PO-line action than the explicit recovery target implies. These are disclosed contract/label disagreements, not counted as passes. The two earlier catalog regressions are also retained; the 6.2% impedance value exceeds the label's own 6.18125% tolerance ceiling. A later contract-alignment rerun resolved the seven `decide` cases; see [below](#contract-alignment-regression-post-hoc).

## Procedure for the next sealed evaluation

1. A teammate who did not implement or tune the decision rules prepares new packages and expected outcomes **before seeing predictions**. Group by equipment family, source layout and package rather than renaming old files. Aim for 10–15 packages if they can be labeled carefully. Record the labeler's name/role, the signed-off input revision and the reasoning/source pages for each expected buying action separately from any model inputs. No confidential files. Do not send a label file as a tool document.
2. In a separate directory, put each scenario in its own subfolder with `labels.json` and inputs. Use the existing `blind/` formats for `check_submittal`, `find_alternatives` and `decide`; a `decide` scenario also supports `expected.buyer_action` (`ask`, `keep`, `switch`, `expedite`, `switch_and_expedite`), `buyer_plan_id`, `recommended_option_id`, `next_call_party` and `line_actions` keyed by PO-line ID. For triage without an alternate, use `kind: "assess_delivery_risk"`, a `request.json` of the tool's actual arguments, and `expected.line_actions`. Include keep-with-slack, binding expedite, valid switch, unknown approval, unreadable evidence and a cost that exceeds the contractual benefit. These are case categories, not expected answers for specific files.
3. Freeze the commit and keep labels outside the tool's retrieval paths. On the default no-model path, run **once**: `uv run --locked python -m pharos.blind_eval --dataset /path/to/sealed-packages --label independent-round2 --require-clean`. The result in `eval/results/` records the package+label content digest, code fingerprint, item and package counts, and failures; it refuses to overwrite an existing report. Crashes count as failed items. Check the recorded code state is clean. Any later tune-and-rerun is a regression run, not a new blind score.

The [submission release regression](../eval/results/blind-competition-release-regression.json) reproduced **21/27 scenarios and 127/135 labeled items**, with the same six misses recorded above.

## Public guide specification probe

[UFGS 26 11 16 Secondary Unit Substations](https://www.wbdg.org/FFC/DOD/UFGS/UFGS%2026%2011%2016.pdf) leaves project-specific power, voltage and impedance blank on pages 23 and 27. Its page 22 editor notes give a voltage example. The probe checks four fields for the absence of a binding project value. The comparison uses a synthetic supplier submittal.

| Run | Result | What happened |
| --- | --- | --- |
| [First run on the frozen buyer branch](../eval/results/public-template-first.json) | 2/4 | Pharos mistakenly returned 4,160 V and 480 V from the editor example. |
| [Regression after the fix](../eval/results/public-template-regression.json) | 4/4 | Pharos withheld all four ratings and cited the actual unfilled fields. Substitution requires a human review of the issued spec. |

Download the linked PDF and run `uv run --locked python eval/public_template_probe.py /path/to/ufgs-26-11-16.pdf`. The probe verifies the source hash. It covers one real template and supports no general accuracy claim. The first run and retest are preserved.

## Historical item audit

Run `uv run --locked python eval/audit_blind.py` on the preserved first report. Correct items take precedence. A mismatched submittal field with no returned verdict or a missing, unreadable or conflicting verdict is an abstention for this audit. All other mismatches stay in the final column. The archive has no per-item confidence probabilities.

| Tool | Correct | Abstained | Other mismatches |
| --- | ---: | ---: | ---: |
| Submittal check | 47 | 44 | 4 |
| Recovery decision | 10 | 0 | 6 |
| Catalog alternatives | 15 | 0 | 9 |
| **Total** | **72** | **44** | **19** |

All four wrong submittal verdicts were false alarms. There were zero false submittal approvals and zero incorrect unconditional `yes` date answers. Catalog recommendations had a separate failure in `garrow-02`: four returned candidates were labeled as falling short and one needed confirmation. See the script output and original archived result for model names. These counts describe the frozen historical run.

### Labelling a recovery brief with separate decisions

For a new independently labeled `decide` case, use `answer` and `max_recoverable_weeks` for the best schedule path, then `schedule_answer`, `best_plan_id` and `best_plan_recovery_weeks` to check the same plan in more detail. Use `substitute_answer` and `substitute_recovery_weeks` for substitution alone. Capture `baseline_deadline_status`, `baseline_target_status` and `baseline_slack_weeks` when the source states a deadline. Fit values are `met`, `not_met`, `conditional`, `needs_data` and `not_set`.

Score the buying decision with `buyer_action`, `buyer_plan_id` and `next_call_party`. Use `proposed_line_actions` for the schedule plan, `substitute_line_actions` for substitution alone and `baseline_line_actions` for existing orders. Each action map is keyed by PO-line ID. `plan_next_call_party` records the proposed plan’s schedule follow-up, even when the buyer should keep or withhold a purchase decision. To check what the call asks, use `next_call_contains` and `plan_next_call_contains` with short required phrases such as a quote reference, a readiness week or the missing evidence. Phrase checks ignore case and extra whitespace; they do not score equivalent wording or verify the whole question. The reviewer should assess that separately. Reports break the checks down by schedule, buying, PO actions and next call. Archived labels keep their original field semantics and remain unchanged.

### Recovery plan separation regression

The unchanged Round 1 set was replayed from clean source at `82fcd76` and the input hash stayed stable. It matched **21/29 scenarios and 188/205 labels**, including **132/132 submittal fields**. On the legacy recovery labels, **30/45 checks** matched, up from **26/45**, with **0/7 full matches**. The next-call labels matched **7/7**. Legacy labels still mix substitute and overall schedule outcomes, use the baseline action field for some proposed actions, and expect a firm switch on the incomplete Hollowbrook evidence. The report retains those disagreements.

The targeted contract tests cover the separate outcomes for Ironwood, Granite and Hollowbrook, plus the binding switchgear and rigging handoffs. They are development checks. Use the decomposed labels above for the next independent run. [Clean same-set report](../eval/results/blind-independent-round1-plan-separation-regression.json)

### Contract-alignment regression (post-hoc)

The same Round 1 set was replayed from clean source at `28f7063` after the recovery contract was aligned. It matched **28/29 scenarios and 203/205 labeled items** on the unchanged dataset hash: `check_submittal` **15/15, 132/132**; `decide` **7/7, 45/45**; `find_alternatives` **6/7, 26/28**. Decision groups were schedule **14/14**, buying **14/14**, next call **7/7** and PO actions **10/10**. The remaining miss is `larkspur-02`, where the label expects `needs_confirmation` for an offer at **6.2%** impedance but the stated tolerance upper bound is **6.18125%**; Pharos reports a deviation.

This is a post-hoc regression, not a new independent accuracy score: the labels were visible while the contract was changed. The changes are semantic, not per-case patches:

- `answer` and `milestone.max_recoverable_weeks` now report the best schedule plan; `substitute_answer` and `substitute_recovery_weeks` preserve substitution alone.
- `recommended_option_id` names only a priced expedite or combined option under review; `buyer_plan_id` carries `keep`, `substitute`, an expedite ID or a combined ID.
- Missing dimensions that the buyer's specification does not require are release checks, not schedule holds. A dated alternative route without remediation is firm; route-plus-remediation remains conditional.
- `ranking` keeps a substituted baseline line instead of asking to expedite it.

The [clean report](../eval/results/blind-independent-round1-contract-regression.json) records the commit, dataset digest and zero model calls. The frozen first run and every earlier regression remain unchanged. A new independently labeled set is still required before claiming generalization.

### Evidence audit regression

The verified replay at `fb7e7c7` matched **21/29 scenarios and 188/205 labeled items** on the unchanged Round 1 set. It matched **132/132** submittal items, with **0 false approvals**, **0 false rejections** and **10 expected abstentions** (10/132). The audit independently matched **268/268** citations by source-byte hash, role, revision, page and original text. This verifies traceability. The verdict labels appraise the assessed compliance decision separately.

| Labeled submittal evidence score | Exact verdicts |
| --- | ---: |
| 0.00 | 10/10 |
| 0.70 | 5/5 |
| 0.80 | 117/117 |

These are evidence scores and descriptive outcomes on a previously examined set. There is no empirical decision-probability calibration. Registry and vendor packet excerpts are assessed as buyer-supplied evidence. Issuer records and binding coverage require human verification.

The [first audit iteration](../eval/results/blind-procurement-evidence-regression.json) scored **183/205**. It exposed a lost citation mapping after a localized document was reopened from SQLite. The [verified replay](../eval/results/blind-procurement-evidence-verified.json) restored the five verdicts and their original source passages. Both reports preserve the historical labels and misses.

Recovery matched **30/45 labeled checks and 0/7 exact scenarios**. Ironwood-02 reports the expedite's **12 weeks of modeled recovery**, the substitute's **20-week delay**, and the **USD 12,000** shortfall as separate facts. Granite-01 reports **14 weeks of hard-deadline slack** and separately shows the requested four-week improvement. Hollowbrook-01 leaves door, overhead and floor checks open after the weight check clears. Several cases use the legacy baseline action field to label a proposed plan or a keep recommendation. The Larkspur candidate still falls short at the stated **6.2%** against the **6.18125%** upper bound; the frozen label only considered missing losses. The report retains all disagreements.

Replay with `uv run --locked python eval/audit_procurement.py`. A new independently labeled run should use the separate schedule, buyer-action, PO-line and next-call fields above. Practitioner feedback and a fresh independent buyer-decision score are pending.


### Public document follow-up and recovery replay

The [clean replay](../eval/results/blind-requirements-real-documents-regression.json) held the Round 1 score at **188/205 items** and **21/29 exact scenarios**, with **132/132** submittal items and no change to the **30/45** legacy recovery results. The [manufacturer probe](REVIEW_EVIDENCE.md#december-4-public-evidence-follow-up) separately records the initial extraction errors, the revised results and live optional model telemetry. The next independent buyer-decision evaluation and practitioner adjudication are open.

### Public utility procurement schedule checks

The [first replay](../eval/results/blind-public-procurement-schedule-first.json) matched **14/14 checks across four scenarios** from three public utility records. The transcribed inputs and source-derived expectations were committed at `f9d949f` before scoring. Pharos recovered the Harbor Springs bid lead-time gap of **119–176 weeks**, flagged Austin's normal timeline as **about 13 weeks late**, and kept Chelan's **88-week** estimate conditional on resolving procurement terms. See the [source links, inputs and assumptions](../eval/public-procurement/). This measures schedule reasoning on structured transcriptions. It does not measure document extraction, vendor selection, or the full buying decision.



### Round 2 fresh sealed recovery run

An isolated AI author prepared eleven cases from eleven public procurement and utility records. The [author freeze and provenance](../eval/sealed/independent-round2/README.md) record what the sources establish, where a counterfactual was used, and the labeling disclosure. The runner verified the author hashes before opening the frozen case inputs for scoring. The [first report](../eval/results/blind-independent-round2-first.json) ran once with `--require-clean` at `c000ad1`.

| Scope | Exact scenarios | Labeled items |
| --- | ---: | ---: |
| Recovery briefs | 2/7 | 42/48 |
| Structured delivery risk | 4/4 | 18/18 |
| Total | 6/11 | 60/66 |

On the seven recovery briefs, results were **25/29 schedule**, **14/14 buying**, **2/2 PO-line actions**, and **1/3 next-call wording**. The buying labels exercise keeping and asking under limited evidence. The dataset lacks a fully priced award decision, and nobody performed practitioner adjudication.

- Douglas asked for quote timing in general. The label expected a question naming delivery.
- The Rhode Island EXW case returned a conditional substitute outcome and led with an impedance question. The label required a data hold and a question about transit.
- Naperville, Dover, and San Antonio expected a zero-week recovery value. The brief withheld a numerical delta without a fully dated feasible substitute.

The report preserves all six disagreements. Round 1 remains separately reported, including the Larkspur impedance miss. This Round 2 result measures normalized public-record cases, with a small and narrowly scoped label set. It does not calibrate the evidence scores or establish live buying accuracy.

### Round 2 post-hoc contract regression

The first Round 2 report above remains the independent result. After reviewing its six disagreements, three contract bugs were fixed without changing the labels or case inputs. A lead time anchored “after purchase order” now counts from order placement. A quote that excludes transport and supplies no transit time is held for transit instead of being treated as an on-site date. When keeping the existing orders is the best plan, `milestone` now reports zero recovery instead of the slower substitute’s negative value or no milestone.

The unchanged Round 2 set was replayed once with `--require-clean` at `421f897` and matched **10/11 scenarios and 65/66 labeled items**: recovery briefs **6/7 and 47/48**, structured delivery risk **4/4 and 18/18**. Decision groups were schedule **29/29**, buying **14/14**, PO-line actions **2/2**, and next-call wording **2/3**. The remaining miss is Douglas: the brief asks for the quoted lead time while the label expects the word “delivery”. The labels and first report are unchanged. This is a post-hoc same-set regression, not a new independent score. [Report](../eval/results/blind-independent-round2-contract-regression.json)

```sh
uv run --locked python eval/prepare_round2.py .cache/round2-local
uv run --locked pharos-blind --dataset .cache/round2-local --label independent-round2-contract-regression --require-clean
```
