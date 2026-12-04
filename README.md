# Pharos

**Spend only what the recovery target requires.**

Pharos is a procurement workbench and MCP specialist suite for construction equipment. It turns specifications, submittals, supplier quotes, and purchase-order dates into a buying brief that tells you what to pursue, what it costs, and whom to call. The workbench, API, and Amber-compatible MCP server share one decision engine.

![Pharos workbench showing the recovery recommendation, cost, controlling equipment, and options for a two-week target](docs/images/recovery-workbench.png)

## Try the buying decision

Clone the repository and run this from its root with [uv](https://docs.astral.sh/uv/) installed.

```sh
uv run --locked pharos-api
```

Open [the local workbench](http://127.0.0.1:8000), choose **Try a sample case**, and then change **Weeks to recover** from 2 to 4. Recalculate to save a second version of the brief. The [worked example](samples/buyer/target-tradeoff/) includes the source documents and schedule.

| Recovery target | Buyer action | Commercial result |
| --- | --- | --- |
| 2 weeks | Pursue the transformer substitution. | **$15,000** meets the target on conservative dates. |
| 4 weeks | Ask the switchgear vendor to confirm the factory slot. | The **$57,000** combined plan could recover six weeks. Maximum modeled avoided delay exposure is **$50,000**, leaving a **$7,000** gap. |

The second option costs **$42,000** more. Pharos shows when the buyer needs to investigate it and what evidence would support the decision. Open **Findings** to see source pages, or download either version of the brief with its next call.

## What buyers can do

- **Check a submittal or substitution.** Compare equipment to project requirements, screen site constraints, and route open items to the engineer or supplier.
- **Compare delivered bids.** Normalize scope and exclusions, re-add bid totals, and show separately sourced costs for missing scope. Preview terms from a vendor email before saving a quote.
- **Find and qualify vendors.** Screen a supplied registry and evidence packet against project criteria, including licensing, insurance, capacity, and documented claims.
- **Plan recovery.** Compare existing orders, substitutions, and expedite offers at the same handoff. See conservative dates, controlling PO lines, contract exposure, and the next action.

[Specialist guide](docs/SPECIALISTS.md) · [Input formats](docs/INPUTS.md) · [Architecture](ARCHITECTURE.md)

## Connect Amber or replay locally

Run the same workflow through an independent MCP client. It checks the two buying decisions and audits five competing bids.

```sh
uv run --locked python examples/judge_replay.py
```

For an MCP client using stdio, configure this command with the repository as its working directory.

```sh
uv run --locked python -m pharos.server
```

`docker compose up --build` brings up the [workbench](http://127.0.0.1:8000) and Streamable HTTP MCP at `http://127.0.0.1:8808/mcp`. The default path runs locally without a model or API key. [Deployment guide](docs/PRIVATE_DEPLOYMENT.md) · [14-tool registry](docs/TOOL_REGISTRY.json)

## Models, cost and speed

| Path | Original three manufacturer PDFs | Median tool time per PDF | Model calls / total tokens | Model API fees |
| --- | ---: | ---: | ---: | ---: |
| Rules, default | 17/17 | 131 ms | 0 / 0 | $0 |
| Rules plus local Qwen2.5 0.5B review | 17/17 | 10.74 s | 3 / 2,075 | $0 in third-party charges |

These timings measure tool execution on the benchmark laptop. Each run returns live latency and model usage. Evidence confidence describes how complete and well supported the inputs are. Outcome probabilities require separate calibration. The independent Round 2 set scored **6/11 scenarios and 60/66 items** on its first run; a labeled post-hoc regression on the unchanged set scored **10/11 and 65/66**. [Benchmark and evidence details](docs/BLIND_EVAL.md)

## Verify

```sh
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked python examples/mcp_verify.py
```

The expanded manufacturer probe matched **32/32 field-and-page checks** on five publisher PDFs. A separate replay verified **268/268 source citations** by hash, page, and quoted text. [Reproduce the checks and view frozen results](docs/BLIND_EVAL.md) · [Submission walkthrough](docs/SUBMISSION.md) · [MIT license](LICENSE)

The [fresh Track 03 public-record holdout](docs/BLIND_EVAL.md#track-03-fresh-public-record-holdout) matched **7/9 scenarios and 47/50 checks** on the tagged engine. It uses normalized public inputs and reviewer-authored labels frozen before scoring.
