# Authenticated MCP request admission

The optional authenticated Streamable HTTP listener authenticates before
reading a POST body. It accepts at most 32 MiB of JSON envelope (including
base64 overhead), including when no Content-Length is provided. The reader
allows at most 30 seconds to finish receiving the body and admits at most
eight POST bodies/dispatches at once per server process. It does not start
a tool for an oversized, incomplete, or length-mismatched envelope.

HTTP 413 indicates the envelope limit, 408 a body read timeout, 400 an
invalid or mismatched declaration, and 503 unavailable request admission capacity.
A capacity response includes a short Retry-After hint. These responses have
no-store headers and do not establish delivery or mutation success. If a
valid recovery request might already have run, use the documented durable
request key rather than repeating a write with a new key.

The legacy local transport is unchanged. These are process-local safeguards,
not distributed service quotas, storage limits, network-layer protection,
or a measured production security guarantee. Configure appropriate limits
and timeouts at the trusted HTTPS edge too.
