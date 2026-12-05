# Pharos · Kaya AI Grand Challenge

**Track 03 · Vertical Agents · Students**

## Project description

### The decision buyers face

A faster transformer quote can look like months saved on paper. The project still waits for every required PO line. Buyers have to reconcile supplier quotes, submittals, the site route, and the schedule before they know whether to pay.

### What Pharos does

Pharos gives buyers one evidence-linked brief for that decision. It checks compliance and site constraints, compares delivered commercial scope, calculates recovery across required equipment, and shows who needs to resolve each open condition. Buyers can update a target or quote, compare versions, and download the brief for handoff.

In the worked data hall case, a **two-week** target points to a **$15,000 transformer substitution**. At **four weeks**, the next action is to ask the switchgear vendor about the factory slot. The **$57,000** combined plan could recover six weeks if confirmed. Its maximum modeled delay exposure avoided is **$50,000**. The buyer sees the **$7,000** gap before committing.

### How we built it

A shared Python engine supports the React workbench, FastAPI, and Amber-compatible MCP over stdio or Streamable HTTP. Fourteen callable tools cover compliance, alternative and vendor discovery, site impact, delivery risk, bid leveling, vendor qualification, and recovery. A recommendation carries its quote sources, controlling PO line, next call, and applicable review conditions. The rules path runs offline with zero model calls, and the optional local model contributes review leads.

### What we verified

- An independent MCP client exercises **all 14 tools**.
- CI on the deployment commit passed **340 tests**, and the hosted Vercel build served the workbench, all 11 bundled samples, a target update, a citation page and bid leveling.
- A probe on five publisher PDFs matched **32/32** expected fields and pages.
- The citation audit matched **268/268** citations to source hash, page, and quote text.
- On the original paired manufacturer benchmark, the rules path scored **17/17** at **131 ms median per PDF**, with **$0 in model API fees**.
- On an independent Round 2 set built from 11 public records, the first run matched **6/11 scenarios and 60/66 items**. A clean post-hoc regression on the unchanged set matched **10/11 and 65/66** after three general fixes; the remaining miss is next-call wording. [Round 2 reports](BLIND_EVAL.md#published-runs).
- A separate holdout sourced from five public purchasing records matched **7/9 scenarios and 47/50 checks** on the tagged engine. The case author also reviewed Pharos; the labels were frozen before the run and were not practitioner-adjudicated. [Scope, misses and reproduction](BLIND_EVAL.md#track-03-fresh-public-record-holdout).

[Repository](https://github.com/kittu181707/pharos) · [Hosted workbench](https://pharos-five-delta.vercel.app) · [Run locally](../README.md#try-the-buying-decision) · [Evidence and reproducibility](BLIND_EVAL.md)

## Walkthrough

1. Open the two-week workbench case. Show the **$15,000** decision, conservative recovery, and controlling PO line.
2. Change only the target to four weeks. Show the factory-slot question and the **$7,000** commercial gap. Open the cited line for the expedite quote and compare the two brief versions in **History**.
3. Open **Bid leveling**. The five-bid case identifies an excluded freight line and a **$7,000** subtotal discrepancy. Run the MCP replay to verify the same decisions via the agent interface.

```sh
uv run --locked python examples/judge_replay.py
```

## Devpost fields

| Field | Entry |
| --- | --- |
| Project name | Pharos |
| Tagline | Spend only what the recovery target requires. |
| Track and division | Track 03 · Vertical Agents · Students |
| Challenge | Equipment procurement, bid leveling, and schedule recovery |
| Built with | Python, FastAPI, SQLite, React, TypeScript, MCP, Docker, Vercel |
| Source link | [Pharos on GitHub](https://github.com/kittu181707/pharos) |
| Live demo | [Hosted workbench](https://pharos-five-delta.vercel.app) (sample state is ephemeral; see [deployment notes](DEPLOY_VERCEL.md)) |
| Team fields | Names and college affiliations of the confirmed team |
| Video and pitch | Judge-accessible video URL (up to 5 minutes) and 8–10-slide deck from the team |

[Official submission requirements](https://kaya-ai-grand-challenge.devpost.com/#requirements)

## Track 03 checklist

### Entry requirements

- **Callable and structured:** 14 independently callable tools over MCP, with JSON responses, shared evidence and project formats, and 20 published [JSON schemas](../schemas/). The [MCP verification](../examples/mcp_verify.py) exercises every tool with an independent client and checks the response's evidence references, confidence, handoff, and run metadata on its sample request.
- **Sources, confidence, and human handoff:** Results carry document, page, row, or registry references appropriate to the input. Confidence describes evidence coverage, not the probability of a successful purchase. Missing and conflicting evidence are routed for confirmation; a sourced quote or a registry excerpt is not an approval. See the [citation audit](BLIND_EVAL.md#citation-and-compliance-audit) and [specialist contracts](SPECIALISTS.md).
- **Novel inputs and data provenance:** The engine evaluates the supplied documents and structured inputs; it does not read the evaluator labels. [Frozen evaluations and misses](BLIND_EVAL.md) cover synthetic cases and public records. [Data and provenance](DATA.md) describes how the fixtures were made. Fictional sample vendors and models are disclosed; discovery only reports entries from supplied records.
- **Setup, models, fees, and latency:** The [README](../README.md) gives one-command local startup and MCP configuration. The default uses no model and costs $0 in model API fees. The optional Qwen2.5 0.5B benchmark, live per-call metadata, and [private deployment requirements](PRIVATE_DEPLOYMENT.md) are documented.

### Specialist coverage and limits

- **Bid leveling:** re-adds item prices, flags missing or excluded scope, and ranks comparable bids. The output supports an award recommendation for human review; it does not approve an award.
- **Schedule and delivery risk:** ranks governing PO lines, checks alternative dates and dependencies, and names the next action. **Lead time:** produces a conditional range from quoted production, the start event, and transit, with empirical bounds when enough comparable deliveries are supplied. Construction-specific outcome calibration remains open.
- **Spec and submittal compliance:** compares supported requirements with cited evidence on both sides, separates unreadable or missing fields, and requests engineering review where needed. **Product discovery:** screens models from the supplied catalog library; it does not claim open-market coverage or certify equivalence.
- **Vendor and subcontractor discovery:** ranks candidates from a supplied registry and preserves public-source references where supplied. It does not crawl the market or independently verify current registry excerpts. **Pre-qualification:** checks licensing, insurance, safety, financial, and legal criteria against a supplied packet; issuer and signature verification remain human tasks.
- **Private deployment:** the default rules run was verified in a network-disabled container. Optional open-weight Qwen can be served by local Ollama. Initial image/model downloads require setup; a cloud comparison of the local model was not tested.
- **Depth and handoffs:** the recovery workflow combines document screening, schedule risk and delivered-scope pricing using common source and PO-line records. SQLite persists revisions, with restart and stale-write checks. Local OCR surfaces scan text for review. Unattended long-running agent orchestration, general cross-system identity matching, and speech/photo/video intake are outside this release.

### Final upload

- [x] Track 03, equipment procurement and recovery challenge, public source repository, and setup instructions are ready.
- [x] Hosted Vercel workbench is public and the health, sample, target-update, citation, and bid-leveling paths were replayed against it.
- [ ] Confirm the Students division in Devpost and add the real team names and college affiliations to the portal and title slide.
- [ ] Use the 10-slide pitch for submission. The 11-slide extended judge deck is a walkthrough aid.
- [ ] Upload the 2:01 captioned demo and verify that judges can play its URL without signing in. Publish and submit the Devpost entry by December 6, 2026, 11:45 p.m. IST.
