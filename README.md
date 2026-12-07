# Pharos

**Evidence-first procurement screening for bids, submittals, vendors and lead times.** Pharos shows which inputs support a decision and which questions still need a buyer, supplier or engineer.

**Kaya AI Grand Challenge · Track 03: Vertical Agents · Students division**

**[Public workbench demo (earlier release)](https://pharos-five-delta.vercel.app)** · **[Demo video (4:57)](https://www.youtube.com/watch?v=V7tdCIW-b28)** · **[Evaluation](docs/EVALUATION.md)** · **[Tool contracts](docs/SPECIALISTS.md)**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
![MCP tools](https://img.shields.io/badge/MCP%20tools-18-1f4fd8)
![Default deterministic path](https://img.shields.io/badge/default-no%20model%20API%20fees-success)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

![Pharos recovery brief: the answer, the controlling equipment, the recovery options and the next call, from five uploaded project documents](docs/images/recovery-brief.jpg)

## The problem

Data centers wait on electrical equipment. Transformers and switchgear can take 52 to 160 weeks to arrive, so vendors offer faster alternates every week. A document check flags the deviation. It does not tell the buyer what the swap breaks on site, what it costs, or whether it moves the energization date.

An alternate can ship 52 weeks early and recover only 2, because a different order controls the milestone. A unit can weigh 4,100 kg when the freight elevator takes 3,600 kg. Procurement teams find this out days later, in spreadsheets and email threads.

## What Pharos does

Pharos exposes 18 default MCP tools, plus opt-in native media. Outputs carry evidence references where available, distinguish caller-supplied facts from verified sources, and can abstain. Local MCP clients have been tested; Kaya Amber integration has not been independently verified.

| Job | Tools | The question it answers |
| --- | --- | --- |
| Compliance | `check_submittal`, `compare_substitution` | Does the submittal meet the specification, and what changed? |
| Discovery | `find_alternatives`, `discover_vendors` | Which supplied products or vendors can meet the requirement? |
| Change impact | `screen_consequences`, `check_elevator_load` | Does the change fit the route, floor, door, clearance and cooling? |
| Delivery risk | `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path` | Which order controls the date, and when will it arrive? |
| Commercial | `level_bids`, `level_recovery_quote`, `preview_expedite` | What is the delivered cost and the exact premium? |
| Vendor qualification | `prequalify_vendor` | Does the vendor evidence meet the buyer's criteria? |
| Historical forecast | `forecast_lead_time` | Does prior observable history support a delivery estimate and range? |
| Schedule interoperability | `import_project_schedule`, `simulate_schedule_risk` | What does a reviewed XER/XML export contain, and what happens under supplied scenarios? |
| Record linkage | `link_procurement_records` | Which cited ERP, schedule, or submittal rows share exact anchors, and where do they conflict? |
| Recovery decision | `recovery_brief` | Which plan meets the target, and who is called next? |

Specialists publish typed output schemas and return native structured JSON over MCP. The [product verification guide](docs/PRODUCT_VERIFICATION.md) covers local setup, restart recovery, runtime contracts, and limits. Selected [handoffs](docs/MCP_HANDOFF_MATRIX.md) were tested; they are not a guarantee of arbitrary orchestration.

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

- **Show the basis for a finding.** Supported document quotations are checked against their recorded page and hash. Caller-supplied facts and derived calculations are not independent source verification.
- **Five labels, never "approved".** *Conclusive*, *cleared*, *needs engineer*, *not stated* and *could not read*. Electrical judgement stays with the engineer of record.
- **Requests, not guesses.** A missing or unreadable value becomes a drafted request to the vendor. A cost appears only when a quote states it.
- **Keep evidence coverage separate from reliability.** An evidence score is not a calibrated probability of a correct decision.
- **Versioned local case records.** Durable history requires a configured persistent store. The public demo is not an approved location for confidential uploads.

## How it works

```mermaid
flowchart LR
  UI[React workbench] --> API[FastAPI]
  MCP[Compatible MCP client] --> MCPT[stdio / Streamable HTTP]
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

One deterministic Python engine serves the workbench, the REST API and the MCP server. Documents become typed facts with their sources. The schedule model places every required purchase order line on the project calendar and finds the controlling handoff. The recovery planner compares keep, substitute, expedite and combined options at the same milestone. Published JSON Schemas define the tool contracts. More detail: [Architecture](ARCHITECTURE.md).

**Jobsite media (opt-in).** The workbench supports media uploads and short
camera or microphone capture in the local and authenticated private profiles.
Review timestamped clips, original playback, and evidence overlays. Capture
does not populate procurement decisions. [Setup, formats and measured limits](docs/NATIVE_JOB_SITE_MEDIA.md).

**Models, cost and speed.** The default deterministic path can run without a model or API key; optional public catalogue lookups need network access. Local inference can avoid third-party model API charges but still uses hardware and electricity. See the [local MCP workload](docs/LOCAL_MCP_WORKLOAD.md) and [local model limitations](docs/HYBRID_STAGE_PROFILE.md) rather than treating a smoke-run timing as a production estimate.

## Results and open work

| Evidence | Scope |
| --- | --- |
| [Track 03 public-record replay](docs/TOOL_EVALUATION_COVERAGE.md) | 50 / 50 retained checks across nine scenarios; original run was 47 / 50. This is a regression replay, not a fresh blind score. |
| [Labeled tool coverage](docs/TOOL_EVALUATION_COVERAGE.md) | Four original tools have retained labels. Compare that historical coverage with the RC contract and additional authored checks, not industry accuracy. |
| [Authenticated local workload](docs/LOCAL_MCP_WORKLOAD.md) | 936 tool calls in one synthetic loopback run. It does not establish production capacity or Amber interoperability. |
| [Remediation checklist](docs/REMEDIATION_STATUS.md) | Scoped implementation, remaining work, and outside evaluation and deployment dependencies. |

Historical reports and reproduction commands: [evaluation details](docs/EVALUATION.md).

## Demo video

[![Watch the 4:57 Pharos demo on YouTube](https://img.youtube.com/vi/V7tdCIW-b28/maxresdefault.jpg)](https://www.youtube.com/watch?v=V7tdCIW-b28)

The 4:57 walkthrough uploads an example project package, reads the answer and its sources, applies a vendor revision, levels five bids, vets vendors, and calls the same tools over MCP.

## Reproduce the judging demo

From this checkout,
run the deterministic showcase through a real local MCP session:

```sh
uv run --locked python examples/judge_release_check.py
```

The synthetic Harbor case checks an exact model and five specification
requirements, applies the supplier revision, and keeps the cooling hold
visible even though the revised lift fits and the schedule target is met.
The commercial controls are separate scenarios, not inputs to Harbor.
See [the five-minute runbook](docs/HACKATHON_RELEASE.md#five-minute-storyboard)
for narration, scope and limits. No account key, paid model call, live Amber
connection or product approval is part of this demonstration.

**Release-candidate evidence:** [Kaya requirements, evaluation commands and limits](docs/KAYA_RC_REQUIREMENTS.md).

## Run it

Requirements: Python 3.12+ and [uv](https://docs.astral.sh/uv/). No API key or model is needed.

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open http://127.0.0.1:8000 and choose **Try a sample case**, or upload your own documents. Ready-to-upload packages are in [`demo/`](demo/).

Connect a compatible MCP client locally:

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
| `tests/` | Automated regressions and integration tests |

## Built with

Python · FastAPI · Pydantic · pdfplumber · Model Context Protocol · React · TypeScript · Vite · SQLite · uv · Docker · Vercel · Qwen2.5 (optional, local)

## Team

- **Yarra Vivek**, Vignan's LARA Institute of Technology & Science
- **Sontineni Sai Krishna Chowdary**, Vignan's LARA Institute of Technology & Science

[MIT License](LICENSE)

For optional, source-linked manufacturer product lookup without a supplied catalogue, see [Public product lookup](docs/PUBLIC_CATALOGUE.md). It does not replace exact-configuration review.

### Remediation evidence

See [the item-by-item status ledger](docs/REMEDIATION_STATUS.md) for verified scope and open prerequisites. Local model smoke results, private HTTP setup, planning interfaces, and SQLite recovery procedures are documented in [Hybrid extraction](docs/HYBRID_EXTRACTION.md), [Private HTTP](docs/PRIVATE_HTTP.md), [Procurement planning](docs/PROCUREMENT_PLANNING.md), [SQLite operations](docs/SQLITE_OPERATIONS.md), and [Offline install](docs/OFFLINE_INSTALL.md). The CI MCP artifact is a per-tool contract regression report, not an independent accuracy benchmark.
