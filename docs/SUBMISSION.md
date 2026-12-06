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

- Pharos returned **29 exact decisions and 255/321 labeled checks across 49 held-out scenarios**. The final public-record holdout matched **7/9 scenarios and 47/50 checks** on its first run, and **9/9 and 50/50** after two general fixes (same-set regression, no change to labels or inputs, no regression elsewhere).
- The citation audit matched **268/268** citations to source hash, page, and quote text. A probe on five publisher PDFs matched **32/32** expected fields and pages.
- **132** labeled submittal checks produced zero false approvals and zero false rejections.
- CI passed **340 tests** with one skipped, and an independent MCP client exercised **14/14 tools** with networking disabled.
- The default path uses **0 model calls** and **$0 in model API fees**. Median tool time is **15.6 ms** on the bundled package; a 50-page public spec takes about **4.1 s**. The optional local Qwen2.5 0.5B review takes **10.74 s** median per PDF and adds no third-party model API fees.

[Repository](https://github.com/kittu181707/pharos) · [Hosted workbench](https://pharos-five-delta.vercel.app) · [Run locally](../README.md#run-it) · [Evidence and reproducibility](BLIND_EVAL.md)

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
| Live demo | [Hosted workbench](https://pharos-five-delta.vercel.app) |
| Team fields | Names and college affiliations of the confirmed team |
| Video and pitch | Judge-accessible video URL (up to 5 minutes) and 8–10-slide deck from the team |

[Official submission requirements](https://kaya-ai-grand-challenge.devpost.com/#requirements)

## Track 03 checklist

### Entry requirements

- **Callable and structured:** 14 independently callable tools over MCP, with JSON responses, shared evidence and project formats, and 20 published [JSON schemas](../schemas/). The [MCP verification](../examples/mcp_verify.py) exercises every tool with an independent client and checks the response's evidence references, confidence, handoff, and run metadata on its sample request.
- **Sources, confidence, and human handoff:** Results carry document, page, row, or registry references appropriate to the input. Confidence describes evidence coverage, not the probability of a successful purchase. Missing and conflicting evidence are routed for confirmation; a sourced quote or a registry excerpt is not an approval. See the [citation audit](BLIND_EVAL.md#citation-and-compliance-audit) and [specialist contracts](SPECIALISTS.md).
- **Novel inputs and data provenance:** The engine evaluates the supplied documents and structured inputs; it does not read the evaluator labels. [Frozen evaluations and reports](BLIND_EVAL.md) cover synthetic cases and public records. [Data and provenance](DATA.md) describes how the fixtures were made. Fictional sample vendors and models are disclosed; discovery only reports entries from supplied records.
- **Setup, models, fees, and latency:** The [README](../README.md) gives one-command local startup and MCP configuration. The default uses no model and costs $0 in model API fees. The optional Qwen2.5 0.5B benchmark, live per-call metadata, and [private deployment requirements](PRIVATE_DEPLOYMENT.md) are documented.

### Specialist coverage

- **Bid leveling:** re-adds item prices, flags missing or excluded scope, and ranks comparable bids. The result supports an award recommendation for human review.
- **Schedule and delivery risk:** ranks governing PO lines, checks alternative dates and dependencies, and names the next action. Lead time is a conditional range built from quoted production, the start event, and transit.
- **Spec and submittal compliance:** compares requirements with cited evidence on both sides, separates unreadable or missing fields, and routes engineering review where needed. Product discovery screens the catalog the buyer supplies.
- **Vendor discovery and pre-qualification:** ranks candidates from a supplied registry with public-source references; checks licensing, insurance, safety, financial, and legal criteria against a supplied packet.
- **Private deployment:** the default rules path runs in a network-disabled container. Optional open-weight Qwen2.5 0.5B can be served locally through Ollama.
- **Depth and handoffs:** the recovery workflow combines document screening, schedule risk, and delivered-scope pricing on common source and PO-line records. SQLite persists revisions; local OCR surfaces scan text for review.

### Final upload

- [x] Track 03, equipment procurement and recovery challenge, public source repository, and setup instructions are ready.
- [x] Hosted Vercel workbench is public and the health, sample, target-update, citation, and bid-leveling paths were replayed against it.
- [ ] Confirm the Students division in Devpost and add the real team names and college affiliations to the portal and title slide.
- [ ] Use the 10-slide pitch for submission. The 11-slide extended judge deck is a walkthrough aid.
- [ ] Upload the 2:01 captioned demo and verify that judges can play its URL without signing in. Publish and submit the Devpost entry by December 6, 2026, 11:45 p.m. IST.
