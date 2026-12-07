# Reopening a case after a parser or policy update

A saved recovery brief is a historical decision record. Opening its history
does not retroactively apply newer rules. Request a fresh recovery brief to
review the current active documents under the current policy. A deliberate
retry with an old idempotency key still returns the result of the original
operation; it is not a fresh review.

The recovery cache key now includes the decision-policy generation and the
active documents' parse generations. An explicit request after a policy
change produces a new decision when needed, rather than returning an
older brief cached against the same document hashes.

The service does not automatically reparse all previously uploaded PDFs.
If the new behavior concerns the document parser, explicitly resupply
the active original bytes. The same bytes processed by a newer parser are
stored as a new parse record with the **same source hash**; the old record
is retained and a second identical submission under that generation is
deduplicated. A changed parse version is not a new manufacturer revision
or independent proof of document authenticity.
