# Pharos

**Evidence-linked procurement specialists for Amber: project documents and job-site media to cited facts to deterministic recovery decisions.**

**Kaya AI Grand Challenge · Track 03: Vertical Agents · Students division**

[![Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml/badge.svg)](https://github.com/kittu181707/pharos/actions/workflows/verify.yml)
![MCP tools](https://img.shields.io/badge/MCP%20tools-21%20stdio%20%7C%2025%20HTTP-1f4fd8)
![Model cost](https://img.shields.io/badge/model%20cost-%240%20per%20run-success)
![Python](https://img.shields.io/badge/python-3.12%2B-3776ab)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

Pharos is a suite of deterministic procurement specialists exposed as **21 MCP tools on the default stdio profile, 25 over HTTP and 18 on authenticated HTTP** (`pharos.server`, per-profile lists in [`docs/TOOL_REGISTRY.json`](docs/TOOL_REGISTRY.json)) and **60 `/api` FastAPI routes** (`pharos.api`). Decision briefs cite the documents and project inputs behind their calculations, show confidence, and identify who needs to act. The default path runs offline at **$0** in model fees.

![Pharos recovery brief: the answer, the controlling equipment, the recovery options and the next call, from five uploaded project documents](docs/images/recovery-brief.jpg)

---

## Judge in 5 minutes

| Check | Command or Link | What It Shows |
| --- | --- | --- |
| **Live workbench** | https://pharos-five-delta.vercel.app/ | Try the public workbench; use the local quick start below to run this checkout |
| **Demo video (~4:14)** | https://www.youtube.com/watch?v=V7tdCIW-b28 | Recorded walkthrough using a synthetic project package: compliance, revisions, bids, vendor vetting, and MCP |
| **Replay the evaluations** | `uv run --locked python scripts/run_all_evals.py --stdout` | Replays the known cases in the [published scoreboard](eval/results/SCOREBOARD.md) |
| **End-to-end pipeline** | `uv run --locked python examples/amber_procurement_pipeline.py --out amber-trace.json` | Chains discovery, pre-qualification, bid leveling, submittal and delivery risk into a cited decision brief |
| **Private offline stack** | `make private` | Launches FastAPI (`:8000`) + authenticated Streamable HTTP MCP (`:8808/mcp`) + local Ollama via Docker Compose |

---

## Capabilities & Documentation

| Feature | Summary | Documentation |
| --- | --- | --- |
| **Specialists & tool contracts** | 21 default-stdio MCP tools (25 over HTTP) and 31 exported JSON Schemas across compliance, discovery, schedule, bids, vendors, and recovery | [`docs/SPECIALISTS.md`](docs/SPECIALISTS.md) · [`docs/TOOL_REGISTRY.json`](docs/TOOL_REGISTRY.json) |
| **End-to-end pipeline** | Five MCP specialists pass evidence into a local decision brief; missing qualification evidence stops the chain | [`docs/HANDOFF_PIPELINE.md`](docs/HANDOFF_PIPELINE.md) |
| **MCP server & compliance** | `stdio` and Streamable HTTP (`0.3.0`) with bearer auth, idempotency keys, and structured errors | [`docs/TRACK03_COMPLIANCE.md`](docs/TRACK03_COMPLIANCE.md) · [`docs/TRACK03_JD_MATRIX.md`](docs/TRACK03_JD_MATRIX.md) |
| **Local model extraction** | Optional offline open-weight review (`qwen2.5:0.5b` / `ministral-3b` / `qwen2.5:7b`) with deterministic quote verification | [`docs/HYBRID_EXTRACTION.md`](docs/HYBRID_EXTRACTION.md) · [`docs/HYBRID_STAGE_PROFILE.md`](docs/HYBRID_STAGE_PROFILE.md) |
| **Video tracking (real footage)** | Offline `cv2` + MediaPipe `efficientdet_lite0` / `pose_landmarker_lite` tracking on 3 Wikimedia Commons clips (`1.58–1.99 fps`) | [`docs/VIDEO_TRACKING.md`](docs/VIDEO_TRACKING.md) |
| **Audio & job-site media** | Local speech (`pocketsphinx` / `whisper.cpp`, 0.16–0.34× real time on 4 public-domain recordings) and timestamped photo/audio/video intake | [`docs/NATIVE_JOB_SITE_MEDIA.md`](docs/NATIVE_JOB_SITE_MEDIA.md) |
| **Public product and vendor discovery** | Opt-in exact-model search over indexed dry-type transformer data; sourced public manufacturer and registry leads | [`docs/PUBLIC_VENDOR_DISCOVERY.md`](docs/PUBLIC_VENDOR_DISCOVERY.md) · [`docs/VENDOR_EVIDENCE.md`](docs/VENDOR_EVIDENCE.md) |
| **Bid leveling & commercial award** | Scope alignment, hidden exclusion detection, cash-flow NPV, loss-capitalized TCO, and warranty comparison | [`docs/BID_LEVELING.md`](docs/BID_LEVELING.md) · [`docs/COMMERCIAL_REVIEW.md`](docs/COMMERCIAL_REVIEW.md) |
| **Lead-time calibration (1,642 real shipments)** | Walk-forward USAID SCMS interval calibration: P10–P90 empirical coverage **0.71 → 0.82** (`0.7083` → `0.8246`) | [`docs/LEAD_TIME_PREDICTION.md`](docs/LEAD_TIME_PREDICTION.md) |
| **Cross-system record linking** | Deterministic matching across Specs, Submittals, ERP POs, P6 Schedules, Bids, and Job-Site Media | [`docs/RECORD_LINKING.md`](docs/RECORD_LINKING.md) |
| **Private / offline deployment** | Air-gapped Docker Compose, SQLite/PostgreSQL persistence, RBAC, and SHA-256 bundle governance | [`docs/PRIVATE_DEPLOYMENT.md`](docs/PRIVATE_DEPLOYMENT.md) · [`docs/SQLITE_OPERATIONS.md`](docs/SQLITE_OPERATIONS.md) |
| **Adversarial trust & safety** | Prompt-injection neutralization, fabrication audits, and mutation/fuzzing checks | [`docs/ADVERSARIAL_TESTING.md`](docs/ADVERSARIAL_TESTING.md) |
| **Latency & performance** | Per-tool latency budgets, p50/p95/p99 measurements, and 5,000-line schedule benchmarks | [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) · [`docs/EVALUATION.md`](docs/EVALUATION.md) |

---

## Measured Results (`eval/results/SCOREBOARD.md`)

| Evaluation | Result | Reference |
| --- | --- | --- |
| **Track 03 public-record replay** (Newark, Greenville, Landis, Dothan) | **9 / 9** scenarios (**50 / 50** labeled checks) | [Recorded replay](eval/results/blind-track03-public-records-contract-regression.json) |
| **Public-record Round 2 replay** | **11 / 11** scenarios | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **Sealed independent Round 3 replay** | **11 / 12** scenarios, **27 / 30** checks, **0** false approvals on that set after engine and evaluator changes | [`eval/results/ROUND3_NOTES.md`](eval/results/ROUND3_NOTES.md) |
| **Independently authored Round 1 replay** | **28 / 29** scenarios (**204 / 205** labeled checks, **0** false approvals on that set) | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **Citation audit** | **269 / 269** (**100.00%** citation coverage) | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **Submittal stress & false-approval checks** | **300 / 300** stress (**0** false approvals); **131 / 132** labeled checks (**99.24%**, **0** false approvals) | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **MCP stdio contract replay** | **41 / 41** (**100.00%**) | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **Extended benchmark & tool latency** | **8 / 8** extended (**100.00%**); **520 / 520** latency calls across **26** tools (extended and media profile) | [`eval/results/SCOREBOARD.md`](eval/results/SCOREBOARD.md) |
| **USAID SCMS walk-forward calibration (`n = 1,642`)** | Interval coverage **0.71 → 0.82** (`0.7083` → `0.8246`); band width 0.34 → 0.70 wks. The interval is the product: on this data the scheduled date alone is a better point estimate (MAE `0.0754` vs `0.1706` wks) | [`eval/results/lead_time_scms_backtest.json`](eval/results/lead_time_scms_backtest.json) |
| **Real Wikimedia job-site video (`2.0 fps`, i7-1355U)** | **1.58–1.99 fps**. Loading-bay clip: `10` tracks (truck held for the full 13.4 s). The other 2 clips: `0` tracks, reported as "cannot confirm" with no invented labels | [`eval/results/video_tracking_real.json`](eval/results/video_tracking_real.json) |
| **Automated verification** | Linux and Windows test suites, schema export, and an MCP contract replay in a network-disabled container | [Verify Pharos](https://github.com/kittu181707/pharos/actions/workflows/verify.yml) |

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
