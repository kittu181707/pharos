# Hosted workbench on Vercel

Public demo: **https://pharos-five-delta.vercel.app**

Vercel detects the FastAPI app, builds the Python function, and serves the prebuilt React workbench from the same process. The function is configured by [`vercel.json`](../vercel.json); [`api/index.py`](../api/index.py) is the entrypoint.

## What is deployed

- The workbench at `/`, including all bundled sample packages.
- The HTTP API under `/api/*` and OpenAPI at `/docs`.
- Bid leveling, vendor discovery and pre-qualification, quote preview, and the recovery sample.
- The deterministic rules path: **0 model calls** and **$0** in model API fees.

The deployment does **not** include the MCP transport. The MCP server needs a long-lived process, so run it over stdio or through the Compose stack. The repository remains MCP-callable; the hosted URL is the workbench/API demo.

## Hosted-demo state

Vercel Functions are stateless. `/tmp` belongs to one function instance, and another instance cannot read it. The entrypoint therefore uses `/tmp/pharos.sqlite` and the workbench sends two headers on sample requests:

- `X-Pharos-Sample`: the bundled sample id, for example `buyer/target-tradeoff`.
- `X-Pharos-Target`: the current recovery target.

If a follow-up request lands on a fresh instance, the API rebuilds the named sample before answering. That keeps the sample walkthrough working across cold starts. Uploaded documents, clarification ticks, and version history are still ephemeral on Vercel; they can reset when the instance changes.

For durable multi-user state, use the [Docker Compose stack](PRIVATE_DEPLOYMENT.md) with its named SQLite volume. The hosted demo uses instance-local SQLite. The repository also provides a separate PostgreSQL storage backend. [Storage backend](../pharos/storage_backend.py)

## Deploy your own

1. Build the workbench:

   ```sh
   npm ci --prefix ui
   npm run build --prefix ui
   ```

2. Link or create the Vercel project:

   ```sh
   npx vercel link
   ```

3. Deploy. The entrypoint sets the hosted defaults, so no environment variables are required:

   ```sh
   npx vercel --prod
   ```

   To set them explicitly, add `PHAROS_DB=/tmp/pharos.sqlite` and `PHAROS_DEMO_REHYDRATE=1` in the Vercel project settings.

4. If the project is connected to GitHub, pushes to the production branch create a new deployment. Otherwise deploy from the repository root with `npx vercel --prod`.

`vercel.json` includes `samples/` and `ui/dist/` in the function bundle. The FastAPI preset routes every request to the app, so no rewrite rule is needed. The app's existing `/api/*` routes and its SPA fallback handle the paths.

## Verify the deployment

```sh
curl -fsS https://pharos-five-delta.vercel.app/api/health
curl -fsS https://pharos-five-delta.vercel.app/api/samples
```

The health response lists the tools of the standard HTTP profile. The local registry counted 25 tools for that profile at this commit. [Generated tool registry](TOOL_REGISTRY.json) The sample response lists the bundled cases. A first sample request returns a complete decision with `model_calls: 0` and `cost_usd: 0.0`.

In the archived December 5, 2026 hosted replay of `05d44b3`, 11/11 bundled samples opened, a target update survived a fresh function instance, and the hosted API returned citation pages and bid leveling. For the local Windows test inventory and full suite measured at this commit, see [Evaluation](EVALUATION.md#automated-tests).

## Hosting notes

- Vercel Functions have request duration and bundle-size limits. The default rules path is fast; large uploads and the optional local model are better suited to the Compose deployment.
- The hosted image does not install Tesseract. Scanned pages are surfaced for review rather than OCR'd there; the text-layer sample packages still run.
- SQLite in `/tmp` is a demo store, not a durable database. See [private deployment](PRIVATE_DEPLOYMENT.md) for the durable local/container path.
