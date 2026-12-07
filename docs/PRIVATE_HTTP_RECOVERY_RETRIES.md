# Retrying private HTTP recovery

For the authenticated private HTTP endpoint `POST /api/tools/decide`,
choose an opaque `Idempotency-Key` header (16–128 ASCII letters, digits,
dashes or underscores). Send an explicit case ID, the latest reviewed
decision version (0 for a new case), and inline documents. After a lost
response, resend the exact request and key. The receipt is written with
the case transaction and a replay returns the original response, including
its original history and run metadata. The response is not the current
case state or a new review.

A changed payload with the same key yields 409 `idempotency_conflict`.
Invalid or repeated key headers yield 400. A receipt size or count limit
is a transactional 422, not a completed unrecorded write. Existing unkeyed
requests are unchanged. In the public demo, this header is rejected.

Receipts are scoped to the private authenticated tenant and case. Retry
against the same durable service and database. Do not retry a key after
deleting a case or restoring a backup that predates its request. Do not
assume a receipt is shared with a separately configured MCP database.
Other HTTP mutations are not covered by this endpoint's guarantee.
