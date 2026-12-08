# Private deployment

Pharos runs entirely inside a private network. The default engine is deterministic and makes zero model calls. An optional open-weight model (Qwen2.5 served by Ollama) runs in a container on the same internal network, so no document, prompt or output leaves it. For a public demo on Vercel, see [Hosted workbench on Vercel](DEPLOY_VERCEL.md).

## One command

```sh
make private                       # or: scripts/deploy_private.sh
# Windows PowerShell:  .\scripts\deploy_private.ps1
```

The script pulls the pinned model once, builds the images, starts the stack, waits for the API and the MCP endpoint to answer, then prints:

| Service | URL |
| --- | --- |
| Workbench | `http://127.0.0.1:8000` |
| MCP (loopback Streamable HTTP, unauthenticated) | `http://127.0.0.1:8808/mcp` |
| Health | `http://127.0.0.1:8000/api/health` |

Options: `--rules-only` (`-RulesOnly`) starts the deterministic stack without a model container; `--down` (`-Down`) stops it. If the model cannot be provisioned, the script says so and starts the rules-only stack. Set `PHAROS_LLM_MODEL` to `qwen2.5:1.5b` or `qwen2.5:3b` to use those pinned alternatives; `PHAROS_HTTP_PORT` and `PHAROS_MCP_PORT` change the host ports. The pinned model is `qwen2.5:0.5b` on `ollama/ollama:0.13.5`; the script refuses a pulled model whose Ollama image ID differs from the one measured below.

The one step that needs the internet is the first model download, which runs in a throwaway container. To deploy with no internet at all, pre-load the `pharos_pharos-models` volume from another machine (`ollama pull`, then copy `~/.ollama` into the volume); the script detects the model and skips the download. Building the image needs the package registries once; use a pre-built `pharos:local` image on an isolated host.

## What stays inside the network

`compose.private.yaml` puts the workbench, MCP server and Ollama on a Docker network declared `internal: true`: those containers have no route to the internet. They publish no ports. The only host-facing piece is an nginx TCP gateway bound to `127.0.0.1`, which forwards bytes to the workbench and MCP ports and holds no case data. The containers set `PHAROS_OFFLINE=1` and `PHAROS_EGRESS_BLOCKED=1` (true because of the internal network), and the local model client talks only to the `ollama` service. State lives in a named SQLite volume. The deterministic path uses no model and no cloud key.

## Authenticated specialist profile

The Compose scripts start an unauthenticated loopback MCP endpoint. Set the following environment variables for the separate rules-only authenticated service.

| Setting | Value |
| --- | --- |
| `PHAROS_MCP_STATE_DIR` | A durable private directory for per-principal SQLite files. Use mode `0700` on POSIX |
| `PHAROS_MCP_BEARER_KEYS` | A JSON object mapping principal names to distinct URL-safe bearer keys of at least 43 characters. Generate each key with `python -c "import secrets; print(secrets.token_urlsafe(32))"` and provision it through your secret store |
| `PHAROS_MCP_TOOL_PERMISSIONS` | Optional JSON object keyed by the same principals, with an array of allowed tool names per principal. For example, `{"buyer":["check_submittal","level_bids"],"planner":["simulate_schedule_risk"]}`. An empty array grants no tools. Omitting the variable grants each principal the full selected profile |
| `PHAROS_MCP_ALLOWED_HOSTS` | Comma-separated exact Host header names, including ports if present. Configure this for a trusted HTTPS reverse proxy |
| `PHAROS_NATIVE_MEDIA` | Set `private` to register the inline native media tool in addition to the other specialists, and provision its local backend |

```sh
uv run --locked pharos-mcp --http --authenticated --specialists --host 127.0.0.1 --port 8808
```

Clients send `Authorization: Bearer <principal-key>`. The authenticated baseline serves 18 tools and the offline specialist profile serves 24, or 25 with the native media opt-in. Each principal sees and can call the tools granted to their key. The profile accepts inline public vendor recordings and returns `unavailable_offline` when no recording is supplied. Live award and sanctions requests return `UNAVAILABLE_OFFLINE`. Submit transcripts or photo OCR text to `ingest_site_media`, or opt in to bounded inline native media uploads for locally configured backends. Path-based video tracking is confined to the standard local profiles. For deployment-level egress controls, launch the authenticated service on an isolated network. [Generated tool registry](TOOL_REGISTRY.json)

## Verify offline

```sh
make verify-offline        # uv run --locked python scripts/verify_offline.py
```

`scripts/verify_offline.py` removes cloud keys from the environment, runs inside a fresh network namespace (`unshare --net`; a socket guard is the fallback and is labeled weaker), and checks that outbound DNS and TCP fail, that every labeled check on the bundled sample packages passes, that the MCP suite passes over stdio, and that `check_airgap_readiness` reports READY. It exits non-zero on any failure. `check_airgap_readiness` is ready only when offline mode is on, no cloud key is present, the provider is rules-only or `local`, and `PHAROS_EGRESS_BLOCKED=1` attests the isolation; the environment alone never proves an air gap, which is why the verifier probes the network itself.

