# Kaya demo: local MCP policy timing

Five runs of the bundled synthetic procurement policy, started as a fresh
client and local MCP server each time on Linux x86-64, Python 3.12.16.
Each timed run included all five synthetic cases, process startup, MCP
negotiation, tool calls, and teardown. Expected actions and hold boundaries
were asserted before reporting. The sample is not a percentile or production
latency estimate.

At commit 2911d97d9452a67eb9897bc4e98c78b744aa0806 the median was **1.306 s
for all five cases** (observed 1.209–1.376 s). Model inference in the child
was disabled. Paid model API fees were $0; CPU and energy costs were not
measured. This is not a browser-workbench measurement, an optional model
latency, a deployed/hosted result, or a live Amber call.

[Aggregate results](../eval/results/kaya_mcp_policy_timing.json)

```sh
uv run --locked python examples/measure_demo_policy.py --runs 5
```
