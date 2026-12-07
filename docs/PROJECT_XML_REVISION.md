# Review two Microsoft Project XML revisions

Use reviewed Microsoft Project XML exports from the same verified
project lineage. This mode is separate from the default P6 XER comparison:

```sh
uv run --locked python -m pharos.schedule_revision approved.xml proposed.xml \
  --format project-xml --before-version R1 --after-version R2 \
  --before-calendar approved-calendar.json --after-calendar proposed-calendar.json
```

The review files are plain Pharos calendars: for example,
`{"weekdays":[0,1,2,3,4],"shutdowns":[]}`. Existing XML import rules still
apply: UTF-8, a supported project namespace, whole working-day task durations,
and internal finish-to-start, zero-lag links. Existing exclusions for
assignments, constraints, custom task calendars, and progressed/manual
tasks still apply. The XML importer does not interpret the native calendar.

The comparison requires a matching, nonzero project GUID on both exports,
and matches tasks only when both their exact numeric UID and task GUID
agree. Missing project GUIDs hold the whole comparison. Missing task
GUIDs, reincarnated UIDs, or changed UID for a retained GUID create explicit
unresolved mappings, including applicable dependent tasks. If missing
identity on the opposite side could explain an apparent addition or
deletion, that row remains unresolved rather than classified as definitive.
Exports without GUIDs are not silently matched by name or list position.

The report preserves exact file hashes and task UID citations, and shows
changes to imported durations, predecessor IDs, reviewed-calendar settings,
project start, hours, and calendar UID. A changed XML calendar subtree is
flagged through a structural fingerprint, not interpreted as a proven work
calendar change. Formatting can trigger a conservative calendar hold.
Native project identities are not globally authoritative across cloned
exports; the planner still needs to verify lineage separately.

This is bounded review, not an enterprise sync or a native MPP operation.
It does not move dates, change a baseline, import progressed project work,
compare every Microsoft Project XML field, or map XER to Project XML.
The test fixture is synthetic data in the supported XML format, not an
independent native-tool export or round-trip certification.
