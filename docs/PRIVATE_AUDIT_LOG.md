# Optional private API audit file

On a local POSIX deployment, an operator can set
`PHAROS_PRIVATE_AUDIT_PATH` to an absolute path in a pre-created service-owned
directory with mode 0700. The API appends one JSON event before each
authenticated private API operation it admits. If that event cannot be
persisted, the operation receives 503 without starting. The service appends
a correlated status event once the operation finishes. If a post-response
write fails, the admission remains on disk and a generic service error is
logged; this does not reverse or invalidate a response already sent.

Events include an opaque request ID, a hashed principal, UTC timestamp,
method, broad operation group, phase, and response status when present.
They do not include case IDs, paths, headers, query strings, document
details or request bodies. Hashing is pseudonymization, not anonymity.
Liveness/readiness probes, rejected unauthorized calls, and the separate
MCP transport are outside this optional case-API audit.

The application uses only append-mode local writes to a service-owned
private regular file, syncs writes and checks the parent directory.
It cannot stop an administrator from altering the file; this is not a
tamper-proof log, external log service, automated rotation, retention
policy, or production compliance finding. Operators still need to
restrict access, monitor capacity and handle secure retention.
