# Synthetic authenticated MCP readiness drill

Run a short loopback-only drill with a disposable worker and a temporary
private SQLite directory:

```sh
uv run --locked python -m eval.mcp_readiness --samples 6
```

The command has **no target URL option**. It negotiates the local MCP
protocol and checks the tool catalogue and result of an authenticated
synthetic lift review before declaring cold readiness. It then seeds one
synthetic submittal and reads the committed case over the actual MCP
transport. A healthy read must preserve the exact buyer rating, reviewed
offer, and cited evidence. An authentic HTTP 200 alone is not a success.

The drill stops its own server and makes a bounded number of samples
while the same endpoint is deliberately unavailable. It then restarts a
fresh server on the same loopback address with the same authenticated
tenant and SQLite state and requires that the original submittal reopen.
Each phase separately reports the attempted and successful samples,
observed HTTP or application error categories, and maximum sample time.
A startup poll includes handshake, initialization notification, tool
listing and a validated tool call if those steps get that far. The
steady and stop samples each attempt one case-read call. Requests that
time out, fail transport, return the wrong shape, or have an unexpected
result are not counted as ready. Credentials, payloads and raw errors
never appear in the report.

## One measured run

December 7, 2026, Python 3.12.16 on x86-64 Linux, no model provider or
remote traffic. Observed run length **2.103 seconds**.

| Phase | Healthy / attempted | Observed failure |
| --- | ---: | --- |
| Cold-start polling | 1 / 10 | 9 transport failures before first readiness at 708.823 ms |
| Valid steady case reads | 6 / 6 | none |
| Deliberate stopped service | 0 / 6 | 6 transport failures |
| Restart polling | 1 / 9 | 8 transport failures before case recovery at 592.957 ms from restart launch |
| Valid recovered case reads | 6 / 6 | none |

The first healthy restored case was observed **703.180 ms** after the
controller observed the stop, including the deliberate offline sampling
period. No percentage is aggregated across these phases: planned
outage and boot-poll failures are not an estimate of service uptime.
This is evidence from one local synthetic lifecycle only. It is not a
production uptime, availability target, SLA, disaster-recovery guarantee,
host failover test, or proof of externally hosted reliability.
