# Local Primavera P6 XER planning import

This CLI accepts a conservative subset of one Primavera P6 project in an XER text export. It applies Pharos's finish-to-start network logic, not Primavera's full scheduling engine.

```sh
uv run --locked python -m pharos.procurement_planning xer-review-info plan.xer
uv run --locked python -m pharos.procurement_planning primavera-xer plan.xer \
  --reviewed-calendar reviewed-calendar.json
```

Both commands default to UTF-8 (a BOM is permitted). For a known Windows-1252 export, add `--xer-encoding cp1252` to both. Files and calculations stay local. The review-info command shows the selected calendar ID, its payload hash, project planned start and exported work hours per day; it does **not** approve or decode the calendar.

Before importing, inspect the actual calendar in P6. Confirm the workweek, dated shutdowns, exported day length and common daily shift start. Supply a separate reviewed calendar JSON with these keys:

- `calendar_id` (string): reviewed ID from the export.
- `calendar_payload_sha256` (string): reference hash for the trimmed, decoded `CALENDAR.clndr_data` field, UTF-8 encoded. This binds the review to that payload; it does not verify the human-supplied working days.
- `workday_start_local` (e.g. `"08:00:00"`): reviewed local shift boundary, without an offset.
- `source`: traceable name for the calendar review; e.g. reviewer and approved calendar export reference.
- `calendar.weekdays` (0 Monday through 6 Sunday) and optional `calendar.shutdowns` (ISO dates), from the review.

The accepted subset uses an unstarted, unconstrained project beginning at a reviewed working-day boundary; whole-day original/planned durations in `TASK.target_drtn_hr_cnt` divided by the referenced calendar's exported `day_hr_cnt`; zero-duration milestones; and internal, zero-lag finish-to-start `TASKPRED` links. The calendar must be the one referenced by both the project and its tasks. As in the rest of the network planner, a finish date is an exclusive next-working boundary. Task, relationship and selected calendar row references, task codes, source file SHA-256, and the review source appear in the result.

The importer rejects resource definitions/assignments, non-zero lags, other dependency types, task constraints, progressed activities, fractional durations, multiple projects, mismatched/inherited/resource calendars and populated tables outside the documented subset. Planned task start/end values and P6 computed dates are not copied as activities' date constraints. P6 calendar exceptions and shift patterns are not automatically interpreted. Mixed shifts, leveling, history and cross-project portfolio logic are out of scope. This is read-only, not an XER writer, native P6 round-trip or a claim of parity with P6 date and critical-path calculations.

Validation uses an original, synthetic export-shaped fixture in `tests/fixtures/procurement_synthetic_unstarted.xer`, modeled on Oracle's published mapping. It covers the happy path and explicit rejection cases, not a live P6 lab or a licensed native export corpus. See Oracle's [project](https://docs.oracle.com/en/industries/construction-engineering/primavera-p6-project/26/p6-xer-proj/project-projects-97885a.html), [activity](https://docs.oracle.com/cd/G48897_01/English/Mapping_and_Schema/xer_import_export_data_map_project/97906.htm), [relationship](https://docs.oracle.com/en/industries/construction-engineering/primavera-p6-project/26/p6-xer-proj/taskpred-activityrelationships-97914a.html), and [calendar](https://docs.oracle.com/cd/G18294_01/English/Mapping_and_Schema/xer_import_export_data_map_project/97869.htm) mappings.
