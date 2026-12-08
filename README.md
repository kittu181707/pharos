# Pharos

**Evidence-linked procurement specialists for Amber: project documents and job-site media to cited facts to deterministic recovery decisions.**

**Kaya AI Grand Challenge · Track 03: Vertical Agents · Students division**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
![MCP tools](https://img.shields.io/badge/MCP%20tools-21%20stdio%20%7C%2025%20HTTP-1f4fd8)
![Model cost](https://img.shields.io/badge/model%20cost-%240%20per%20run-success)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

Pharos exposes **21 default stdio tools, 25 standard HTTP tools, 18 baseline authenticated HTTP tools and 24 in the opt-in authenticated specialist profile**, with native media disabled. FastAPI has **60 `/api` route registrations across 53 unique paths**. Document-derived findings can cite verified text by document and page. Calculations may also use caller-supplied inputs and recorded data. Responses carry review or handoff information according to the tool contract, and the deterministic path costs **$0** in model fees. [Generated tool registry](docs/TOOL_REGISTRY.json)

![Pharos recovery brief: the answer, the controlling equipment, the recovery options and the next call, from five uploaded project documents](docs/images/recovery-brief.jpg)

---

## Judge in 5 minutes

| Check | Command or Link | What It Shows |
| --- | --- | --- |
| **Live workbench** | https://pharos-five-delta.vercel.app/ | Upload project packages, inspect page-highlighted citations, apply revisions, level bids, and vet vendors |
| **Demo video (4:57)** | https://www.youtube.com/watch?v=V7tdCIW-b28 | End-to-end walkthrough across compliance, revisions, bid leveling, vendor vetting, and MCP tool calls |
| **Fast judge replay** | `uv run --locked python scripts/run_all_evals.py --fixture-only --stdout` | Runs the utility procurement records, default stdio contracts, schedule simulation, and mocked guard controls without traversing the sealed tree |
| **End-to-end pipeline** | `uv run --locked python examples/amber_procurement_pipeline.py --out amber-trace.json` | Chains discovery, compliance, bid award, schedule risk, and recovery brief using shared contracts |
| **Private offline stack** | `make private` | Launches loopback FastAPI and unauthenticated Streamable HTTP MCP, with optional local Ollama. [Authenticated specialist launch](docs/PRIVATE_DEPLOYMENT.md#authenticated-specialist-profile) |

---

## Capabilities & Documentation

| Feature | Summary | Documentation |
| --- | --- | --- |
| **Specialists & tool contracts** | 21 default-stdio MCP tools (25 over HTTP) and 31 exported JSON Schemas across compliance, discovery, schedule, bids, vendors, and recovery | [`docs/SPECIALISTS.md`](docs/SPECIALISTS.md) · [`docs/TOOL_REGISTRY.json`](docs/TOOL_REGISTRY.json) |
| **End-to-end pipeline** | Five MCP specialists pass evidence into a local decision brief; missing qualification evidence stops the chain | [`docs/HANDOFF_PIPELINE.md`](docs/HANDOFF_PIPELINE.md) |
| **MCP server & compliance** | `stdio` and Streamable HTTP (`0.3.0`) with bearer auth, idempotency keys, and structured errors | [`docs/TRACK03_COMPLIANCE.md`](docs/TRACK03_COMPLIANCE.md) · [`docs/TRACK03_JD_MATRIX.md`](docs/TRACK03_JD_MATRIX.md) |
| **Local model extraction** | Optional offline open-weight review (`qwen2.5:0.5b` / `ministral-3b` / `qwen2.5:7b`) with deterministic quote verification | [`docs/HYBRID_EXTRACTION.md`](docs/HYBRID_EXTRACTION.md) · [`docs/HYBRID_STAGE_PROFILE.md`](docs/HYBRID_STAGE_PROFILE.md) |
| **Video tracking (real footage)** | Archived CPU throughput of 1.58–1.99 processed frames/s on three Wikimedia Commons clips | [`docs/VIDEO_TRACKING.md`](docs/VIDEO_TRACKING.md) |
| **Audio & job-site media** | Archived local speech runtime of 0.16–0.34× clip duration on four public-domain recordings, plus timestamped media intake | [`docs/NATIVE_JOB_SITE_MEDIA.md`](docs/NATIVE_JOB_SITE_MEDIA.md) |
| **Public product and vendor discovery** | Opt-in exact-model search over an indexed set of public dry-type transformer datasheets, plus key-less public registry vendor leads with country/entity/signature prequalification | [`docs/PUBLIC_VENDOR_DISCOVERY.md`](docs/PUBLIC_VENDOR_DISCOVERY.md) · [`docs/VENDOR_EVIDENCE.md`](docs/VENDOR_EVIDENCE.md) |
| **Bid leveling & commercial award** | Scope alignment, hidden exclusion detection, cash-flow NPV, loss-capitalized TCO, and warranty comparison | [`docs/BID_LEVELING.md`](docs/BID_LEVELING.md) · [`docs/COMMERCIAL_REVIEW.md`](docs/COMMERCIAL_REVIEW.md) |
| **Lead-time calibration** | Archived USAID SCMS health-commodity cohort, 1,642 held-out shipments. P10–P90 coverage rose from 0.7083 to 0.8246 | [`docs/LEAD_TIME_PREDICTION.md`](docs/LEAD_TIME_PREDICTION.md) |
| **Cross-system record linking** | Deterministic matching across Specs, Submittals, ERP POs, P6 Schedules, Bids, and Job-Site Media | [`docs/RECORD_LINKING.md`](docs/RECORD_LINKING.md) |
| **Private / offline deployment** | Air-gapped Docker Compose, SQLite/PostgreSQL persistence, RBAC, and SHA-256 bundle governance | [`docs/PRIVATE_DEPLOYMENT.md`](docs/PRIVATE_DEPLOYMENT.md) · [`docs/SQLITE_OPERATIONS.md`](docs/SQLITE_OPERATIONS.md) |
| **Adversarial trust & safety** | Prompt-injection neutralization, fabrication audits, and mutation/fuzzing checks | [`docs/ADVERSARIAL_TESTING.md`](docs/ADVERSARIAL_TESTING.md) |
| **Latency & performance** | Per-tool latency budgets, p50/p95/p99 measurements, and 5,000-line schedule benchmarks | [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) · [`docs/EVALUATION.md`](docs/EVALUATION.md) |

---

## Recorded results and independent audit reruns

| Evaluation | Result | Reference |
| --- | --- | --- |
| **Track 03 public-record set** (Newark, Greenville, Landis, Dothan) | Archived 9/9 scenarios and 50/50 labeled checks | [Scoreboard](eval/results/SCOREBOARD.md) |
| **Public-record Round 2 suite** | Archived 11/11 scenarios and 66/66 labeled checks | [Scoreboard](eval/results/SCOREBOARD.md) |
| **Sealed independent Round 3** | Archived first run 3/12 scenarios, 14/30 checks and one false approval. Post-remediation replay 11/12 scenarios, 27/30 checks and zero false approvals | [Round 3 notes](eval/results/ROUND3_NOTES.md) |
| **Independently authored Round 1 suite** | Archived 28/29 scenarios (96.55%), 204/205 labeled checks (99.51%) and zero false approvals | [Scoreboard](eval/results/SCOREBOARD.md) |
| **Round 1 citation audit** | Archived 269/269 emitted citations verified against source text | [Scoreboard](eval/results/SCOREBOARD.md) |
| **Submittal stress and Round 1 false-approval audit** | Independent rerun 300/300 generated packages with zero false approvals. Archived Round 1 audit 131/132 labeled submittal checks correct, zero false approvals | [Scoreboard](eval/results/SCOREBOARD.md) |
| **Default stdio contract replay** | Independent rerun 41/41 calls over 21 tools, with 17 mapped fixture claims checked. Separately, `examples/mcp_verify.py` passed 18/18 baseline checks plus four extended business/error pairs | [Evaluation](docs/EVALUATION.md) |
| **Extended benchmark** | Archived 8/8 checks. Independent audit rerun 7/8 under concurrent load (p95 5,537.995 ms), then 8/8 in isolation (p95 2,414.984 ms), against a 2,500 ms p95 SLO | [Performance](docs/PERFORMANCE.md) |
| **Tool latency benchmark** | Independent rerun 520/520 schema-valid in-process responses across 26 tools, including offline and unavailable responses, with zero network attempts | [Evaluation](docs/EVALUATION.md) |
| **Lead-time evaluation** | The archived SCMS health-commodity backtest measured coverage of 0.7083 → 0.8246 across 1,642 shipments. The separate independent replay of 16 electrical reference observations measured 0.6875 coverage, 48.8-week P50 MAE and 128.71-week mean interval width. The pinned SCMS CSV was absent during the audit | [Lead-time prediction](docs/LEAD_TIME_PREDICTION.md) |
| **Native job-site media** | Archived video throughput 1.58–1.99 processed frames/s at a 2.0 fps sampling target, with 10, 0 and 0 tracks across the three clips. Accuracy on people, forklifts and cranes remains unmeasured in this cohort. The audit used archived video and speech measurements | [Video report](eval/results/video_tracking_real.json) · [Audio report](eval/results/audio_real.json) |
| **Automated test suite** | Independent audit collected 1,956 tests and passed its 70-test selection. An archived Windows full run reported 1,861 passed and 95 skipped | [Tests](tests/) |

The independent audit used the archived sealed metrics. The full evaluation command includes those suites. [Evaluation commands](docs/EVALUATION.md)

---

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
