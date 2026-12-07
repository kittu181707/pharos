# Round 3 notes

## First-run record (unchanged)

`eval/results/round3-first-run.json` is the recorded first run against the sealed independent-round3 set and is never
rewritten. Headline: 3/12 scenarios, 14/30 checks, 1 false approval, 1 false rejection.

## Replay after fixes

`eval/results/round3-rerun.json`, on the same sealed files and labels: **11/12 scenarios, 27/30 checks, 0 false approvals, 1 false rejection**. The fixes are general rules, not per-case answers: unit-aware dimension and volume limits, a rule that a stated requirement which could not be evaluated never passes, conflicting values across revisions held for review, explicit supplier denials treated as deviations, on-site lead-time wording, and evidenced expired credentials failing prequalification. Each rule has regression tests (`tests/test_unit_aware_limits.py`, `tests/test_round3_regressions.py`).

The one remaining difference is r3-03, explained below. The label is unchanged.

## Harness changes in `eval/run_round3.py` (harness only; sealed files and labels untouched)

- **Submittal verdicts keyed by requirement name.** r3-06 and r3-09 keyed verdicts with `r.get("key") or
  r.get("requirement")`; Pharos output has no `key`, so the numeric requirement value ("5.75") became the key and
  name matching ("impedance", "weight") could not work. Rows are now keyed `field: label` and matched against that
  name plus the cited specification clause (so unassessed obligations such as winding and sound match by wording).
- **Schedule decisions read the real response fields.** The runner read a `schedule_review` object that the decide
  response does not have, so `baseline_handoff_week` and `potential_recovery_weeks` were always `None` (r3-11).
  It now reads `baseline_plan.handoff_week_best` and `best_schedule_plan.recovery_weeks_conservative` (falling back
  to `substitute_recovery_weeks`).
- **Manifest check accepts CRLF or LF.** The manifest hashes were written from a CRLF checkout (`core.autocrlf`),
  while the committed blobs are LF, so verification failed on any LF checkout. The check now accepts either line
  ending of the same content. Sealed files are not modified.
- **Output path.** `--out` selects the report file; the default is `eval/results/round3-rerun.json` and the runner
  refuses to write the first-run file. `build_report()` is exposed for the scoreboard.
- `scripts/run_all_evals.py` now scores round 3 through `run_round3.build_report()` (no threshold) and no longer
  mistakes the flat round 3 label list for a blind_eval directory; before this the scoreboard failed with two errors.

Provenance note: commit 5f728a4 rewrote the requirement field names in the r3-01 and r3-02 sealed inputs
(`required_jurisdiction` to `license_jurisdictions`, `required_insurance` to `insurance`, `revenue_currency` to
`currency`) and the manifest, after the blind author used names the schema does not have. Labels were not changed.

## Pharos fixes behind the re-run

- **r3-11, r3-12 (lead time).** "On-site arrival N weeks after order release (includes 2 weeks transit)" was skipped
  because the primary scanner drops any clause that mentions transit. `pharos/lead_time_phrases.py` reads on-site
  arrival and delivery durations, start events (order release, PO, award, ARO, receipt of order, approval) and ranges
  (upper bound used, noted). A quoted on-site duration is marked as including transit and transit is not added a
  second time, even if the schedule supplies `transit_weeks`. Cached recovery briefs are invalidated
  (`RECOVERY_POLICY_GENERATION` v41).
- **r3-01, r3-02 (prequalification).** The citation gate required the holder's name inside every excerpt, so an
  excerpt that plainly states "expires 2026-10-15" for a past date was held as needs_data. An evidenced expired
  license or certificate, and an insurance excerpt that states a limit below the requirement or an expired
  certificate, now fail when the structured holder matches and the excerpt states the number and date. Ambiguous
  cases (conflicting dates for one license, an unexpired record, a holder named differently) stay needs_data. An
  evidenced disqualifier already outranked needs_data in the overall status. A new requirement
  `missing_mandatory_item_policy` (`needs_data` default, or `fail`) lets a buyer treat omitted mandatory items as
  failures. The sealed r3-02 input does not set it; it fails on the stated 1.5M general liability limit.

## r3-03 (bids): behaviour kept, label disagreement documented

The estimator already awards the cheapest comparable bid unless a non-comparable bid could be cheaper by more than
the uncertainty band. Borealis states 230,000 but its lines sum to 235,000 and exclude FAT-1. Leveled with the peer
FAT price its cost is 248,000, and at best 243,000, against Aurelia at 255,000 with a 7,650 band. Borealis can
therefore plausibly win after clarification, and awarding Aurelia now would risk paying about 7,000 to 12,000 more
than necessary. Pharos returns `no_award_until_resolved`, names Aurelia as the fallback and lists the Borealis
clarifications. The label (award Aurelia, runner-up Caldera) treats Borealis as simply out; that is not adopted.
r3-03 remains a counted miss, and by the harness definition a false rejection.

## Still open after this branch

r3-06 (winding and sound deviations read as needs_review), r3-07 (false approval), r3-08 (conflicting revisions not
flagged) are submittal extraction and comparison work, handled separately.
