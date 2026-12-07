# Pharos

**Evidence-linked procurement specialists for Amber: documents to cited facts to deterministic recovery decisions.**

**Kaya AI Grand Challenge · Track 03: Vertical Agents · Students division**

**[Live workbench](https://pharos-five-delta.vercel.app)** · **[Demo video (4:57)](https://www.youtube.com/watch?v=V7tdCIW-b28)** · **[Track 03 compliance map](docs/TRACK03_COMPLIANCE.md)** · **[Evaluation](docs/EVALUATION.md)** · **[Tool contracts](docs/SPECIALISTS.md)**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
![MCP tools](https://img.shields.io/badge/MCP%20tools-18-1f4fd8)
![API routes](https://img.shields.io/badge/API%20routes-57-1f4fd8)
![Model cost](https://img.shields.io/badge/model%20cost-%240%20per%20run-success)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

![Pharos recovery brief: the answer, the controlling equipment, the recovery options and the next call, from five uploaded project documents](docs/images/recovery-brief.jpg)

## The problem

Data centers wait on electrical equipment. Transformers and switchgear can take 52 to 160 weeks to arrive, so vendors offer faster alternates every week. A document check flags the deviation. It does not tell the buyer what the swap breaks on site, what it costs, or whether it moves the energization date.

An alternate can ship 52 weeks early and recover only 2, because a different order controls the milestone. A unit can weigh 4,100 kg when the freight elevator takes 3,600 kg. Procurement teams find this out days later, in spreadsheets and email threads.

## Specialist suite (18 MCP tools & 57 API routes)

Every tool is callable independently over MCP (`stdio` or Streamable HTTP) or FastAPI REST, accepts structured JSON, returns structured JSON with citations, confidence scores, and human-handoff flags, and shares one data model so one specialist's output feeds the next.

| Domain | Registered MCP Tools (`pharos.server`) | What It Answers |
| --- | --- | --- |
| **Spec & Submittal Compliance** | `check_submittal`, `compare_substitution` | Does the submittal meet the specification and standards, and what changed? |
| **Change Impact & Logistics** | `screen_consequences`, `check_elevator_load` | Does the change fit the route, freight elevator, door, clearance, and cooling? |
| **Product Discovery** | `find_alternatives` | Which supplied products across 9 equipment categories meet the requirement? |
| **Schedule & Delivery Risk** | `assess_delivery_risk`, `assess_stage_path`, `import_project_schedule`, `simulate_schedule_risk` | Which PO line controls energization, and what do P6/MSP schedules and Monte Carlo P10–P95 runs show? |
| **Lead-Time Prediction** | `estimate_arrival`, `forecast_lead_time` | When will equipment arrive on site, with conformal empirical intervals and drift checks? |
| **Commercial & Bid Leveling** | `level_bids`, `level_recovery_quote`, `preview_expedite` | What is the leveled delivered cost, scope gap, and exact expedite premium? |
| **Vendor Discovery & Prequalification** | `discover_vendors`, `prequalify_vendor` | Which real suppliers qualify under country rulebooks, entity graphs, and evidence checks? |
| **Cross-System Linking** | `link_procurement_records` | How do Spec Tags, Submittals, ERP POs, P6 Activities, Bids, and Site Media match? |
| **Recovery Decision** | `recovery_brief` | Which plan meets the recovery target, and who is called next? |

Additional extended REST specialists in `pharos.api` (`GET /api/tools/extended`) expose `ingest_jobsite_media`, `evaluate_bid_tco_npv`, `check_standards_and_multilingual`, `trace_decision_provenance`, and `create_adjudication_packet`. Full contract reference: [docs/SPECIALISTS.md](docs/SPECIALISTS.md) and [docs/TOOL_REGISTRY.json](docs/TOOL_REGISTRY.json).

### A worked decision

The buyer uploads the specification, the original submittal, the vendor's alternate, the site logistics plan, and the schedule, and asks for 4 weeks back.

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

- **A source behind every number.** Each value carries document, revision, page, and verbatim quote. Quotes not verified on their source page are dropped.
- **Five labels, never "approved".** *Conclusive*, *cleared*, *needs engineer*, *not stated*, and *could not read*. Electrical judgement stays with the engineer of record.
- **Requests, not guesses.** Missing or unreadable values become drafted vendor requests. Costs appear only when an explicit quote states them.
- **Confidence with its basis.** Every response reports its confidence, basis, and decisions that remain with a person.
- **Memory & provenance.** Every document revision, decision version, workflow checkpoint, and end-to-end provenance DAG is persisted and auditable.

## How it works

```mermaid
flowchart LR
  UI[React workbench] --> API[FastAPI]
  MCP[Amber or any MCP client] --> MCPT[stdio / Streamable HTTP]
  API --> ENGINE[Python decision engine]
  MCPT --> ENGINE
  ENGINE --> DOC[Document & multimodal intake]
  ENGINE --> SCHED[Schedule, Monte Carlo & forecasting]
  ENGINE --> BID[Commercial leveling & TCO/NPV]
  ENGINE --> VENDOR[Vendor discovery & prequalification]
  DOC --> DB[(SQLite / PostgreSQL store)]
  SCHED --> DB
  BID --> DB
  VENDOR --> DB
```

One deterministic Python engine serves the React workbench, FastAPI, and the MCP server. Documents and job-site media become typed facts with source citations. The schedule and forecasting modules place every PO line on the project calendar, run dependency-aware Monte Carlo simulations, and compute conformal arrival intervals. Every response reports its own latency, model calls, tokens, and fees.

**Models, cost, and speed:** The default path makes zero external model calls and requires no network or API key: **$0 per run** and **15.6 ms** median per bundled tool call. Optional local open-weight models (`qwen2.5:0.5b`, `qwen2.5:3b`, `qwen2.5:7b`, `ministral-3b`) run fully offline via Ollama at **$0** in third-party API fees.

## Results

| Evaluation | Result |
| --- | --- |
| Track 03 public-record set (Newark, Greenville Utilities, Town of Landis, Dothan) | **9 / 9 scenarios, 50 / 50 checks** |
| Public-record Round 2 suite | **11 / 11 scenarios, 66 / 66 checks** |
| Independently authored Round 1 suite | **28 / 29 scenarios, 204 / 205 checks** |
| Source citations verified by document hash, page, and verbatim quote | **269 / 269** |
| Labeled submittal checks (`eval/audit_procurement.py`) | **132**, with **0 false approvals** and **0 false rejections** |
| Manufacturer and publisher PDFs, field and page checks | **32 / 32** |
| UFGS 26 11 16 guide specification checks | **4 / 4** |
| MCP tools exercised offline with networking disabled | **14 / 14** core tools verified; **18** MCP tools registered |

Reproduce every number and inspect reports in [docs/EVALUATION.md](docs/EVALUATION.md).

## Demo video

[![Watch the 4:57 Pharos demo on YouTube](https://img.youtube.com/vi/V7tdCIW-b28/maxresdefault.jpg)](https://www.youtube.com/watch?v=V7tdCIW-b28)

The 4:57 walkthrough uploads a project package, inspects the recovery brief and source highlights, applies a vendor revision, levels five bids, vets vendors, and calls the same tools over MCP.

## Run it

**Prerequisites:** Python 3.12+ and [uv](https://docs.astral.sh/uv/). No API key or external model is needed.

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open http://127.0.0.1:8000 and choose **Try a sample case**, or upload documents from [`demo/`](demo/).

**Connect Amber or any MCP client:**

```sh
uv run --locked python -m pharos.server          # stdio
docker compose up --build                         # Streamable HTTP at http://127.0.0.1:8808/mcp
```

For air-gapped environments, hardware-tiered local open-weight model profiles, and offline checksum verification, see [docs/PRIVATE_DEPLOYMENT.md](docs/PRIVATE_DEPLOYMENT.md).

## Repository map

- `pharos/` — Python decision engine, MCP server (`server.py`), FastAPI app (`api.py`), document/multimodal parsers, schedule/forecasting, commercial leveling, vendor prequalification, persistence, and security
- `ui/` — React workbench
- `schemas/` — 20 published JSON Schemas for tool contracts
- `eval/` — Blind evaluation harness, public-record preparation scripts, and frozen JSON reports (`eval/results/`)
- `samples/` & `demo/` — Public records and sample packages authored by the team
- `docs/` — Core documentation and [Track 03 compliance map](docs/TRACK03_COMPLIANCE.md)
- `tests/` — Automated unit, integration, contract, and evaluation tests

## Built with

Python 3.12 · FastAPI · Pydantic v2 · Model Context Protocol (`mcp`) · `pdfplumber` · SQLite / PostgreSQL · React · Docker Compose · Ollama (optional local open-weight models)

## Team

- **Yarra Vivek** — Vignan's LARA Institute of Technology & Science (*Students division*)
- **Sontineni Sai Krishna Chowdary** — Vignan's LARA Institute of Technology & Science (*Students division*)
