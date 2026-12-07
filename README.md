# Pharos

**The procurement specialists Amber can trust.** Bids, submittals, vendors and lead times. Every answer sourced. Every week counted.

**Kaya AI Grand Challenge · Track 03: Vertical Agents · Students division**

**[Live workbench](https://pharos-five-delta.vercel.app)** · **[Demo video (4:57)](https://www.youtube.com/watch?v=V7tdCIW-b28)** · **[Evaluation](docs/EVALUATION.md)** · **[Tool contracts](docs/SPECIALISTS.md)**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
![Tests](https://img.shields.io/badge/tests-344%20passed-brightgreen)
![MCP tools](https://img.shields.io/badge/MCP%20tools-14-1f4fd8)
![Model cost](https://img.shields.io/badge/model%20cost-%240%20per%20run-success)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

![Pharos recovery brief: the answer, the controlling equipment, the recovery options and the next call, from five uploaded project documents](docs/images/recovery-brief.jpg)

## The problem

Data centers wait on electrical equipment. Transformers and switchgear can take 52 to 160 weeks to arrive, so vendors offer faster alternates every week. A document check flags the deviation. It does not tell the buyer what the swap breaks on site, what it costs, or whether it moves the energization date.

An alternate can ship 52 weeks early and recover only 2, because a different order controls the milestone. A unit can weigh 4,100 kg when the freight elevator takes 3,600 kg. Procurement teams find this out days later, in spreadsheets and email threads.

## What Pharos does

Pharos is a suite of seven specialist jobs, exposed as 14 MCP tools that Amber can call one at a time or together. Every tool takes structured input, returns structured JSON, and shows the document, revision, page and verbatim quote behind each value.

| Job | Tools | The question it answers |
| --- | --- | --- |
| Compliance | `check_submittal`, `compare_substitution` | Does the submittal meet the specification, and what changed? |
| Discovery | `find_alternatives`, `discover_vendors` | Which supplied products or vendors can meet the requirement? |
| Change impact | `screen_consequences`, `check_elevator_load` | Does the change fit the route, floor, door, clearance and cooling? |
| Delivery risk | `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path` | Which order controls the date, and when will it arrive? |
| Commercial | `level_bids`, `level_recovery_quote`, `preview_expedite` | What is the delivered cost and the exact premium? |
| Vendor qualification | `prequalify_vendor` | Does the vendor evidence meet the buyer's criteria? |
| Recovery decision | `recovery_brief` | Which plan meets the target, and who is called next? |

The outputs share one data format, so one specialist's result feeds the next.

### A worked decision

The buyer uploads the specification, the original submittal, the vendor's alternate, the site logistics plan and the schedule, and asks for 4 weeks back.

- **Answer:** *No, not from this swap alone.* The alternate ships 52 weeks earlier, but the main switchgear is due in week 80 and controls energization. The swap recovers at most 2 weeks.
- **Next call:** the switchgear vendor. Switchgear must be ready by week 78 for the 4-week target.
- **Findings:** the heaviest section is 4,100 kg plus 300 kg of rigging against a 3,600 kg freight elevator. The impedance change goes to the engineer of record with a drafted question. The missing heat loss becomes a vendor request.
- **Revision:** the vendor sends revision B with the load split in two. Pharos updates the same case and shows the elevator finding moving from *conclusive* to *cleared*.

| Source evidence | Vendor revision |
| --- | --- |
| ![Every value opens its source page with the line highlighted](docs/images/source-evidence.jpg) | ![Revision B updates the same decision and shows what changed](docs/images/vendor-revision.jpg) |
| **Bid leveling** | **Vendor desk** |
| ![Five bids leveled on one scope, with exclusions and arithmetic caught](docs/images/bid-leveling.jpg) | ![Vendors ranked from a sourced registry and pre-qualified](docs/images/vendor-desk.jpg) |

## Trust by design

- **A source behind every number.** Each value carries document, revision, page and verbatim quote. A quote that is not found on its page is dropped.
- **Five labels, never "approved".** *Conclusive*, *cleared*, *needs engineer*, *not stated* and *could not read*. Electrical judgement stays with the engineer of record.
- **Requests, not guesses.** A missing or unreadable value becomes a drafted request to the vendor. A cost appears only when a quote states it.
- **Confidence with its basis.** Every result states its confidence, what it rests on, and which decisions still belong to a person.
- **Memory.** Every document revision and every decision version is kept, with a diff between versions.

## How it works

```mermaid
flowchart LR
  UI[React workbench] --> API[FastAPI]
  MCP[Amber or any MCP client] --> MCPT[stdio / Streamable HTTP]
  API --> ENGINE[Python decision engine]
  MCPT --> ENGINE
  ENGINE --> DOC[Document evidence]
  ENGINE --> SCHED[Schedule and recovery]
  ENGINE --> BID[Commercial leveling]
  ENGINE --> VENDOR[Vendor screening]
  DOC --> DB[(SQLite case store)]
  SCHED --> DB
  BID --> DB
  VENDOR --> DB
```

One deterministic Python engine serves the workbench, the REST API and the MCP server. Documents become typed facts with their sources. The schedule model places every required purchase order line on the project calendar and finds the controlling handoff. The recovery planner compares keep, substitute, expedite and combined options at the same milestone. Twenty JSON Schemas define the tool contracts. More detail: [Architecture](ARCHITECTURE.md).

**Models, cost and speed.** The default path makes zero model calls and needs no network or API key: **$0 per run** and a median of **15.6 ms** per tool call. An optional local Qwen2.5 0.5B review runs fully offline for private deployments, also at $0 in model fees. Every response reports its own latency, model calls, tokens and fees.

## Results

| Evaluation | Result |
| --- | --- |
| Track 03 public-record set (Newark, Greenville Utilities, Landis, Dothan) | **9 / 9 scenarios, 50 / 50 checks** |
| Source citations verified by hash, page and quote | **268 / 268** |
| Labeled submittal checks | **132, with 0 false approvals and 0 false rejections** |
| Manufacturer and publisher PDFs | **32 / 32** field and page checks |
| MCP tools, offline client with networking disabled | **14 / 14** |
| Automated tests in CI | **344 passed** |

Method, every report and the commands to reproduce them: [docs/EVALUATION.md](docs/EVALUATION.md).

## Demo video

[![Watch the 4:57 Pharos demo on YouTube](https://img.youtube.com/vi/V7tdCIW-b28/maxresdefault.jpg)](https://www.youtube.com/watch?v=V7tdCIW-b28)

The 4:57 walkthrough uploads a real project package, reads the answer and its sources, applies a vendor revision, levels five bids, vets vendors, and calls the same tools over MCP.

## Run it

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/). No API key or model is needed.

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open http://127.0.0.1:8000 and choose **Try a sample case**, or upload your own documents. Ready-to-upload packages are in [`demo/`](demo/).

Connect Amber or any MCP client:

```sh
uv run --locked python -m pharos.server          # stdio
docker compose up --build                         # Streamable HTTP at http://127.0.0.1:8808/mcp
```

Verify:

```sh
uv run --locked python -m pytest -q
uv run --locked python examples/mcp_verify.py
```

## Repository

| Path | Contents |
| --- | --- |
| `pharos/` | Decision engine, REST API, MCP server and case store |
| `ui/` | React workbench (prebuilt into `ui/dist`) |
| `samples/` | Ready-to-run project packages with labels |
| `demo/` | The documents used in the demo video, ready to upload |
| `eval/` | Evaluation sets, sources and every recorded report |
| `schemas/` | Twenty JSON Schemas for the tool contracts |
| `docs/` | Tool contracts, input formats, evaluation, data, deployment |
| `tests/` | 344 automated tests |

## Built with

Python · FastAPI · Pydantic · pdfplumber · Model Context Protocol · React · TypeScript · Vite · SQLite · uv · Docker · Vercel · Qwen2.5 (optional, local)

## Team

- **Yarra Vivek**, Vignan's LARA Institute of Technology & Science
- **Sontineni Sai Krishna Chowdary**, Vignan's LARA Institute of Technology & Science

[MIT License](LICENSE)

For optional, source-linked manufacturer product lookup without a supplied catalogue, see [Public product lookup](docs/PUBLIC_CATALOGUE.md). It does not replace exact-configuration review.

### Remediation evidence

See [the item-by-item status ledger](docs/REMEDIATION_STATUS.md) for verified scope and open prerequisites. Local model smoke results, private HTTP setup, planning interfaces, and SQLite recovery procedures are documented in [Hybrid extraction](docs/HYBRID_EXTRACTION.md), [Private HTTP](docs/PRIVATE_HTTP.md), [Procurement planning](docs/PROCUREMENT_PLANNING.md), [SQLite operations](docs/SQLITE_OPERATIONS.md), and [Offline install](docs/OFFLINE_INSTALL.md). The CI MCP artifact is a per-tool contract regression report, not an independent accuracy benchmark.
