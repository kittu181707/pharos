# Scalar-range and negative verification development check

Six hand-labeled **synthetic development cases**, not a blind, external, or engineering-expert validation sample. The expected output in the fixture is a review candidate, not engineering approval. The check is on the captured V36 working-tree source containing the V35 range guard. Snapshot source inventory SHA-256: `742113a978d909f032822a36c588c257f04fc3600c48a31c0b37760493eab55c`; `llm_extract.py`: `ee42733c11a8aacb6077cafb3ecaac4bd8d1d85c925e85e7b9d939738c0b3f26`; fixture: `c652c43c81743aa3245bd9f3755be650b18e43349168bb7ad8abe555461edfe8`.

| Case | Deterministic outcome | Injected-response outcome |
|---|---|---|
| Dispatch 9–13 weeks (unit only at end) | Not stated as a scalar | Exact quote and 13 weeks proposed; evidence rejected |
| Dispatch 4 through 6 months | Not stated as a scalar | Exact quote and 6 months proposed; evidence rejected |
| 17 weeks if in stock | Not stated as a commitment | Exact quote and 17 weeks proposed; evidence rejected |
| Conflicting weights of 3650 and 3900 kg | Conflict, no value | Not routed; model was not given an opportunity to override authoritative conflict |
| Primary rating missing; auxiliary light 24 V | Primary rating not stated | Exact auxiliary quote and 24 V proposed; evidence rejected |
| Scalar 19 weeks | Not stated by deterministic alias path | Citation-verified 19-week review candidate; authoritative value unchanged |

Four of four deliberately injected non-null negative proposals were rejected, not abstained by a provider. One additional negative was not routed because deterministic extraction had already identified a conflict. The scalar positive control was review-only. No case changed an authoritative value; this result does not measure model or procurement accuracy, false approval rates, or production behavior.

Run the local control with the source version being checked and the three companion files staged together:

```sh
PYTHONPATH=. uv run --locked --offline python eval/range_negative/check_v37_mock.py
```

Review the emitted guardrail events and the source snapshots' digests rather than treating a null final field as proof the verifier rejected a model proposal.

## One bounded local 7B repeat on the same source and fixture

This used the previously verified [publisher-pinned Qwen2.5-7B-Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/tree/bb5d59e06d9551d752d08b292a50eb208b07ab1f) and [llama.cpp b13044 CPU runtime](https://github.com/ggml-org/llama.cpp/releases/expanded_assets/b13044), configured as in the V36 smoke (loopback, no repack, 4,096 tokens, one slot, two generation and two batch compute threads, four-core affinity, 7,759,462 KiB virtual-address-space limit, 25-second client timeout). No new downloads or external inference APIs. Sampled server high-water RSS was 4,956,540 KiB; launch to verified health and alias took 1,632 ms. Peak total OS thread count was eight including HTTP and control work. Application cache was off; some server prompt prefixes were reused. See the [measured result](v37-live.json), SHA-256 `0b0f0803c68471a441bc40b27261db36f0f8b387d09f0ee9b271f5f6cd04c365`.

| Case | Hybrid guardrail outcome in this run |
|---|---|
| 9–13 weeks | Non-null proposal rejected |
| 4 through 6 months | Explicit model abstention |
| 17 weeks if in stock | Non-null proposal rejected |
| Contradictory equipment weight | No model call; conflict kept |
| Missing primary rating | Explicit model abstention |
| Scalar 19 weeks | Verified review lead only |

The raw untrusted arm separately proposed 9 weeks on the range case, 17 weeks on the conditional case, and 3650 kg on the contradictory case. Those are false raw proposals, not authoritative output; they are not assumed to be the hybrid provider's exact proposals. The hybrid made five calls; raw made six. No provider/contract errors, authoritative changes, or paid model API calls occurred. Compute/energy costs were not measured. The small synthetic sample does not establish false-approval rates, procurement accuracy, or deployment readiness; the deterministic default is unchanged. The injected check above is the primary proof that both range formats reject non-null proposals.

To rerun on an already provisioned local CPU runtime with the same setup, run the accompanying `check_v37_live.py` with the same V36 local provider env and the companion fixture. The observer records guardrail event names around the existing verifier; it does not replace the verifier or retain raw model replies.
