# Ministral 3B local CPU development smoke

Measured December 7, 2026. This is a five-case synthetic, field-level ablation, not a blind holdout, industry-accuracy estimate, production deployment, proof of air-gap operation, or cross-model ranking. The local model is not selected or enabled by default.

## Pinned artifacts and runtime

- [Mistral AI's official GGUF card](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF), [pinned GGUF file](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/blob/eb599d408350ea2bb60452cb86be7c7b2fc28227/Ministral-3-3B-Instruct-2512-Q4_K_M.gguf), and [original publisher license statement](https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512#license): Apache-2.0. Weights: 2,147,023,008 bytes, SHA-256 `9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8`.
- [llama.cpp b13044 Ubuntu x86-64 CPU build assets](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b13044), [MIT license](https://github.com/ggml-org/llama.cpp/blob/d9fdc03b8/LICENSE): `llama-b13044-bin-ubuntu-x64.tar.gz`, 23,820,682 bytes, SHA-256 `b4f4c9a1b3150917a5d2c4b2242bd6ae89f2f64723cf43eb738623b0fa685562`. Both payloads matched their upstream hashes; neither is included.
- Linux x86-64, glibc 2.41, AMD EPYC 9V74, Python 3.12.16. CPU only, two generation and two batch threads, four-core affinity, 4,096 context tokens, one server slot, 5,800,000 KiB virtual address-space limit. Measured sampled server high-water RSS 4,145,928 KiB, with launch to verified loopback health/model alias at 3,468 ms. No dedicated cold disk cache or isolated network namespace; Web UI, agent tools and MCP proxy were disabled. The server reused some prompt prefixes; the Pharos reviewer cache was off.

## Reproduce

Verify the artifact hashes before extracting or running, then start a temporary local server. Use only the supplied synthetic fixture for this check. Adjust core numbers to your available affinity mask.

```sh
(ulimit -v 5800000; exec taskset -c 0-3 llama-server -m model.gguf \
  --alias local-eval --host 127.0.0.1 --port 24329 --no-webui --no-agent \
  --no-ui-mcp-proxy -ngl 0 -t 2 -tb 2 -c 4096 --parallel 1 --seed 42 --temp 0)
```

In a separate terminal, wait for health at `127.0.0.1:24329/health` and confirm the `local-eval` model alias, then run the ablation from the repository and stop the server when done.

```sh
PHAROS_LLM_PROVIDER=local PHAROS_LLM_MODEL=local-eval \
PHAROS_LOCAL_MODEL_URL=http://127.0.0.1:24329/v1 \
PHAROS_LOCAL_MODEL_RESPONSE_FORMAT=json_schema PHAROS_LLM_TIMEOUT_SECONDS=25 \
PHAROS_LOCAL_MODEL_FINGERPRINT=sha256:9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8 \
timeout -k 5s 170s uv run --locked --offline python -m pharos.hybrid_eval \
  eval/hybrid_local_smoke_cases.json --local
```

Fixture SHA-256: `930337e3c7c9af10d6ba1260acabbb889378e37de6ad0447d28852503ee4819b`. Measurements may vary; this run used a [hash-inventoried local snapshot](../eval/results/ministral_3b_cpu_smoke_sources.sha256) of the evaluator and reported wall time, not only compute time.

## Observed results

| Arm | Correct values / 3 | Correct negative abstentions / 2 | Model calls | Provider or schema errors | Median wall time across 5 cases |
|---|---:|---:|---:|---:|---:|
| Deterministic | 1/3 | 2/2 | 0 | 0 | 1.252 ms |
| Model only (untrusted) | 2/3 | 2/2 | 5 | 0 | 6,762.116 ms |
| Evidence-verified hybrid | 1/3 | 2/2 | 3 | 0 | 1,251.922 ms |

All arms extracted 1,250 kVA and missed 5.8% impedance. The untrusted arm proposed the correct 5.2 kW thermal dissipation, but the hybrid produced no accepted lead for that case; the run does not establish whether the hybrid generated that same raw proposal. Both negatives abstained, preserving the auxiliary-voltage and conflicting-weight safeguards. The hybrid did not change any authoritative field. See the [case-level evaluation](../eval/results/ministral_3b_cpu_smoke.json) and [run metadata](../eval/results/ministral_3b_cpu_smoke_provenance.json) (SHA-256 `20107f8dab30b26d87023b5a42ab2135aa1c1d814b4cf93f3150e522740a44b9`).

The model-only arm recorded 832 prompt and 213 completion tokens; the hybrid recorded 494 prompt and 139 completion tokens. No model API fees were incurred. Compute and energy costs were not measured. Five cases are insufficient for p95/p99, model selection, or estimates of critical false approvals.
