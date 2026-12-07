# Typed MCP outputs in the procurement recovery workflow

The MCP registry advertises concrete output fields for contribution comparison,
submittal checks, alternative search, consequence screening and recovery
briefs. On success, clients receive an object in `structuredContent` that
conforms to the registered `outputSchema`. Its content remains available in
the legacy JSON text block for older clients. The output field names, versions
and upgrade criteria have not changed.

The local runtime regression uses the Python MCP SDK over actual stdio
and authenticated loopback HTTP. It uploads revision A, applies revision B
against the expected version, restarts the process against the same database,
replays the exact idempotent revision and rereads the case. The active
submittal and source citations point to revision B; the history retains both
versions. A stale update is rejected and does not change the active revision.
A separate two-process shared-database regression verifies that two valid
competing updates against the same expected version do not both advance
the case and that reads and receipts survive a restart.

This checks local protocol and persistence behavior with synthetic plans.
It does not indicate public deployment, validation in Kaya Amber or
approval of any procurement decision.
