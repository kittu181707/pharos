# Local planning worker interruption drill

This regression submits an original, synthetic procurement schedule via
the normal command-line worker. The schedule contains dependent approvals,
manufacturing and controls, a shutdown day, a handoff, and an expedite
alternative. Each fault-injected worker is a real child process running
the production CLI parser, calculation, queue and local SQLite database.
Only setup wraps the Python calls to create deterministic pause points
and control the clock. The test controller kills the paused subprocess;
the CLI has no production fault-injection hooks.

```sh
uv run --locked pytest -q tests/test_jobs_cli_process_recovery.py
```

| Interruption point | Recovered behavior |
| --- | --- |
| After claim, before calculation | The job remains leased with one consumed attempt, no checkpoint, and no published result. Another worker cannot claim early. At expiry, the next attempt recomputes and publishes once. |
| After calculation and checkpoint commit, before completion | The durable checkpoint survives, but the result is not yet publicly completed. Another worker cannot claim early. At expiry, it publishes the preserved output without a second calculation. |
| After checkpoint on the final permitted attempt | The expiry sweep marks the operation failed with a lease-expiry message. The computation checkpoint does not become a completed result and a replacement process does not recalculate. |

Both recoverable cases compare the entire result to an independently
executed, uninterrupted CLI run and verify the expected schedule dates.
The tests use a controlled logical clock, not a real ten-second wait;
they do not measure wall-clock recovery time. No safety claim is made
about a process killed inside a SQLite write transaction, OS crash,
filesystem or power failure, cross-host leases, or side effects outside
SQLite. No supplier outreach or model service is involved.