The archived network-namespace run of `scripts/verify_offline.py` blocked the egress probe, passed 180 field checks and 30 decision checks on five bundled packages with zero model calls, and passed 38 MCP calls over stdio. Readiness was READY. In a separate entry point, the independent audit reproduced the scoreboard replay of 41 stdio contract calls across 21 tools. [Evaluation](EVALUATION.md)

## Hardware

| | Measured machine |
| --- | --- |
| CPU | Intel Xeon @ 2.10 GHz (AVX-512), 4 vCPUs |
| RAM | 16 GB |
| GPU | none (CPU inference) |
| OS | Linux 6.18, x86-64, Python 3.12 |
| Model server | Ollama 0.13.5, CPU backend |

Planning guide (model profiles in `pharos/offline_kit.py`; sizes below the measured rows are not benchmarked): rules-only needs no model and runs in about 60 MB of process memory. Qwen2.5 0.5B, 1.5B and 3B ran on the CPU-only machine above. Larger profiles in the catalogue need a GPU and were not run.

## Measured accuracy and latency

Same code, same inputs, four arms. Bundled sample packages: `dev` (3 packages) and `milestone` (2). Labeled checks: Track 03 public-record set, 9 scenarios / 50 items. Each arm ran each package three times (five for rules-only) with the review cache disabled, so every repetition asks the model again. A hosted-model comparison was not possible without cloud keys and was not run: the reference is the deterministic path.

| Arm | Sample-package checks (fields / findings / decisions) | Track 03 items | Median per package | p95 per package | Model calls (all runs) | Tokens in / out | Peak RAM (model server) | Fees |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Rules-only | 180/180 / 27/27 / 30/30 | 50/50 | 0.19 s dev, 0.29 s milestone | 0.30 s | 0 | 0 / 0 | none | $0 |
| Qwen2.5 0.5B | 180/180 / 27/27 / 30/30 | 50/50 | 0.36 s dev, 0.38 s milestone | 70 s dev, 17 s milestone | 60 | 16,884 / 4,143 | 1.1 GB | $0 |
| Qwen2.5 1.5B | 180/180 / 27/27 / 30/30 | 50/50 | 0.36 s dev and milestone | 79 s dev, 32 s milestone | 60 | 16,884 / 3,432 | 1.7 GB | $0 |
| Qwen2.5 3B | 180/180 / 27/27 / 30/30 | 50/50 | 0.38 s dev and milestone | 80 s dev, 46 s milestone | 60 | 12,715 / 651 | 2.6 GB | $0 |

How to read it:

- **Accuracy matches the deterministic reference exactly.** The model only proposes review leads for missing fields, and every lead is checked against the source quote before use; it never changes a deterministic result. Each arm scored the same labeled checks as rules-only with 0 extra findings. These sets do not measure whether the model's suggestions help a reviewer; that comparison is not claimed.
- **Latency.** Most packages never reach the model, so the median is unchanged. A package that does reach it takes the p95 shown, because each review call costs a median of 5.1 s (0.5B), 8.8 s (1.5B) and 8.1 s (3B) on this CPU. Track 03 per full pass: 0.06 s rules-only, 37 s (0.5B), 64 s (1.5B), 61 s (3B).
- **3B caveat.** The default model timeout is 15 s. The 3B p95 call time (15.0 s) sits at that limit and its completion tokens (651) are far below the 1.5B arm, so many 3B calls likely timed out and their output was not used. Raise `PHAROS_LLM_TIMEOUT_SECONDS` before judging 3B.
- **Samples are small:** p95 over 9 and 6 runs is the slowest run. Per-call token counts come from the model server's usage report.
- The model is the default for none of this: the stack works with no model present.

Reproduce the rules-only rows with `make eval-dev eval-milestone` and `pharos-blind` on the Track 03 set ([evaluation](EVALUATION.md)); the model arms set `PHAROS_LLM_PROVIDER=local`, `PHAROS_LLM_MODEL` and `PHAROS_LOCAL_MODEL_URL` before the same commands.

### Deployment rehearsal on December 8, 2026

On Windows with Docker Desktop engine 29.9.2, `scripts/deploy_private.ps1`
started the private workbench, Streamable HTTP MCP, loopback gateway and local
Ollama as an isolated Compose project. Workbench health, MCP initialize, and
the Ollama model check passed. The model was `qwen2.5:0.5b` (ID `a8b0c5157701`).
From inside the workbench container, a short prompt generated three tokens on
the internal Ollama endpoint and an outbound TCP connection failed. The
gateway continued to serve both endpoints after the workbench and MCP
containers were recreated.

