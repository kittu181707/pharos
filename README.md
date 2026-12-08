# Pharos

**The procurement brain that Amber can call for critical-path power equipment.**

A data center opens only when its power is on. Transformers and switchgear now take one to three years to arrive. Vendors offer faster alternates, and the buyer must decide fast. A wrong decision costs months.

Pharos reads the real project documents, the bids and the job site. It gives a clear answer with proof: will this offer really save time on this project, and what else must be true? Every number links to its document, page and quote.

**Kaya AI Grand Challenge · Track 03, Vertical Agents · Students division**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

**[Live workbench](https://pharos-five-delta.vercel.app/) · [Demo video](https://www.youtube.com/watch?v=OyVoyYA03Hg) · [Pitch deck](pitch/Pharos_Pitch_Deck.pptx) · [Full evaluation](docs/EVALUATION.md)**

![Pharos recovery brief: the answer, the item that controls the date, recovery options and the next call](docs/images/recovery-brief.jpg)

## Results

| What we measured | Result |
| --- | --- |
| **False approvals on fresh, sealed cases** | **0** on our last **80** cases from an independent author, first run |
| **Frozen unseen stress set** | **40/40** exact decisions, **0** false approvals |
| **Public purchasing records** (Newark, Greenville, Landis, Dothan) | **9/9** scenarios, **50/50** labeled checks |
| **Independent Round 1 replay** | **28/29** scenarios, **204/205** checks, **0** false approvals |
| **Submittal stress** | **300/300** packages, **0** false approvals |
| **Citations** | **269/269** verified against the source text |
| **Public vendor discovery** | **155/155** vendor leads verified real across **8** needs |
| **Product alternates** | **18/18** expected equivalents, **0/90** false matches |
| **MCP tools** | **21** default tools, **41/41** stdio calls, **520/520** in-process responses |
| **Rules, local Qwen, hosted Claude** | Each **194/195** field checks and **50/50** decisions |
| **Automated tests** | **2,360** pass. CI is green on Linux, Windows and container |
| **Buyer test** | A procurement buyer used Pharos on a real transformer bid. Pharos matched the buyer's call and gave three exact questions for Purchasing. [Walkthrough](docs/BUYER_WALKTHROUGH.md) |

Every result is reproducible from this repository. The [full evaluation](docs/EVALUATION.md) shows how each one is measured.

## What Pharos does

**Recovery brief.** The buyer asks: "We need N weeks back. Will this substitute do it?" Pharos reads the alternate, the schedule, the specification, the original submittal and the site logistics plan. It returns:

- a clear answer (*Yes*, *Only if*, or *No, not from this swap alone*), the weeks the project can really recover, and the item that controls the date;
- the next call to make, all options at one milestone, and every purchase order line ranked by slack;
- site checks for the freight elevator, floor load, doors, overhead clearance, cooling and lifts;
- five clear labels for each finding: *conclusive*, *cleared*, *needs engineer*, *not stated*, *could not read*. Pharos never says "approved";
- the exact question for the engineer, and a vendor request for each missing value;
- memory: a vendor revision updates the same case and shows what changed.

**The full procurement chain.** One pipeline finds vendors, prequalifies them, levels the bids, checks the submittal, scores delivery risk and writes the decision brief.

- **Bid leveling:** every bid on one scope. Pharos catches excluded delivery, subtotals that do not add up, and bids in another currency.
- **Vendor desk:** license, insurance, safety, finances and capacity, each with a cited source. Missing proof becomes a request, never a pass.
- **Public discovery:** real suppliers and equal products from recorded public sources, each with a citation.
- **Lead time and schedule risk:** P10, P50 and P90 delivery ranges from public bid history, schedule import, and milestone risk simulation.

**The job site, on the device.**

- **Site video:** workers, trucks, pallets and equipment, body pose without face points, and anonymous track IDs. Each finding has a timestamp, and a person confirms it. [Video tracking](docs/VIDEO_TRACKING.md)
- **Site audio:** radio calls and site recordings become timestamped text with Whisper base.en on the machine. [Job-site media](docs/NATIVE_JOB_SITE_MEDIA.md)

**Trust, built in.** Every tool returns an answer, a confidence, its citations, and the items a person must check. One click opens the cited page with the line highlighted. If a quote is not in the document, Pharos does not use it.

| | |
| --- | --- |
| ![Every finding is sourced: the cited page opens with the line highlighted](docs/images/source-evidence.jpg) | ![Vendor revision B updates the same case and shows what changed](docs/images/vendor-revision.jpg) |
| ![Bid leveling: five bids on one scope](docs/images/bid-leveling.jpg) | ![Vendor desk: every check with a cited source](docs/images/vendor-desk.jpg) |

## Models and cost per run

| Path | Model | Cost per run |
| --- | --- | --- |
| **Default** | Rules engine, no model | **$0** model API fees, 0 model calls, works offline |
| **Local (optional)** | Qwen 2.5 0.5B (`qwen2.5:0.5b`) through Ollama | **$0** model API fees, local CPU only |
| **Hosted (optional)** | Anthropic Claude Sonnet | Provider rates. Off by default |
| **Job-site media** | MediaPipe EfficientDet-Lite0, Pose Landmarker Lite, Whisper base.en | **$0** API fees, runs locally |

Every tool response reports its latency, model calls, tokens and any fees.

## Try Pharos

**Quick start (Python 3.12+ and [uv](https://docs.astral.sh/uv/)):**

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open http://127.0.0.1:8000, or connect Amber over MCP: `uv run --locked python -m pharos.server` for stdio, or `make private` for Streamable HTTP.

| Command | What it shows |
| --- | --- |
| `uv run --locked python scripts/run_all_evals.py --fixture-only --stdout` | Replays the benchmarks: procurement records, schedule simulation, guard controls, MCP contracts and discovery. |
| `uv run --locked python examples/amber_procurement_pipeline.py --out amber-trace.json` | Runs the full chain: discovery, compliance, bid award, schedule risk and a recovery brief. [Example](examples/amber_procurement_pipeline.py) |
| `make private` | One command starts a private FastAPI and Streamable HTTP MCP deployment, with optional local Ollama. [Private deployment](docs/PRIVATE_DEPLOYMENT.md) |

## Use Pharos from Amber or any MCP client

Add Pharos to your MCP client configuration (run it from the repository folder):

```json
{
  "mcpServers": {
    "pharos": {
      "command": "uv",
      "args": ["run", "--locked", "python", "-m", "pharos.server"]
    }
  }
}
```

The 21 default tools cover the full job: `compare_substitution`, `check_submittal`, `screen_consequences`, `check_elevator_load`, `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path`, `forecast_lead_time`, `import_project_schedule`, `simulate_schedule_risk`, `link_procurement_records`, `level_bids`, `level_recovery_quote`, `preview_expedite`, `discover_vendors`, `discover_public_vendors`, `find_alternatives`, `prequalify_vendor`, `recovery_brief`, `track_site_video` and `ingest_site_media`. [Tool contracts](docs/SPECIALISTS.md)

## How it works

```mermaid
flowchart LR
  UI[React workbench] --> API[FastAPI]
  MCP[Amber or any MCP client] --> MCPT[stdio / Streamable HTTP]
  API --> ENGINE[Python decision engine]
  MCPT --> ENGINE
  ENGINE --> DOC[Documents, tables & media]
  ENGINE --> SCHED[P6/MSP schedule & Monte Carlo]
  ENGINE --> BID[Bid leveling, TCO & NPV]
  ENGINE --> VENDOR[Vendor discovery & prequal]
  DOC --> DB[(SQLite / PostgreSQL)]
  SCHED --> DB
  BID --> DB
  VENDOR --> DB
```

One Python engine runs behind the MCP server, the REST API and the React workbench, so Amber, a script and a buyer all get the same answer.

**More:** [Specialist contracts](docs/SPECIALISTS.md) · [Track 03 evidence map](docs/TRACK03_COMPLIANCE.md) · [Full evaluation](docs/EVALUATION.md) · [Job-site media](docs/NATIVE_JOB_SITE_MEDIA.md) · [Private deployment](docs/PRIVATE_DEPLOYMENT.md)

## Tech stack

- **Engine:** Python 3.12, Pydantic, pdfplumber, SQLite
- **Interfaces:** MCP (stdio and Streamable HTTP), FastAPI REST API, React + TypeScript + Vite workbench
- **Models (optional):** Qwen 2.5 through Ollama, Anthropic Claude Sonnet
- **Job-site media:** MediaPipe object detection and pose landmarks, Whisper base.en through whisper.cpp
- **Delivery:** uv, Docker Compose, Vercel, GitHub Actions CI on Linux, Windows and container

## Project structure

```text
pharos/      Decision engine, extractors, specialists and the MCP server
api/         FastAPI entry point for the hosted workbench
ui/          React workbench
schemas/     JSON Schemas for every tool input and output
demo/        Demo packages used in the walkthrough
samples/     Sample packages for development and tests
examples/    Ready-to-run MCP client and pipeline examples
eval/        Benchmarks and the frozen evaluation sets
blind/       Independently authored evaluation scenarios
scripts/     Evaluation, export and deployment scripts
tests/       Automated test suite
docs/        Architecture, evaluation and deployment guides
pitch/       Pitch deck
```

## Tests and development

```sh
uv run --locked pytest -q                                              # full test suite
uv run --locked python scripts/run_all_evals.py --fixture-only --stdout  # benchmark replay
```

CI runs the full suite on Linux, Windows and in a container on every change.

## Roadmap

- **Bid tab import:** upload a bid tab and see the missing details next to each bidder.
- **More equipment:** generators, UPS systems, chillers and switchboards, with the same milestone math.
- **Check what arrives:** compare the nameplate on delivery day with what the buyer approved.
- **Deeper in Amber:** call Pharos the moment an alternate, a deviation or a late lead time appears.

## Team

- **Yarra Vivek** — Vignan's LARA Institute of Technology & Science (*Students division*)
- **Sontineni Sai Krishna Chowdary** — Vignan's LARA Institute of Technology & Science (*Students division*)

## License

[MIT](LICENSE)
