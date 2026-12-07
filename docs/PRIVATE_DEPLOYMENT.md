# Private deployment

For a public workbench demo on Vercel, see [Hosted workbench on Vercel](DEPLOY_VERCEL.md). Use this Compose stack when you need durable case state, MCP over HTTP, or local OCR.

Run `docker compose up --build`. Open the workbench at `http://127.0.0.1:8000`, or connect a compatible client through Streamable HTTP at `http://127.0.0.1:8808/mcp`. Both services use the same named SQLite volume. The image bundles the workbench, sample packages and Tesseract. The port bindings are loopback-only. Set `PHAROS_HTTP_PORT` or `PHAROS_MCP_PORT` to choose vacant host ports.

With an existing image, use `docker compose up -d --no-build` for repeat starts. The default rules-only and local OCR paths make no external calls during inference. Image and dependency downloads are needed for the initial build.

The tagged build passed all 14 MCP calls in a Linux Docker container with networking disabled. The native rules-only MCP replay was also checked on Windows 11 ARM64, a Snapdragon X X126100 CPU, and 16 GB RAM; it needs no model or GPU. These checks cover the default path. The local model benchmark below compares against the rules on the same PDFs; no cloud-model parity benchmark was run.

To add local Qwen review assistance:

```sh
docker compose -f compose.yaml -f compose.model.yaml up -d ollama
docker compose -f compose.yaml -f compose.model.yaml exec ollama ollama pull qwen2.5:0.5b
docker compose -f compose.yaml -f compose.model.yaml up -d --build
```

Ollama keeps the downloaded model in a second named volume and does not publish a host port. The two Pharos services send their optional requests to that local service. On a native install, set `PHAROS_OCR_EXECUTABLE` to an installed Tesseract executable with English language data to make scan text available. OCR text is a transcription for review and cannot satisfy a procurement gate.

HTTP package paths and library paths resolve within the bundled sample directory by default. For a private MCP deployment, `PHAROS_MCP_FILE_ROOT` can point to a dedicated read-only input directory. Stdio runs under the local caller’s file permissions. Documents are limited to 16 MiB, PDFs to 200 pages, and each case request to 64 documents.

Reports use `null` for model fees when the provider omits a charge field. A local model run has no third-party model API fee. Use [the public PDF benchmark](BLIND_EVAL.md#publisher-documents) to decide whether the extra runtime merits enabling it.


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
