# Concurrent MCP workers sharing a local SQLite file

The single-host regression starts two distinct authenticated Pharos MCP
processes on loopback. The same authorized synthetic tenant connects to
each process using the same protected state directory and SQLite file.
A third SQLite connection briefly holds a write reservation while
both client threads start. It then releases the reservation so the
workers can compete normally. The test does not assert which process wins.

```sh
uv run --locked pytest -q tests/test_mcp_shared_sqlite_processes.py
```

The test verifies that:

- Concurrent copies of the same keyed creation return the same original
  recovery brief and produce one decision, one receipt, and two uploaded
  document rows.
- Competing valid revisions starting at the same version produce one
  version-2 decision. The other returns `CASE_VERSION_CONFLICT`, with no
  successful payload and no unreviewed automatic retry. The losing
  revision adds neither a document row nor a receipt.
- Each response can be replayed through the other worker. Following a
  confirmed graceful worker shutdown after completed requests, the surviving worker can still replay; a fresh
  worker later opens the same file, returns both original responses, and
  reads the committed case history. A read-only integrity check and exact
  row counts confirm the persisted state throughout.

This is a same-machine, shared-file check for one legitimate test tenant.
It complements the backup/restore drill but does not restore a snapshot.
It does not establish production capacity, load balancer failover, maximum
lock wait, forced termination mid-transaction, distributed consistency,
multi-host or network-filesystem support, or hosted service availability.
