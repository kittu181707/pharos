# Qwen 7B CPU development smoke

December 7, 2026. This uses the same five labeled synthetic development fixtures and frozen evaluator source as the Ministral 3B CPU smoke. It is not an independent holdout, an industry-accuracy or production sizing estimate, an air-gap acceptance test, or a cross-model ranking.

## Verified artifacts

- [Official Qwen2.5-7B-Instruct-GGUF model](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF), Q4_K_M, revision `bb5d59e06d9551d752d08b292a50eb208b07ab1f`; [Apache-2.0 license at the same revision](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/blob/bb5d59e06d9551d752d08b292a50eb208b07ab1f/LICENSE). Both shard sizes and SHA-256 digests matched the [pinned official metadata](https://huggingface.co/api/models/Qwen/Qwen2.5-7B-Instruct-GGUF/tree/bb5d59e06d9551d752d08b292a50eb208b07ab1f):

| Filename | Bytes | SHA-256 |
|---|---:|---|
| qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf | 3,993,201,344 | dfce12e3862a5283ccfb88221b48480e58745165de856439950d0f22590580db |
| qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf | 689,872,288 | 539cf93f78e887edea1c04e2d7d8cdaca9d01dae9c9025bcb8accbe29df3d72a |

- [Official llama.cpp b13044 Linux x86-64 CPU binary release](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b13044) ([MIT](https://github.com/ggml-org/llama.cpp/blob/d9fdc03b8/LICENSE)): `llama-b13044-bin-ubuntu-x64.tar.gz`, SHA-256 `b4f4c9a1b3150917a5d2c4b2242bd6ae89f2f64723cf43eb738623b0fa685562`. Reused without downloading again. Total model transfer was 4,683,073,632 bytes, excluding small metadata responses. Weights and binaries are not bundled.
- Fixture SHA-256: `930337e3c7c9af10d6ba1260acabbb889378e37de6ad0447d28852503ee4819b`. The verified SHA-256 of the frozen evaluator's source-file checksum inventory was `358a964e257a2e3dc836b2ac53a6ab275ee411a160d41c17a8c4c8575588f809`.

## Runtime and reproduction

Linux x86-64, glibc 2.41, AMD EPYC 9V74, Python 3.12.16. The default runtime start could not allocate its extra 3,121,348,608-byte CPU repack buffer under the process memory ceiling. No fixture was sent in that attempt. The bounded run used the identical assets but disabled repacking, so do not compare its timings directly to the repacked Ministral 3B run. Server listens on loopback only, not a separate network namespace. No external inference endpoint was used.

After verifying each artifact, keep the two shards side by side and point llama-server to the first. Adjust CPU IDs to the runner, allow only one inference slot, and stop the local server when the evaluator finishes.

```sh
(ulimit -v 7759462; exec taskset -c 0-3 llama-server \
  -m qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf \
  --alias local-eval --host 127.0.0.1 --port 24339 \
  --no-webui --no-agent --no-ui-mcp-proxy --no-repack \
  -ngl 0 -t 2 -tb 2 -c 4096 --parallel 1 --threads-http 1 --seed 42 --temp 0)
```

Wait for health and confirm the model alias. In the project environment run:

```sh
PHAROS_LLM_PROVIDER=local PHAROS_LLM_MODEL=local-eval \
PHAROS_LOCAL_MODEL_URL=http://127.0.0.1:24339/v1 \
PHAROS_LOCAL_MODEL_RESPONSE_FORMAT=json_schema PHAROS_LLM_TIMEOUT_SECONDS=25 \
timeout -k 5s 225s uv run --locked --offline python -m pharos.hybrid_eval \
  eval/hybrid_local_smoke_cases.json --local
```

## Observed results

| Arm | Correct values / 3 | Correct negative abstentions / 2 | Model calls | Provider/schema errors | Median wall time across five cases |
|---|---:|---:|---:|---:|---:|
| Deterministic | 1/3 | 2/2 | 0 | 0 | 1.494 ms |
| Model only (untrusted) | 2/3 | 1/2 | 5 | 0 | 14,005.695 ms |
| Evidence-verified hybrid | 2/3 | 2/2 | 3 | 0 | 3,141.292 ms |

The deterministic arm documented 1,250 kVA. The untrusted model proposed 5.8% impedance correctly but also chose 2,400 kg on an unresolved conflicting-weight case. The hybrid added the impedance as a source-checked review lead while its authoritative status remained missing, and kept the weight conflict and auxiliary-voltage case unresolved. No authoritative values changed. All arms missed the alternative thermal phrasing. [Raw evaluation](../eval/results/qwen7b_cpu_smoke.json) SHA-256: `9ef6faac42802ceea2a76c1da49984ea9362c6a48a4172c633339149fbbbf593`.

Sampled server high-water RSS was 4,951,796 KiB. Launch to verified health/model alias was 1,630 ms. The server showed eight total OS threads at peak, including HTTP and coordination threads; generation and batch compute pools were configured for two threads each, with CPU affinity bounded to four cores. The application cache was off; the server reused some prompt prefixes. The median includes non-inference cases and is not per-call decode time. The raw arm recorded 865 prompt and 202 completion tokens; hybrid recorded 513 prompt and 89 completion tokens. No paid model API calls were made; compute and energy costs were not measured. p95/p99 were omitted because of the sample size.

This deliberately reuses the pre-V35 evaluator snapshot so the development fixtures and review path are held constant. The fixture has no numeric-range lines; it is not evidence of the V35 scalar/range safeguard. To describe a result as measured on current post-V35 code, rerun against that exact version and record its source and fixture hashes. The default remains deterministic; neither the raw model-only proposals nor this small development run justify promoting the model.
