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

## Local-model gap filling and benchmark

Rules stay authoritative. When the rules extractor leaves a supported field `not_stated` or
`could_not_read`, the hybrid path (`pharos.hybrid.hybrid_augment`) asks the model for a cited candidate.
A candidate is kept only if its verbatim quote is a line on the cited page and its number and unit pass the
existing validation. It is then stored as a review candidate with `origin=local_model`, the quote, the page
and a capped verification confidence (at most 0.6, not a model likelihood), and the field is flagged
`needs_human`. A rejected candidate is discarded and logged with its reason (`result["gap_fill"]["rejected"]`).
A model value never replaces a rules value; a difference from a documented rules value becomes a human
escalation. With no adapter configured, no model is called.

Request format: for Ollama the proposal JSON Schema (built only from Pharos's requested field names) is sent
in the `format` field at temperature 0; OpenAI-compatible endpoints get `response_format: json_schema`;
llama.cpp server gets the schema in `response_format`. Numeric and length bounds are removed from the Ollama
and llama.cpp schemas because Ollama 0.23.0's grammar converter crashes its runner on them; the unchanged
verifiers re-check those bounds. Model profiles (`0.5b`, `3b`, `7b`) resolve to the catalogued Qwen2.5 ids and
their license data in `pharos/offline_kit.py`.

Run it (rules-only needs nothing; other modes print instructions when no runtime is reachable):

```sh
uv run --locked python eval/local_model_benchmark.py --label rules-only --sets samples
uv run --locked python eval/local_model_benchmark.py --label qwen05 --sets samples \
  --local-provider ollama --local-model qwen2.5:0.5b
```

### Measured results (samples set)

Hardware: Intel Core i7-1355U (12 logical CPUs), 15.7 GB RAM, Intel Iris Xe, no discrete GPU, CPU-only
inference, Windows 11, Python 3.12.13, Ollama 0.23.0. Five synthetic sample packages (`samples/dev`,
`samples/milestone`), 15 documents, 195 labeled field checks. Report:
[local_model_benchmark-samples-qwen2.5-0.5b.json](../eval/results/local_model_benchmark-samples-qwen2.5-0.5b.json).

| Mode | Labeled-check accuracy | Fields recovered by model | Candidates rejected | Model calls | Tokens (prompt / completion) | Latency median / p95 per call | Peak RAM | Fees |
|---|---|---|---|---|---|---|---|---|
| Rules only | 194/195 (0.9949) | n/a | n/a | 0 | 0 | n/a | 59 MB benchmark process | $0 |
| Rules + qwen2.5:0.5b | 194/195 (0.9949) | 0 | 5 (all: verbatim line not found on page) | 9 | 3,660 / 706 | 7.4 s / 13.4 s (n=9) | 59 MB benchmark process, 470 MB model resident in Ollama | $0 |

Reading the result:

- The 0.5B model recovered no fields on this set and added no wrong values: accuracy equals the rules-only
  value. Its five proposals all quoted text that is not on the cited page, and the verifier discarded them.
- Before the schema was sent in `format`, 22 of 22 proposals from the same model were malformed (zero
  reached verification, 1 call failed JSON parsing). Constrained output removed every malformed
  proposal; it did not make the 0.5B model find correct quotes.
- p95 is nearest-rank over 9 calls and is unstable. Latency and the 470 MB figure come from this machine,
  with no other load during the run. Peak RAM for the benchmark process is Python only.
- The Round 2 (11 packages) and Track 03 (9 packages) sets carry decision-level labels only; rules-only
  decision checks pass 66/66 and 50/50, and a model cannot change a decision, so they are unchanged in every
  mode. Model runs over those sets were not repeated after the schema fix.
- 7B not measured in this run: a qwen2.5-coder 7B pass on the samples set did not finish within the time box on
  this CPU and was stopped, so no 7B figure is reported. (An earlier attempt used a tag that is not installed.)
