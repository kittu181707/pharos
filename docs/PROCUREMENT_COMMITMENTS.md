# Local PO commitment revision ledger

This opt-in local CLI persists dated PO updates, with atomic reassessment of the common-handoff schedule on each accepted event. It does not monitor email, contact suppliers, validate claimed source authenticity, or edit an external schedule.

```sh
uv run --locked python -m pharos.procurement_commitments register planning.db baseline.json
uv run --locked python -m pharos.procurement_commitments record planning.db update.json
uv run --locked python -m pharos.procurement_commitments status planning.db case-A
```

Register a case with `case_id`, immutable `po_lines` (each has `line_id` and `baseline`), and `post_handoff_weeks`; optional required and recovery weeks use the existing sourced joint-handoff format. All weeks use one project calendar and origin. Repeat registration with identical data is safe.

For an event, record the time the update was **observed** with its UTC offset and retain a source identifying the vendor's original message:

```json
{
  "case_id": "case-A",
  "event_id": "mail-revision-29",
  "line_id": "PO-037",
  "observed_at": "2026-12-07T15:00:00+05:30",
  "readiness": {
    "week": null,
    "source": "Supplier email, Dec 7: week withdrawn pending release approval"
  }
}
```

Events are immutable and duplicate submissions of the same event are idempotent. Timestamps are normalized to UTC; two different events for the same PO line and instant conflict. An older out-of-order event is saved but cannot supersede a more recent update. An explicitly withdrawn week remains undated and cannot recover a superseded date. Open conditions follow the existing conditional-scenario rules. SQLite is local storage here, not a multi-tenant authorization boundary, durable hosted deployment, automatic vendor data feed, or backup service.
