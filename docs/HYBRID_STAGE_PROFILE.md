# Hybrid extraction stage profile

Use the same frozen, independently labeled manifest to compare configurations.
The benchmark emits its SHA-256, OS, Python version and architecture with every
CLI report. Keep private manifests and reports within the authorized environment.

```sh
uv run --locked python -m pharos.hybrid_eval eval/hybrid_local_smoke_cases.json
# Optional: with an already provisioned local model and independently checked
# PHAROS_LOCAL_MODEL_FINGERPRINT, configure the local provider as documented:
uv run --locked python -m pharos.hybrid_eval reference.json --local --cache-replays 2
```

The default ablation disables Pharos's process-local review cache so repeated
documents do not silently bias the deterministic, untrusted model-only and
hybrid comparison. Optional replays prime each case under a fresh cache
namespace, then repeat that exact review in the same process. A cache hit means
an entry previously accepted by the evidence verifier was retrieved; Pharos
still verifies it on replay. Unsuitable cases can skip the model, and rejected
or failed attempts can require a provider call again. Cold-cache measurements
do not imply a cold model server, cold model-internal prefix cache or cold OS.
Replay results are reported separately from primary accuracy metrics.

The report separates input parsing, deterministic extraction, provider
round trip and non-provider hybrid routing/review. Timing is measured in wall
time and evaluator-process CPU time. Provider wall time includes HTTP,
queueing, prompt processing and generation. The rate using total reported
tokens divided by provider wall seconds is **not** decode speed. Prompt,
completion and total tokens are separately reported only when known for every
relevant call; missing telemetry is not zero. Unknown fee telemetry remains
unknown. No inference carries zero tokens and zero API fees, not zero compute
cost. Client process CPU does not measure a model server's CPU/GPU time or
energy, and is not directly convertible to total operating cost.

Every timing profile carries a sample count. p95 is omitted below 20 samples,
p99 below 100; short eligible tails remain unstable. The report does not turn a
team-authored or repeated sample into target hardware evidence.

## Recorded deterministic control

[Current report](../eval/results/hybrid_stage_deterministic_smoke.json): five
team-authored field cases on Linux x86-64/Python 3.12.16. The median across the
deterministic arm was 1.00 ms wall and 1.00 ms evaluator CPU; parsing separately
had a 0.04 ms median. No inference was called or charged; tiny samples correctly
have no p95/p99. The accepted fixture review lead is tested through real Pharos
cache/revalidation logic with a canned response; this confirms instrumentation
semantics, not real model or cache latency. No model weights or server binary
were available for this profiling run, and no download was made. The separate
[historical CPU smoke](HYBRID_EXTRACTION.md#december-7-2026-measured-cpu-smoke)
records earlier real inference, not a measurement made with these profiling
fields. Target hardware, energy, production load and independent benchmark
gaps remain open.

## Private-deployment measurement (Qwen2.5 on CPU)

Whole-pipeline timings for the rules-only path and Qwen2.5 0.5B, 1.5B and 3B on the bundled sample packages and the Track 03 set, measured on a 4-vCPU, 16 GB, no-GPU Xeon host with Ollama 0.13.5, are in [PRIVATE_DEPLOYMENT.md](PRIVATE_DEPLOYMENT.md#measured-accuracy-and-latency). They use end-to-end wall time and server resident memory, not the stage split above.
