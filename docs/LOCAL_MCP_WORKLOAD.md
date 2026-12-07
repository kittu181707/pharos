# Authenticated MCP workload: local baseline

Run from the repository root with the locked development environment:

```sh
uv run --locked python eval/mcp_workload.py --clients 1 4 8 --flows 24 --worker-slots 4 --output /tmp/pharos-workload.json
```

The output file must not already exist. The harness starts the actual
authenticated MCP server on IPv4 loopback, generates two ephemeral bearer keys,
and gives each concurrency tier a fresh server process and a fresh SQLite state
directory. It disables model inference by not providing provider configuration;
it does not inherit credentials, use HTTP proxies, or call public endpoints.
The temporary server and state are cleaned up on exit. The harness returns
nonzero if any workflow stops early or a startup check fails.

A synthetic workflow uploads buyer, baseline and alternate documents, reopens
the stored submittal, then requests a recovery brief. Cases alternate between
plain text and generated single-page PDFs. Expected observations include the
tenant-specific rating and its page citation, rejection of the undersized
alternate, and a conditional four-week schedule improvement rather than an
approval. Adjacent clients repeat the same case IDs under different tenant
keys; all three stages must return each tenant's own rating. One-client tiers
cannot test cross-tenant collisions.

**What the clocks mean.** Readiness runs from process launch through a
successful MCP initialize and tools/list (including SQLite initialization).
Each worker binds a fresh client, initializes it once, then keeps its connection
for the measured workload. Workflow timing starts at upload request and ends
after the recovery validation, including the network, queues and checks
between calls. The report separates stage-by-format and end-to-end samples
from the mixed call totals. Closed-loop clients wait for each response;
reported throughput is not open-loop saturation capacity.

**How to read the metrics.** Latency quantiles are nearest rank of successful
observations; a reported p95 needs at least 20 successes and a p99 at least 100.
Small eligible samples still yield unstable tail estimates, and absent
quantiles are null rather than extrapolated. Attempts, failures, aborted
workflows and maximum attempted latencies are reported separately. Isolation
counts are workload checks, not a security certification.

[Raw measurements](../eval/results/mcp_local_workload.json) are one Linux
x86-64/Python 3.12 local run. They do not establish production capacity, Amber
or OAuth performance, model inference performance, OCR or arbitrary-document
throughput, remote network latency, or a service-level objective. Run multiple
repetitions on target hardware with a representative document mix and real
deployment constraints before making any such claim.

## Recorded run

The run used four server work slots, two synthetic tenants, and 24 workflows
per concurrent client. All 312 workflows and all 936 tool calls completed.
There were zero observed rating/case mismatches in 936 validated results;
144 case IDs were deliberately reused across tenant pairs.

| Clients | Readiness (ms) | Workflows | Workflows/s | End-to-end p50 / p95 / p99 (ms) | Tool-call p50 / p95 / p99 (ms) |
| ---: | ---: | ---: | ---: | --- | --- |
| 1 | 644.2 | 24 | 27.5 | 34.1 / 84.9 / — | 8.9 / 23.5 / — |
| 4 | 629.1 | 96 | 30.7 | 127.2 / 180.9 / — | 34.7 / 86.1 / 122.5 |
| 8 | 582.9 | 192 | 28.7 | 271.0 / 372.3 / 425.4 | 80.0 / 177.3 / 221.7 |

The eight-client run took longer per workflow than the four-client run without
improving observed throughput. This is not a causal or capacity conclusion;
there is one short observation per tier on a shared host.
