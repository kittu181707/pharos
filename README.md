# Pharos

Pharos gives Amber evidence-linked procurement specialists. It turns project documents and job-site media into cited findings, then uses deterministic rules to assess compliance, bids, vendor qualifications, and recovery options.

**Kaya AI Grand Challenge · Track 03, Vertical Agents · Students division**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

## Verification at a glance

| Evaluation | Result | Evidence |
| --- | --- | --- |
| **Track 03 public procurement replay** | Measured at this commit. **9/9 scenarios**, **50/50 labeled checks** on the Newark, Greenville, Landis, and Dothan purchasing records. | [Scoreboard](docs/EVALUATION.md#scoreboard-measured-at-this-commit) |
| **Independent Round 1 replay** | Measured at this commit. **28/29 scenarios**, **204/205 checks**, **0 false approvals**. | [Scoreboard](docs/EVALUATION.md#scoreboard-measured-at-this-commit) |
| **Submittal decisions and citations** | Measured at this commit. **300/300** generated submittal packages passed with **0 false approvals**. The separate Round 1 replay verified **269/269** emitted citations against source text. | [Scoreboard](docs/EVALUATION.md#scoreboard-measured-at-this-commit) |
| **Vendor and product discovery** | Measured at this commit. **155/155** leads verified real across **8** recorded vendor needs. **18/18** expected product equivalents across **10** needs, with **0 false matches among 90 candidates**. | [Discovery benchmark](docs/PUBLIC_VENDOR_DISCOVERY.md#coverage-benchmark) |
| **Frozen stress v2 replay** | Development set. Measured at this commit. **40/40** exact decisions, **38/40** cases passing all checks, **0 false approvals across 40 cases**. Archived first run: **23/40** exact decisions and **0 false approvals**. | [Set history](docs/EVALUATION.md#fresh-sealed-sets-and-development-sets) |
| **MCP contracts and latency** | Measured at this commit. **41/41** default-stdio calls over **21** tools with **17** mapped fixture claims checked. **520/520** schema-valid in-process calls across **26** tools, including offline and unavailable responses. Extended benchmark **8/8** checks, p95 **793.483 ms** across **24** requests against a **2,500 ms** objective. | [Scoreboard](docs/EVALUATION.md#scoreboard-measured-at-this-commit) |
| **Lead-time planning** | Measured at this commit. On **16** held-out electrical quotes, reference-table P50 MAE was **48.8 weeks** and the chronological baseline MAE was **51.24 weeks**. The predictor uses source-group holdout with later quotes eligible for its reference pool. With thin evidence, use conditional planning ranges and confirm supplier dates and dependencies. | [Lead-time backtest](docs/LEAD_TIME_PREDICTION.md#reference-table-backtest) |
| **Rules, local Qwen, hosted Claude** | Archived paired comparison. Rules alone, rules + local `qwen2.5:0.5b`, and rules + Claude Sonnet via Claude Code CLI each scored **194/195** field checks across **5** sample packages and **50/50** decision checks across **9** Track 03 packages. Both model arms added **0** verified leads. Median / p95 per call over **24 calls per model** was **7.56 / 12.06 s** local and **7.98 / 8.53 s** hosted, including CLI startup for Claude. End-to-end, rules took **3.06 s**, local **192.25 s**, and hosted **191.98 s**. | [Benchmark JSON](eval/results/local_model_benchmark-track03-local-vs-claude.json) · [Method](docs/PRIVATE_DEPLOYMENT.md#paired-hosted-comparison) |
| **Windows test suite** | Measured at this commit on Windows. Collected 2,456 tests. Full suite: **2,360 passed, 96 skipped, 0 failed**. | [Test commands](docs/EVALUATION.md#automated-tests) |
| **Final fresh sealed batch** | 40 cases from an independent author, first and only run: **25/40** exact decisions, **0 false approvals** (all misses were cautious holds). | [Sealed sets](docs/EVALUATION.md#fresh-sealed-sets-and-development-sets) |
| **Buyer walkthrough** | One procurement reviewer on a transformer bid packet: Pharos matched their call and raised three follow-ups for Purchasing. The reviewer checked the cited pages. Qualitative, untimed. | [Walkthrough](docs/BUYER_WALKTHROUGH.md) |

Measured at this commit with native media disabled, the MCP registry lists **21** default stdio tools, **25** standard HTTP tools, **18** baseline authenticated HTTP tools, and **24** opt-in authenticated specialist tools. The checkout has 70 FastAPI `APIRoute` registrations including the nested router, 60 unique `/api` paths, and 62 OpenAPI path-method pairs, plus **33** exported JSON Schema files under `schemas/`. [All profiles, including native media](docs/SPECIALISTS.md) · [Generated tool registry](docs/TOOL_REGISTRY.json)

## Try Pharos

| Check | What it shows |
| --- | --- |
| [Live workbench](https://pharos-five-delta.vercel.app/) · [Demo video](https://www.youtube.com/watch?v=V7tdCIW-b28) · [Pitch deck](pitch/Pharos_Pitch_Deck.pptx) | Inspect page-highlighted citations, apply revisions, level bids, and vet vendors. |
| `uv run --locked python scripts/run_all_evals.py --fixture-only --stdout` | Replay utility procurement, schedule simulation, mocked guard controls, default stdio contracts, and recorded discovery. |
| `uv run --locked python examples/amber_procurement_pipeline.py --out amber-trace.json` | Chain discovery, compliance, bid award, schedule risk, and a recovery brief. [Pipeline](docs/HANDOFF_PIPELINE.md) |
| `make private` | Start loopback FastAPI and Streamable HTTP MCP with optional local Ollama. [Private deployment and authenticated launch](docs/PRIVATE_DEPLOYMENT.md) |

![Pharos recovery brief with controlling equipment, recovery options, and the next call](docs/images/recovery-brief.jpg)

[Specialist contracts](docs/SPECIALISTS.md) · [Track 03 evidence map](docs/TRACK03_COMPLIANCE.md) · [Full evaluation and archived results](docs/EVALUATION.md) · [Commercial review](docs/COMMERCIAL_REVIEW.md) · [Native job-site media](docs/NATIVE_JOB_SITE_MEDIA.md)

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

**Quick start (Python 3.12+ and [uv](https://docs.astral.sh/uv/)):**

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open http://127.0.0.1:8000, or connect Amber over MCP (`uv run --locked python -m pharos.server` for `stdio`, or `make private` for Streamable HTTP).

## Team

- **Yarra Vivek** — Vignan's LARA Institute of Technology & Science (*Students division*)
- **Sontineni Sai Krishna Chowdary** — Vignan's LARA Institute of Technology & Science (*Students division*)
