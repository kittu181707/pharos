# Replaying reviewed supplier commitments

Use the local SQLite commitment ledger to reconcile a reviewed file of
supplier updates and inspect earlier observation cutoffs. Do not feed
unreviewed message text directly into this command.

```sh
uv run --locked python -m pharos.procurement_commitments record-batch planning.db reviewed.json
uv run --locked python -m pharos.procurement_commitments status planning.db case-A --as-of 2026-12-07T15:00:00+05:30
```

The batch file has a `case_id` and a `revisions` array of up to 1,000
same-case single-event records. Check each event's `inserted` result;
duplicate event IDs with identical contents are no-ops. Reusing an ID
with changed contents, an unknown case/line, or an incompatible same-line
timestamp rejects the entire batch, including events before that failure.
A successful batch returns one post-batch planning assessment. Single
updates and previously stored records still work without changes.

An event optionally includes a reviewed `status`:

- `committed`: a sourced date for the full line and no unresolved conditions.
  This represents the recorded statement, not independent supplier verification.
- `conditional`: a proposed week with sourced, open conditions. The
  assessment treats it as a what-if, not a guarantee.
- `partial`: a partial shipment or otherwise incomplete commitment.
  A supplied week stays in the source event, but the full line is undated
  in the joint handoff calculation and does not fall back to its old date.
- `withdrawn`: no week; the previously active date is not reused.

Without an explicit status, legacy dates are labeled `stated_date`,
`conditional`, or `undated` using their stated readiness. The
`active_line_status` map covers revised lines, not unchanged baseline lines.

The cutoff is inclusive and normalized to UTC. `status` without a cutoff
uses the latest observation on each line. A historical report is a
reconstruction against today's ledger using claimed observation dates:
backfilled events can change it, and the immutable registered planning baseline
has no effective timestamp. It is not a historical copy of what the system
stored or knew. The workflow does not poll suppliers, verify message senders,
handle quantity-level shipping plans, or synchronize with an enterprise
scheduler. Any supplier updates and ensuing planning changes still require
buyer review.