The startup scripts verify cached and freshly pulled model IDs and await the
chosen model before reporting model-mode readiness. The gateway refreshes its
configuration on deployment and uses Docker DNS for upstream addresses.

### Paired hosted comparison

Measured on December 8, 2026 with `eval/local_model_benchmark.py --label track03-local-vs-claude --sets samples,track03 --local-provider ollama --local-model qwen2.5:0.5b --hosted`. The report is `eval/results/local_model_benchmark-track03-local-vs-claude.json`.

- Hardware (from the report): 13th Gen Intel Core i7-1355U, 12 logical CPUs, 15.72 GB RAM, no discrete GPU, Windows 11. The local model ran on CPU through Ollama (about 470 MB resident).
- Arms: deterministic rules only; rules plus local `qwen2.5:0.5b`; rules plus hosted "Claude Sonnet via Claude Code CLI". No cloud API key was available, so the hosted arm used the operator's Claude subscription through the installed `claude` CLI behind `eval/claude_cli_openai_shim.py` (an evaluation adapter, not a product dependency; each call is logged by prompt hash, not content). Only the public-record and synthetic sample sets were sent.
- Sets: `samples` (5 packages, 15 documents, 195 labeled field checks) and `track03` (9 packages, 15 documents; decision-level labels only, 50 checks). The benchmark has no repeat option, so every arm ran each set once.

| Arm | Labeled-field accuracy (samples) | track03 decision checks | Accepted review leads | Rejected proposals | Provider errors | Calls | Median / p95 call latency | Cost |
|---|---|---|---|---|---|---|---|---|
| rules only | 194/195 (0.9949) | 50/50 | 0 | 0 | 0 | 0 | n/a | $0 |
| rules + local qwen2.5:0.5b | 194/195 (0.9949) | 50/50 | 0 | 20 (13 malformed) | 0 | 24 | 7.56 s / 12.06 s | $0 |
| rules + hosted Claude Sonnet (CLI) | 194/195 (0.9949) | 50/50 | 0 | 2 | 0 | 24 | 7.98 s / 8.53 s | subscription usage, no per-call price |

Total wall time: 192 s for the local arm and 192 s for the hosted arm (3 s rules only). The hosted arm made 24 calls with no failures; the CLI reported 918,157 prompt tokens and 2,423 completion tokens, and the prompt count includes Claude Code's own system overhead, so it is not comparable to the local arm's 10,535 and 2,517.

What this shows: on these sets all three arms scored the same labeled-field accuracy and decision checks, and neither model produced a quote-verified lead that a reviewer could accept. The deterministic rules decided every result. The one labeled field the rules miss is missed in all arms.

What it does not show: the model only proposes leads, and a lead is kept only if its quote is verbatim on the cited page and its number and unit validate; rules remain authoritative, so this run cannot measure any accuracy gain or loss from a model. Zero accepted leads means there is no basis here to rank the two models on gap-filling quality. The sets are small, the p95 values come from 24 calls and are unstable, and the hosted latency includes CLI start-up.

## Existing details

Both services use the same named SQLite volume. The image bundles the workbench, sample packages and Tesseract. Port bindings are loopback-only. On a native install, set `PHAROS_OCR_EXECUTABLE` to an installed Tesseract executable with English language data to make scan text available. OCR text is a transcription for review and cannot satisfy a procurement gate.

HTTP package paths and library paths resolve within the bundled sample directory by default. For a private MCP deployment, `PHAROS_MCP_FILE_ROOT` can point to a dedicated read-only input directory. Stdio runs under the local caller's file permissions. Documents are limited to 16 MiB, PDFs to 200 pages, and each case request to 64 documents.

Reports use `null` for model fees when the provider omits a charge field. A local model run has no third-party model API fee.

### Retrying a recovery brief

For `recovery_brief`, send an explicit `case_id`, the last observed
`expected_version` (0 for a new case), and a new opaque `idempotency_key`
(16–128 ASCII letters, digits, dashes or underscores). Use inline documents,
not local file paths. After a timeout or lost response, reuse the same
arguments and key. The JSON-RPC request ID may change. A successful replay
returns the original brief, version, history and run metadata, not the
current state of that case. To obtain current state use a new read; never
treat a replay as a fresh review. A different payload with the same key
returns `IDEMPOTENCY_CONFLICT` without changing the case.

The SQLite v3 transaction commits the receipt with the recovery changes, or
rolls both back. Receipts are partitioned by principal's database and case
and contain a hash of the key, a hash of the arguments, and the original
response. Limits are 256 receipts per case and 1 MiB per receipt; the
service rejects a new keyed request above these limits without committing
it. Receipts are deleted with the case and are included in its protected
backups. Do not retry an old key after intentional deletion or a restore
that predates the original request. This mechanism does not cover other
stateful tools, independently replicated databases, or external actions.
