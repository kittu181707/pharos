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
- A probe on five publisher PDFs matched **32/32** expected fields and pages.
- The citation audit matched **268/268** citations to source hash, page, and quote text.
- On the original paired manufacturer benchmark, the rules path scored **17/17** at **131 ms median per PDF**, with **$0 in model API fees**.
- On an independent Round 2 set built from 11 public records, the first run matched **6/11 scenarios and 60/66 items**. A clean post-hoc regression on the unchanged set matched **10/11 and 65/66** after three general fixes; the remaining miss is next-call wording. [Round 2 reports](BLIND_EVAL.md#published-runs).

[Repository](https://github.com/kittu181707/pharos) · [Run locally](../README.md#try-the-buying-decision) · [Evidence and reproducibility](BLIND_EVAL.md)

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
| Built with | Python, FastAPI, SQLite, React, TypeScript, MCP, Docker |
| Source link | [Pharos on GitHub](https://github.com/kittu181707/pharos) |
| Team fields | Names and college affiliations of the confirmed team |
| Video and pitch | Judge-accessible video URL (up to 5 minutes) and 8–10-slide deck from the team |

[Official submission requirements](https://kaya-ai-grand-challenge.devpost.com/#requirements)
