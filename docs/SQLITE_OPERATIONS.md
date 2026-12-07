# Private SQLite operations

For a persistent single-host deployment set `PHAROS_DB` to an absolute path on a durable, writable local disk or container volume. Confirm the volume outlives container replacement; changing the environment variable alone does not make an ephemeral hosted disk durable. SQLite is suitable for this deployment shape, not separate serverless instances with independent files, or an unvalidated network file share. PostgreSQL and multi-host failover are not provided.

Use a versioned snapshot before an upgrade. Schema migration from an unversioned database preserves existing rows and updates SQLite's `user_version` inside a write transaction. A newer schema or missing required columns is rejected rather than silently initialized. Writes that merge project inputs or check duplicate document revisions are serialized across processes sharing the same file; request-level transactions still roll back as a unit.

```sh
uv run --locked python -m pharos.persistence backup /durable/pharos.db /backups/pharos-2026-12-07.db
uv run --locked python -m pharos.persistence verify /backups/pharos-2026-12-07.db
uv run --locked python -m pharos.persistence restore /backups/pharos-2026-12-07.db /durable/pharos-restored.db
```

The verify and restore commands also accept an optional `--sha256` argument for checking against a digest stored separately. The snapshot command verifies the SQLite structure and checks it using `PRAGMA quick_check`. It writes a consistent copy using SQLite's backup API, not a raw copy of a database file that might still have WAL writes. It reports schema version, row counts and a SHA-256 digest of the resulting copy. Backups and restores require a new destination in an existing directory that supports hard links. They do not overwrite a live database. A backup made during a write captures committed state, not uncommitted records.

**Restore drill:** stop private deployment workers, verify the backup, restore to a different durable path, point a test deployment at the restored file, and check a known case, historical decision and cited document page. Restart the production deployment pointed at the restored copy only after those checks; keep the original until the rollback window passes. Operator-controlled scheduling, external off-host backups, documented recovery objectives, and operational alerting are deployment responsibilities, not implemented by this command.

A snapshot contains uploaded private documents, decisions and case data. Keep it in an access-controlled directory or encrypted volume and transfer it only through an authorized channel. The CLI does not upload, encrypt or publish snapshots.
