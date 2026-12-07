# Local, evidence-checked model assistance

Pharos is deterministic with no model configured. A configured local text model can suggest review leads for selected missing electrical-equipment fields. It does not award contracts, approve compliance, predict lead times, interpret drawings, or change deterministic calculations.

## Run and inspect

For an already provisioned loopback Ollama model:

```sh
export PHAROS_LLM_PROVIDER=local
export PHAROS_LLM_MODEL='qwen2.5:0.5b'  # existing example, not a benchmark winner
export PHAROS_LOCAL_MODEL_URL='http://127.0.0.1:11434/v1'
export PHAROS_LLM_TIMEOUT_SECONDS=15
```

The optional Compose overlay sets the same explicit local mode and resolves the model server as the internal `ollama` service. Override `PHAROS_LLM_MODEL` to run an already installed model suitable for your hardware. This overlay does not expose a public Ollama port. The per-process concurrency cap is not a deployment-wide quota. Provisioning images, packages, and models may require internet access; the local HTTP client itself uses only loopback, a literal private address, or the named Compose service, ignores proxy variables, and refuses redirects. This is not an offline or air-gap certification. Keep the model service on a network you control and use TLS for traffic outside the same machine. The older explicitly configured cloud providers remain available but do not provide these local-only transport guarantees. A remote OpenAI-compatible endpoint requires HTTPS and an API key. The default public URL is never tried when that key is absent; a legacy explicitly configured private endpoint can still be used without a key, but prefer the explicit local mode.

Local inference routes only a missing field with recognizable cues on readable pages. Up to three whole-line windows from anywhere in the document are selected within a 16,000-character document budget. Unsupported text, unreadable material, active configuration errors, timeouts, busy inference workers, empty results, and missing evidence result in abstention rather than replacing the rules. A request can have unassessed text outside the windows; absence of a model result does not prove absence of a requirement.

The verifier requires the approved response shape, quotes from the actual page and supplied window, the stated unit and value, and field-specific deterministic semantic checks. It rejects duplicate JSON keys, unknown fields, non-finite values, irrelevant component facts, and unsupported aliases. It never uses model confidence as calibrated probability. A smaller model may still miss valid evidence. All accepted results are labeled `needs_review`; none changes the original field's status or value. Source hashes and quoted evidence are preserved by the standard audit schema. Suspected conflict or unsupported scope remains for human review. Existing rules-derived OCR leads are separate, not a validated OCR-model pipeline.

A local endpoint defaults to 15 seconds per network operation and two concurrent inference requests per application process. Model HTTP packets and returned text have a 64 KiB parsing cap. Model assistance is deliberately optional, including when resources are constrained.

Optional **memory-only review cache**: set `PHAROS_LOCAL_MODEL_FINGERPRINT=sha256:<64 lowercase hex characters>` to the independently verified digest of the installed model. Without that setting caching is disabled. Verified leads can be reused for five minutes, within one process and a 64-entry limit, keyed by document, role, prompt, rules version and declared model identity. Errors and rejected leads are not cached; a cache hit is revalidated against the current document. The app does not independently verify the operator-supplied digest and does not persist a response cache to disk.

## Repeatable evaluation, not a production benchmark

Build an independently labeled JSON manifest. Each row has a unique `id`, plain-text `text`, one supported `field`, and `expected` (a canonical value, or null when the correct result is abstention). Label ambiguous, unsupported and conflicting cases explicitly. For documented supported numerical fields, use the units in the ordinary Pharos output. Use a separate provenance note with source, split, labeling process and exclusions. Keep sensitive manifests and results local.

```sh
uv run --locked python -m pharos.hybrid_eval reference.json > rules-only.json
PHAROS_LLM_MODEL='your-installed-model' \
  uv run --locked python -m pharos.hybrid_eval reference.json --local > model-A.json
```

Run each installed model and quantization on the same frozen holdout with the same hardware, dependency lock, batch size, and configuration. Keep cold and warm measurements separate. The harness reports deterministic decisions, untrusted model-only candidate values, and hybrid review leads separately. It counts calls, cases requiring inference, provider/contract errors, abstentions, field-level precision/recall, wrong authoritative values, tokens when reported, and median/p95/p99 elapsed time. Without model provisioning, the deterministic arm still runs. The model-only arm cannot be used by application decisions. Automated fixtures verify the harness behavior, not how a real model performs.

