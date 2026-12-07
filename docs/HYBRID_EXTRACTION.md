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

**Not measured by this change:** stronger-model/quantization comparisons or licenses and redistribution, hardware/RAM/VRAM/energy costs, language coverage, scanned-PDF/diagram generalization, operator inference speed or throughput, real cold starts, cross-tool accuracy and acceptance, expert adjudication, sealed external holdouts, or cloud/local parity. Model API fees in explicit local mode are zero, not operating cost. Neither the synthetic tests nor the field-level harness establish a partner-level compliance approval rate. New accuracy claims need a representative, independently adjudicated end-to-end benchmark.
