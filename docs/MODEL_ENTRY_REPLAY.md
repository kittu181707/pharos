# Document review entry-point non-interference replay

On one synthetic buyer sample and its controlled revision, **45 entry cases** passed a six-arm local differential replay: model disabled, verified review response, bad value, bad page, invented quote, and injected provider connection error. **41 paths called the provider**, and **79 injected connection errors** were contained. There were no differences in the authoritative projections. All adversarial and outage arms produced no verified lead. There were no outbound model calls; the exceptions are injected, not a test of a real service outage.

The [aggregate route list and hashes](../eval/results/model-entry-replay-summary.json) covers:

- Five FastAPI document tools; multipart upload and revise; sample creation and revision; retained compare/screen; seven demo rehydration branches (case, clarifications read/write, version, compare, screen and page).
- The five MCP document tools (compare, screen, submittal, alternatives, recovery) at the registered native handler, via an in-memory MCP ClientSession, and via bearer-authenticated ASGI HTTP JSON-RPC.
- The same five local core calls, plus local supplied-datasheet catalogue screening and its CLI orchestration with discovery stubbed. The spec-only catalogue path was actively reviewed; its library assessment did not change.
- A documented timeline with dated handoff, line actions, option ranking, and compare-to-lift-calculator transfer using an authoritative mass and quotation. The ordinary retained case/clarification/version reads and the lift calculator did not call the provider.

Comparison hashes sorted serialized JSON, not just selected status labels. Only RunMeta telemetry, the labeled review object/note, and decision/history inputs hashes are omitted: the latter deliberately include review candidates for cache/version identity. The fixture freezes storage timestamps. Engineering facts, conclusions, question text, schedule plans, constraints, cost output (including absent costs), and all other returned content remain in the comparison. Each emitted candidate was asserted verified, review-only, and paired with an unchanged missing/unreadable authoritative field. This does not assert byte-for-byte equality of model metadata, or identical version identity when toggling a model on the same retained case.

Not model-review routes: operational calculator/vendor/bid/planning tools outside the five registered MCP document tools; API planning, calculator, vendor, bid, case listing/deletion and expedite import do not execute the shared document-review builder. Ordinary evidence and retained reads do not invoke model review unless demo rehydration is enabled (checked separately). UI actions are exercised at the API boundary, not in a browser. The local benchmark/evaluation CLIs are diagnostic wrappers, not operational case entry points; this replay does not re-score their datasets. No deployed HTTP/TLS, physical stdio process, external catalogue retrieval, hosted/local parity, provider transport recovery or procurement validation is claimed.

Re-run with the repository environment (optionally set PHAROS_MODEL_ENTRY_REPLAY_REPORT to an explicit path to emit the detailed route digest and synthetic review trace):

```sh
uv run --locked --offline pytest -q tests/test_model_entry_replay.py
```
