# Review two Primavera P6 XER schedule revisions

Use consecutive exports from the same planner-verified project lineage,
with a reviewed calendar for each file:

```sh
uv run --locked python -m pharos.schedule_revision approved-R1.xer proposed-R2.xer \
  --before-version R1 --after-version R2 \
  --before-calendar approved-R1-calendar.json --after-calendar proposed-R2-calendar.json
```

Both sides use the [bounded XER importer](PRIMAVERA_XER.md). Native
project IDs, task IDs, activity codes, exact file digests and the source
rows support review. A trustworthy before/after relationship still
requires a planner to confirm which files and project lineage they are
reviewing. A project ID alone is not globally unique across P6 databases.

The JSON separates proposed additions and deletions from changes to
working-day duration and finish-to-start predecessor IDs. Source row
renumbering alone is not a change. A different numeric project ID blocks
comparisons. The same task ID with a different activity code or the same
code with a different task ID is unresolved; neither side is silently
counted as a definite addition or deletion. Dependent tasks expose
unresolved predecessor IDs. Changed schedule context, including start
or calendar properties, needs separate review. Cyclic or unsupported
source logic is rejected.

This is a read-only comparison, not a schedule transplant, synchronizer,
or date calculation. It does not infer remaps from names or dates, update
the planning case, compare Microsoft Project XML revisions, reproduce all
P6 scheduling logic, or detect changes outside the supported fields. An
item called unchanged matched only the supported comparison fields. Use
the native planner tool for the authoritative baseline and any eventual
application or round trip.
