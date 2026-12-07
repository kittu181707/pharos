# Read-only private audit completeness check

On the operator's own machine, give the checker an authorized, **closed
snapshot** of the optional private API audit file. Do not upload case
logs. The command never writes the snapshot and emits aggregate event
counts rather than account or request identifiers.

```sh
uv run --locked python -m scripts.check_private_audit /private/closed-audit.jsonl
```

It matches each admitted request to a later outcome with the same
pseudonym, method and broad operation. Output separates a response
status, a completion with no known status, and an admission with no
outcome. Only a complete set with statuses exits zero; missing or
status-free outcomes exit one, and malformed snapshots are rejected.

This can find interrupted logging or inconsistent snapshots. It cannot
prove event authenticity, that unlogged requests never happened, or
what a missing or status-free operation did. A log may contain
pseudonyms and operational metadata even though this report does not.
