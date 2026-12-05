# Pharos

**A procurement workbench and MCP specialist suite for construction equipment.**

Pharos turns specifications, submittals, supplier quotes, and purchase-order dates into a buying brief: which option meets the schedule target, what it costs, which order controls the handoff, and whom to call next. The workbench, API, and MCP server share one Python decision engine.

[**Live demo**](https://pharos-five-delta.vercel.app) · Kaya AI Grand Challenge · Track 03: Vertical Agents · [Submission build](https://github.com/kittu181707/pharos/releases/tag/v0.2.0-kaya-track03)

![Pharos workbench showing the recommendation, cost, controlling equipment, and options for a two-week recovery target](docs/images/recovery-workbench.png)

## Quick start

With [uv](https://docs.astral.sh/uv/) installed:

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and choose **Try a sample case**. The default path uses no model or API key.

The [hosted workbench](https://pharos-five-delta.vercel.app) runs the same sample flow without a local install. Its state is per Vercel Function instance and resets on cold starts; use the local or Docker deployment for durable cases. [Vercel deployment notes](docs/DEPLOY_VERCEL.md).

### Try the buying decision

In the [synthetic data hall case](samples/buyer/target-tradeoff/), change only **Weeks to recover** from 2 to 4 and recalculate:

- **2 weeks:** The **$15,000** transformer substitution meets the target on conservative dates. Switchgear controls the handoff.
- **4 weeks:** Ask the switchgear vendor to confirm the factory slot. The **$57,000** combined plan could recover **6 weeks** if confirmed. It costs **$7,000** more than the **$50,000** in modeled delay costs it could avoid.

Open **Findings** for source citations and **History** to compare the two versions. Download either brief for handoff.

## Specialist tools

Seven specialist jobs share **14 MCP tools** and **20 JSON schemas**. Tool responses include structured results, source references, evidence confidence, and human handoff details.

- **Compliance:** Compare supplier submittals against project requirements and cite both documents.
- **Discovery:** Screen products from a supplied catalog and suppliers from a supplied registry.
- **Change impact:** Check substitution effects on site constraints and draft follow-up questions.
- **Delivery risk:** Rank controlling purchase orders, calculate arrival ranges, and model dependencies.
- **Bid leveling:** Re-add totals, compare delivered scope, and flag exclusions or qualifications.
- **Vendor pre-qualification:** Review licensing, insurance, safety, financial, legal, and capacity evidence.
- **Recovery planning:** Compare existing orders, substitutions, and expedite offers against a common milestone.

[Tool guide](docs/SPECIALISTS.md) · [MCP registry](docs/TOOL_REGISTRY.json) · [Input formats](docs/INPUTS.md) · [Architecture](ARCHITECTURE.md)

## Connect an MCP client

For **stdio**, configure Amber or another MCP client to launch this command from the repository root:

```sh
uv run --locked python -m pharos.server
```

For **Streamable HTTP**, run `docker compose up --build`. The workbench is at [localhost:8000](http://127.0.0.1:8000), and the MCP endpoint is `http://127.0.0.1:8808/mcp`. See [private deployment](docs/PRIVATE_DEPLOYMENT.md).

Replay both buying decisions and a five-bid comparison through an independent MCP client:

```sh
uv run --locked python examples/judge_replay.py
```

## Measured results

- **Fresh public-record holdout:** **7/9** exact scenarios and **47/50** labeled checks across five public purchasing records.
- **Independently authored evaluations:** Round 1 first run **16/29** scenarios and **148/205** checks; Round 2 first run **6/11** and **60/66**. The post-hoc same-set regressions reached **28/29** and **203/205** for Round 1, and **10/11** and **65/66** for Round 2.
- **Publisher PDFs and citations:** **32/32** field-and-page checks across five PDFs; **268/268** source citations verified by hash, page, and quoted text in a separate audit.
- **[GitHub CI](https://github.com/kittu181707/pharos/actions/runs/47477514676):** **340 tests passed**, 1 skipped, and **14/14 MCP tools** passed both directly and in a network-disabled Docker container.

[Evaluation reports and reproduction commands](docs/BLIND_EVAL.md) · [Data provenance](docs/DATA.md)

### Models, cost, and response time

On the original three manufacturer PDFs, both paths matched **17/17** field checks:

- **Default rules:** **131 ms** median tool time per PDF, **0** model calls, **$0** in model API fees.
- **Optional local Qwen2.5 0.5B via Ollama:** **10.74 s** median per PDF, **3** calls and **2,075** tokens across the benchmark, **$0** in third-party model API fees.

Each tool response reports its own runtime and model usage. [Benchmark details](docs/BLIND_EVAL.md#publisher-documents)

## Run the checks

```sh
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked python examples/mcp_verify.py
```

[Submission walkthrough](docs/SUBMISSION.md) · [MIT license](LICENSE)
