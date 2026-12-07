# Private HTTP mode

The open demo is not a private upload or document store. Do not upload confidential documents to it. A self-hosted operator can opt into script/API access with separate bearer credentials and data storage per principal:

- Set `PHAROS_API_TOKEN_DIGESTS` to JSON mapping opaque principal identifiers to SHA-256 hashes of independent, cryptographically random bearer tokens. Generate each token locally with at least 256 random bits; do not commit tokens or include them in logs.
- Set `PHAROS_API_TENANT_DIR` to an absolute path on a durable, private volume. On POSIX it must have owner-only permissions. Do not reuse a public-demo database. Keep the service account, directory and backup access restricted.
- Send the token using the standard `Authorization: Bearer <token>` header. The browser workbench does not collect or store tokens; use this mode with an authorized API client. TLS is mandatory at the deployment boundary and is not provided by this middleware.
- Every protected API request runs with its principal's own data store. This covers case lists, case details, evidence pages and calculation endpoints, not just writes. The health endpoint exposes only process/tool availability; sample rehydration is disabled in private mode.
- Request bodies have a 32 MiB aggregate ceiling, in addition to per-document limits. In private mode the 60 requests/minute throttle is per principal in one process, not a distributed quota or DDoS protection. Front the service with an appropriate proxy and independent edge limits.
- Successful and unsuccessful authorized requests have a minimal app log with principal identifier, method and status. Retain logs according to local policy; protect them as operational data. Do not enable proxy logging of bearer headers, case paths, query strings, or document bodies.

This is not SSO, OAuth, resource-level sharing within one principal, hosted database provisioning, verified encryption at rest, or an independently assessed enterprise deployment. The [SQLite operations guide](SQLITE_OPERATIONS.md) covers scoped backup and restoration. Remote MCP is a distinct boundary; see [the local transport replay](../examples/mcp_authenticated_http.py).