**Still unverified:** controlled size/quantization comparisons, redistribution obligations, deployment-scale hardware/VRAM/energy costs, language coverage, scanned-PDF/diagram generalization, capacity and throughput, cross-tool accuracy and acceptance, expert adjudication, sealed external holdouts, or cloud/local parity. The two measured CPU profiles below are an implementation smoke, not evidence for those claims. Model API fees in explicit local mode are zero, not operating cost. Neither the synthetic tests nor the field-level harness establish a partner-level compliance approval rate. New accuracy claims need a representative, independently adjudicated end-to-end benchmark.

### Optional constrained generation

A compatible local server can be asked to enforce the actual per-request JSON schema:

```sh
export PHAROS_LOCAL_MODEL_RESPONSE_FORMAT=json_schema
```

This adds allowed field names and typed value slots to the request, but it is not semantic validation or proof that a claim is true. Unsupported servers return a contained provider error; Pharos neither retries with weaker checks nor contacts a different endpoint. The default remains `json_object` for runtime compatibility. The same evidence, abstention and review-only rules apply in both modes. The schema is derived only from the requested Pharos fields, not from supplier text.

Test corpus: `eval/hybrid_local_smoke_cases.json` is a deliberately tiny **synthetic development smoke**, not a holdout. It includes an ordinary rating, two semantic gaps, an unrelated component's voltage and an unresolved conflict. Do not use these five cases as a production accuracy estimate.

#### December 7, 2026: measured CPU smoke

Actual inference ran on Linux x86-64 (AMD EPYC 9V74), with two CPU threads, a 4,096-token context and one inference slot in [llama.cpp build b13044](https://github.com/ggml-org/llama.cpp/releases/tag/b13044) ([MIT license](https://github.com/ggml-org/llama.cpp/blob/d9fdc03b8/LICENSE)). Both pinned files matched the publisher-declared digest. The official [SmolLM2 360M GGUF card](https://huggingface.co/HuggingFaceTB/SmolLM2-360M-Instruct-GGUF/tree/593b5a2e04c8f3e4ee880263f93e0bd2901ad47f) and [Qwen2.5 0.5B GGUF card](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67) state Apache-2.0 for these artifacts. That identifies the published license; it is not a legal assessment of redistribution obligations.

| CPU profile | Local response mode | Contract errors over model calls | Hybrid recovered values out of 3 | Hybrid median / p95 across 5 cases | Server peak RSS |
|---|---|---:|---:|---:|---:|
| SmolLM2 360M Q8_0 | Generic JSON | 8/8 | 1 | 854 / 1,820 ms | 625 MiB |
| SmolLM2 360M Q8_0 | Constrained schema | 0/8 | 2 | 308 / 1,129 ms | 614 MiB |
| Qwen2.5 0.5B Q2_K | Generic JSON | 8/8 | 1 | 646 / 801 ms | 672 MiB |
| Qwen2.5 0.5B Q2_K | Constrained schema | 0/8 | 1 | 150 / 215 ms | 663 MiB |

The deterministic control recovered one value and correctly abstained on both negatives. In schema mode, SmolLM2's raw model-only arm proposed three wrong or unsupported values and one correct value. The hybrid path retained only the correct increase, a **review-only** 5.2 kW lead, with no changed authoritative result. Qwen returned no usable added lead in this sample. The two models use different architectures and quantizations, so this does not rank their general capability. The total runtime and two weight downloads were about 787 MiB. Local model API fees were zero; neither energy nor operating cost is measured.

Full [smoke record](../eval/results/hybrid_local_smoke.json) includes per-case outcomes, hashes, tokens, timings and the limits of the comparison. To rerun with the same pinned local artifact, start `llama-server -m model.gguf --alias local-eval --host 127.0.0.1 --port 18081 -ngl 0 -t 2 -tb 2 -c 4096 --parallel 1`, set the local provider URL to `http://127.0.0.1:18081/v1` and model to `local-eval`, then run `uv run --locked python -m pharos.hybrid_eval eval/hybrid_local_smoke_cases.json --local` in each response mode. Keep benchmark manifests synthetic or authorized for local use.

**Separate offline inference smoke.** The already provisioned llama.cpp b13044 `llama-completion` and SmolLM2 360M Q8_0 ran on two CPU threads in a Linux user/network namespace that listed only loopback and had no default IPv4 route. No server, additional download, or network access was needed for the standalone prompt. It returned the expected synthetic 5.2 kW value (34 prompt tokens / 138 ms prompt processing; 10 generation steps / 166 ms). Bringing loopback up for the HTTP pipeline was denied by this runner. This verifies one standalone offline inference, **not** a fully isolated Pharos HTTP hybrid workflow.
