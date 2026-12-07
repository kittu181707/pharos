# Private HTTP mode

The open demo is not a private upload or document store. Do not upload confidential documents to it. A self-hosted operator can opt into script/API access with separate bearer credentials and data storage per principal:

- Set `PHAROS_API_TOKEN_DIGESTS` to JSON mapping opaque principal identifiers to SHA-256 hashes of independent, cryptographically random bearer tokens. Generate each token locally with at least 256 random bits; do not commit tokens or include them in logs.
- Set `PHAROS_API_TENANT_DIR` to an absolute path on a durable, private volume. On POSIX it must have owner-only permissions. Do not reuse a public-demo database. Keep the service account, directory and backup access restricted.
- Send the token using the standard `Authorization: Bearer <token>` header. The browser workbench does not collect or store tokens; use this mode with an authorized API client. TLS is mandatory at the deployment boundary and is not provided by this middleware.
- Every protected API request runs with its principal's own data store. This covers case lists, case details, evidence pages and calculation endpoints, not just writes. The health endpoint exposes only process/tool availability; sample rehydration is disabled in private mode.
- Request bodies have a 32 MiB aggregate ceiling, in addition to per-document limits. In private mode the 60 requests/minute throttle is per principal in one process, not a distributed quota or DDoS protection. Front the service with an appropriate proxy and independent edge limits.
- Successful and unsuccessful authorized requests have a minimal app log with principal identifier, method and status. Retain logs according to local policy; protect them as operational data. Do not enable proxy logging of bearer headers, case paths, query strings, or document bodies.

This is not SSO, OAuth, resource-level sharing within one principal, hosted database provisioning, verified encryption at rest, or an independently assessed enterprise deployment. The [SQLite operations guide](SQLITE_OPERATIONS.md) covers scoped backup and restoration. Remote MCP is a distinct boundary; see [the local transport replay](../examples/mcp_authenticated_http.py).

## Optional PDF process boundary

On a supported POSIX host with the installed Pharos package, set `PHAROS_PDF_PROCESS_ISOLATION=1`. PDFs (and a configured OCR child) run with a separate process group, a private temporary directory, a minimal environment, and CPU, address-space, output-file and wall-time limits. Timeout and unreadable inputs produce an explicit unreadable result rather than retrying in the API process. A subprocess is **not** a filesystem or network sandbox: use a non-root account with an OS sandbox, egress policy and resource controls for untrusted production uploads. Windows and serverless support are not asserted.

## Deleting a case

In authenticated private mode, request `GET /api/cases/{case_id}/deletion-preview` first. After reviewing that case ID and the operation, send `DELETE /api/cases/{case_id}` with that response's exact strong `ETag` in the `If-Match` header. A later case/document/clarification change invalidates the preview, and the operation returns a precondition failure instead of deleting the newer state. The delete transaction removes the current case, its uploaded documents, decision history and clarification queue. Other tenants cannot preview or delete it.

This is not secure disposal of older media, existing backups, exports or external systems. Apply your own retention, encrypted-volume and backup-erasure policies; automatic retention is not enabled.

For scanned or rotated images, set `PHAROS_OCR_EXECUTABLE` to the locally installed Tesseract executable and opt into bounded cardinal-orientation review with `PHAROS_OCR_ROTATION_REVIEW=1`. The Compose image includes English Tesseract and accepts both process/rotation flags; the Vercel demo does not. OCR transcriptions never become authoritative document text or engineering approvals. A real rotated synthetic PDF was exercised through the optional PDF worker; multilingual, handwritten and production OCR benchmarking is not provided.

### Local health and readiness

`GET /api/health` is a public liveness check. It confirms that the HTTP
process answers, not that a tenant database can be read.
`GET /api/private/readiness` exists only in private mode and needs that
tenant's existing bearer credential. It checks the tenant's current SQLite
schema from a read-only connection and returns `{"status":"ready","storage":"schema_read"}`
when it succeeds. It does not create a directory or database, migrate data,
write a probe record, scan buyer data, or depend on another tenant's state.
Provision a newly authorized tenant through the normal private API workflow
before enabling its monitor. Missing, inaccessible, corrupt or incompatible
storage receives a redacted 503 instead of exposing file paths or schema
details. The normal private request limit also applies to this probe. Private case requests likewise return a redacted 503 if the store fails before sending a response, rather than reading demo data or exposing SQLite errors.

This is local schema/read readiness, not a write probe, full integrity scan,
current host capacity check, or production service-level measurement.
For a deeper operator check, verify an approved offline backup locally.
