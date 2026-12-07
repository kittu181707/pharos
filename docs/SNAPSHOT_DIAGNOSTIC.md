# Read-only snapshot recovery readiness check

Point this command at one staged **offline backup file**, not a live
database, and provide the digest previously recorded in a separately
trusted backup record. Set the maximum acceptable backup age according
to your recovery policy; the command does not invent that policy.

```sh
uv run --locked python -m pharos.persistence diagnose ./archives/pharos.sqlite3 \
  --sha256 "$RECORDED_BACKUP_SHA256" --max-age-hours 24
```

Optional `--as-of` takes an ISO 8601 timestamp with a UTC offset, useful
for repeatable drills. Otherwise the command checks against current UTC.
It opens the offline SQLite file read-only and immutable and will not
migrate it, write a sidecar, copy it, restore it, or schedule/delete backups.
If SQLite WAL, shared-memory, or rollback journal sidecars are present,
it stops and asks you to stage a standalone snapshot using the existing
backup command. A concurrent change detected during the check makes
the result inconclusive.

| Report key | Distinct checks |
| --- | --- |
| `freshness` | Within limit, stale, or a timestamp in the future, using filesystem modification time. |
| `checksum` | Matches the separately recorded digest, mismatches, or expected digest was not supplied. |
| `integrity` | SQLite quick check passed, failed, or could not read the file. |
| `schema` | Current, supported older version requiring migration, unsupported version, or known version with missing required structure. |

The CLI prints JSON and exits **0** only when all four checks pass with
a current schema. It exits **1** for a result requiring review and **2**
for invalid usage. A successful readiness check is not a restore drill:
run a checksum-verified restore into a fresh path, boot a test deployment,
and verify actual recovery separately.

Filesystem modification time is not provenance. Copying or touching a
backup can refresh it without refreshing its contents; always verify
the trusted creation record or backup inventory if true backup age
matters. An untrusted party supplying both the database and its checksum
cannot establish backup authenticity. Integrity is scoped to SQLite's
quick check and known required tables/columns, not completeness of buyer
records, tenant authorization, operational monitoring, or a recovery
objective. Use a private staging directory with no concurrent writer;
the runtime checks are not a substitute for that operational boundary.
