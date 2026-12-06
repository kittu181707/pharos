# Pharos

**Procurement decisions for long-lead construction equipment.**

A vendor offers a transformer that ships 52 weeks sooner. The buyer still needs to know how many of those weeks reach the project milestone, what the switch costs, which order controls the date, and who must act next. Pharos answers those questions from the project documents and returns one evidence-linked buying brief.

[Live workbench](https://pharos-five-delta.vercel.app) · [Source](https://github.com/kittu181707/pharos) · Kaya AI Grand Challenge, Track 03: Vertical Agents · Students

![Pharos workbench showing the recommendation, cost, controlling equipment, and options for a two-week recovery target](docs/images/recovery-workbench.png)

## The problem

Energization is set by the slowest required equipment, not the fastest quote. A transformer can arrive 52 weeks earlier and recover two weeks because switchgear, freight, or site access controls the milestone. A document check can flag an impedance deviation; it cannot tell the buyer whether the substitution moves the date, what the delivered premium is, or which supplier call would change the answer.

Procurement teams reconcile the specification, submittal, quotes, purchase orders, route constraints, and contract terms by hand. The decision is defensible only when every number has a source and every open condition has an owner.

## What Pharos does

Pharos reads the specification, submittal, supplier quotes, purchase orders, and schedule. It checks compliance and site constraints, levels the commercial scope, models the milestone across every required PO line, and compares recovery options against the buyer's target. The result is a decision brief with:

- the recommended path and the controlling order;
- the delivered cost and the exact premium;
- the conditions that could change the answer;
- the document, revision, page, and quote behind every claim;
- the buyer, vendor, or engineer decision still open;
- the next call.

The workbench keeps each target as a version, so a buyer can change one assumption and compare the decision trail. The buyer can take the same record to the project executive, the engineer of record, and the supplier. The same engine is available through the HTTP API and as 14 MCP tools for an agent such as Amber.

### A worked decision

In the data hall case, the buyer needs two weeks. The alternate transformer costs **$15,000** more and recovers **two weeks** on conservative dates. Switchgear becomes the controlling handoff at week 80, so the substitution recovers the two weeks the target needs.

Change only the target to four weeks. The combined transformer and switchgear expedite costs **$57,000** and could recover **six weeks** if the vendor confirms the factory slot. The contract makes only **$50,000** of delay exposure avoidable, so the buyer sees a **$7,000** gap before committing. The next call is the switchgear vendor, with the exact condition to confirm in writing.

Open **Findings** for the cited source pages and **History** to compare both decisions.

## How it works

Pharos is deterministic by default. Documents are parsed into typed facts. Each fact keeps its document, revision, page, and verbatim quote. The schedule model places every required PO line on the project calendar and finds the controlling handoff. The recovery planner compares keep, substitute, expedite, and combined options at the same milestone. The commercial layer re-adds bid totals, compares delivered scope, and names exclusions.

The evidence contract is enforced at the tool boundary. A quote that cannot be found on the cited page is dropped. A missing, unreadable, conflicting, or unsourced value becomes a named request, not a pass. Every result carries confidence and its basis, the human decisions still open, and the sources used. Confidence measures evidence coverage, not the probability that a supplier delivers or a project succeeds.

An optional local Qwen2.5 0.5B model can propose extraction leads. Every proposal must verify verbatim before it enters a result. The model is never on the default path.

## Architecture

```mermaid
flowchart LR
  UI[React workbench] --> API[FastAPI]
  MCP[MCP client] --> MCPT[stdio / Streamable HTTP]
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

One Python engine serves the workbench, the HTTP API, and the MCP server. The React client is prebuilt and served by FastAPI. SQLite stores cases, revisions, clarifications, and decision history. Twenty JSON Schemas define the tool contracts.

## Specialist tools

Seven specialist jobs share 14 callable tools. Each tool can be called alone, returns structured JSON, and uses the same evidence contract.

| Job | Tools | Buyer question |
| --- | --- | --- |
| Compliance | `check_submittal`, `compare_substitution` | Does the submittal meet the specification, and what changed? |
| Discovery | `find_alternatives`, `discover_vendors` | Which supplied products or vendors can meet the requirement? |
| Change impact | `screen_consequences`, `check_elevator_load` | Does the change fit the route, floor, power, and cooling? |
| Delivery risk | `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path` | Which PO controls the date, and when will it arrive? |
| Commercial | `level_bids`, `level_recovery_quote`, `preview_expedite` | What is the delivered cost and the exact expedite premium? |
| Vendor qualification | `prequalify_vendor` | Does the vendor evidence meet the buyer's criteria? |
| Recovery decision | `recovery_brief` | Which plan meets the target, and who is called next? |

Discovery ranks only the catalog or registry the buyer supplies; it does not search the open market or invent a vendor. Pharos does not approve a substitution. It returns the evidence and the decision still owed by the buyer or engineer.

[Tool contracts](docs/SPECIALISTS.md) · [Input formats](docs/INPUTS.md) · [MCP registry](docs/TOOL_REGISTRY.json)

## Results

Pharos was evaluated on 49 held-out scenarios. It returned the expected decision on 29 and matched 255 of 321 labeled checks. The final public-record holdout matched 7 of 9 scenarios and 47 of 50 checks on its first run; after two general contract fixes, with labels and inputs unchanged, it matches **9 of 9 scenarios and 50 of 50 checks** with no regression on any other set.

| Evidence | Result |
| --- | --- |
| All held-out scenarios | 29/49 exact decisions, 255/321 labeled checks |
| Final public-record holdout | first run 7/9 exact, 47/50 checks; after two general fixes **9/9, 50/50** (same-set regression) |
| Source citations | 268/268 verified by hash, page, and quote |
| Publisher documents | 32/32 fields and pages across five PDFs |
| Submittal checks | 132 labeled checks, zero false approvals or rejections |
| MCP tools | 14/14 verified by an offline client |
| Test suite | [340 passed, 1 skipped](https://github.com/kittu181707/pharos/actions/runs/47480449830) |

The bundled cases are synthetic. The public-record evaluations use normalized public purchasing records.

**Cost and response time per run.** The default path is a deterministic Python engine with no model calls and **$0.00 in model or API fees**. No API key or paid model service is used; the remaining cost is ordinary local compute. On the bundled package, median tool time is **15.6 ms** (23.8 ms p95); a 50-page public spec takes about **4.1 s**. The optional local Qwen2.5 0.5B review takes **10.74 s** median per PDF, uses **3 calls and 2,075 tokens** across the three-PDF benchmark, and also has **$0** third-party model fees. Every response reports its own latency, model calls, tokens, and fees.

[Evaluation method and reports](docs/BLIND_EVAL.md)

## Run it

Local:

```sh
git clone https://github.com/kittu181707/pharos.git
cd pharos
uv run --locked pharos-api
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and choose **Try a sample case**. No API key or model is required.

MCP:

```sh
uv run --locked python -m pharos.server
```

For Streamable HTTP, run `docker compose up --build`; the MCP endpoint is `http://127.0.0.1:8808/mcp`.

Verify:

```sh
uv run --locked python -m pytest -q
uv run --locked python examples/mcp_verify.py
```

The hosted workbench opens with the bundled samples.

## Repository

- `pharos/` — decision engine, API, MCP server, store
- `ui/` — React workbench
- `samples/` — bundled cases
- `eval/` — evaluation sets and reports
- `docs/` — tool contracts, inputs, deployment, evaluation method
- `schemas/` — 20 JSON Schemas

[MIT License](LICENSE)
