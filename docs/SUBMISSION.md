# Pharos for Amber

**Round 1 · Track 03 Vertical Agents · Students division**

## Devpost copy

**Project tagline**

Pharos tells procurement teams which equipment recovery plan meets the deadline, what it costs, and who to call before spending.

**What it does**

A data-center buyer is offered a transformer that ships 52 weeks sooner. The switchgear still controls energization. Pharos checks the submittal and site constraints, calculates the milestone across all required PO lines, and compares the quoted recovery paths against the buyer's target.

In the synthetic demo, the two-week target selects the **$15,000** transformer substitution for buyer review. Change only the target to four weeks and Pharos routes the **$57,000** combined plan to the switchgear vendor for factory-slot confirmation. The contractual late-week model shows at most $50,000 of avoided exposure, so the buyer can see the $7,000 shortfall before committing.

When suppliers offer several expedite dates for the same order, the planner compares them as alternatives. It includes premiums only for lines that must move to meet the plan's cutoff. Ranges, missing prices, differing currencies and unresolved conditions remain visible. A buyer can reopen the saved case, recalculate against a new target, or download a versioned brief with the quote sources and next call.

An expedite offer can carry its quoted last valid day. Pharos compares it to the supplied decision date and keeps expired evidence visible while asking for a refreshed offer when it could affect the target. History shows the before-and-after buyer decision and can export either version. Stale edits and invalid revisions leave the last saved brief intact.

The delivered-scope demo gives the buyer three rush offers. An $8,000 expedite excludes freight and levels to $46,000 after a separately cited $38,000 add-on. At four weeks, the delivered $27,000 quote wins and the whole recovery plan costs $42,000 including the transformer. At six weeks, the $61,000 combined plan earns the extra week. A tentative offer with unresolved scope stays unpriced.

The vendor desk keeps discovery and pre-qualification honest. Discovery ranks only a registry the buyer supplies: every shortlisted vendor needs a source URL, a retrieval date and a quoted claim whose text contains the requirement; an entry with no source, unsupported claim text or a missing requirement is excluded with the reason, and an empty result says Pharos did not search the open market. Pre-qualification scores a supplied evidence packet on legal registration, licensing, insurance, safety, financial standing, litigation and capacity. Each criterion is `pass`, `flag`, `fail` or `needs_data` with a verbatim quote; a missing certificate becomes a request, never a pass.

**How it works**

Amber connects to the MCP server over stdio or Streamable HTTP. The product is **seven specialist jobs and 14 callable tools**: compliance review, discovery, change impact, delivery risk, commercial leveling, vendor pre-qualification and the recovery decision. The suite checks submittals, compares substitutions, finds supported alternatives in a supplied library, discovers vendors in a supplied registry, screens site constraints, audits competing commercial bids and calculates recovery against sourced dates and dependencies. `recovery_brief` composes the decision. The workbench, MCP server and API call the same Python code. Every result includes source pages and quotes, a confidence score with its basis, the proposed actions, named human-review items and limitations. Missing, unreadable, conflicting or unsourced evidence becomes `needs_data` or a question, never a pass.

The default demo uses deterministic parsing, unit conversions and schedule arithmetic. It requires zero model calls and has zero model API fees. The optional local model proposes evidence for human review. On three public vendor PDFs, rules and rules plus Qwen both scored 17/17. Median run time was 131 ms for rules and 10.7 seconds with Qwen on the benchmark laptop, with no paid API used. Each successful tool call reports live latency, model calls, tokens and reported fees.

Across 20 fresh cases from the bundled text and schedule package, measured tool wall time was **15.6 ms median** and **23.8 ms p95** on a Windows laptop with an Intel Core i7-1355U, using an in-memory SQLite store. The measure includes parsing and decision writes and excludes MCP transport. It applies to that package. On the 50-page public guide, the probe took about **4.1 s** on the same machine.

**Evidence and testing**

- The historical frozen blind run had **72 correct, 44 abstained, and 19 other mismatches** across 135 labeled items. No submittal compliance decision was a false positive. Five catalog candidates contradicted explicit labels. The **21/27** tuned scenario regression and its six misses remain published.
- On an independently authored set of 29 synthetic scenarios, the frozen run matched **16/29 scenarios and 148/205 labeled items**. A clean post-hoc contract-alignment regression on the same set matched **28/29 and 203/205**: submittal checks matched **132/132 items** with zero false compliance verdicts, and decision briefs matched **7/7 scenarios and 45/45 items**. The only remaining miss is a **6.2%** impedance offer against a **6.18125%** tolerance ceiling. The frozen run and every earlier regression are preserved; this is not a new independent score. [Reports and the remaining miss](BLIND_EVAL.md#contract-alignment-regression-post-hoc).
- A new public guide specification test found two false project voltage values from drafting notes. The first run is **2/4**. The repaired regression is **4/4** and requests the issued specification instead of filling the blanks.
- In the **50 seeded planner comparisons**, the least-cost target plan matched exhaustive enumeration. A separate 144-offer stress case across 24 PO lines checks bounded, deterministic planning.
- Case integrity checks cover 12 overlapping revisions, transactional rollback, restart and stale writes. In a separate live check, 10 REST/MCP races against the same SQLite file each committed one update and rejected the stale peer. The mobile workbench displayed the changed price and downloaded the earlier brief.
- On identical structured cases across eight team-authored synthetic cohorts, exact matches for supplier choice, plan cost and buyer action improved from **40/160** to **160/160**. A second seed matched **800/800** variants of those cohorts. The new release had **16.7 ms** median tool time and zero model fees on the paired workload. [Paired scope evaluation](RECOVERY_SCOPE_EVAL.md)
- The evidence audit matched 268/268 citations against the original page text and source hash, with 10/132 expected compliance abstentions, zero false approvals and zero false rejections. The independent MCP client called all 14 tools with Docker networking disabled, with zero model calls and zero model API fees. [Evidence audit](BLIND_EVAL.md#evidence-audit-regression)
- The supplied buying packages are synthetic. The public PDF is pinned by URL and hash, and is downloaded from the original publisher. A fresh sealed public-record set scored **6/11 exact and 60/66 items** on its first run. A clean post-hoc contract regression on the unchanged set scored **10/11 and 65/66** after three general fixes; the remaining miss is next-call wording. Practitioner review is still pending. [Round 2 report, regression and limits](BLIND_EVAL.md#round-2-post-hoc-contract-regression)

The project performs a procurement pre-screen. The buyer owns commercial approval and the engineer of record owns technical approval. The executable schedule uses one joint equipment handoff and supports a sourced dependency graph for completion after it. Scanned PDFs can provide local OCR text for human review while unreadable fields stay on hold.

When the alternate has no confirmed date, existing-order offers still run through the same schedule, commercial and validity gates. The buyer can preview an expedite email, save a verified quote against the current case version, and copy a clarification email draft. The five-bid example catches an excluded freight item and a $7,000 subtotal mismatch. [Release evidence and scope](REVIEW_EVIDENCE.md).

The follow-up public PDF probe improved from **10/15 to 15/15** field-and-page checks. The live local model matched that result at higher latency. The public health-supply backtest measured arrival-bound coverage and showed no point accuracy gain at equal granularity. Independent construction purchasing outcomes and practitioner adjudication are still pending. [Public evidence and limitations](REVIEW_EVIDENCE.md#december-4-public-evidence-follow-up)

## Submission checklist

| Field | Entry |
| --- | --- |
| Track and challenge | Track 03 Vertical Agents. Sourced equipment substitutions and schedule recovery. |
| Division | Students |
| Repository | [github.com/kittu181707/pharos](https://github.com/kittu181707/pharos) |
| Setup and replay | [README](../README.md#try-the-buying-decision) |
| Demo video | Use the team-managed recording, confirm judge-accessible playback and add its URL to Devpost. The [live demo script](DEMO_SCRIPT.md) covers the same recovery cases and adds bid leveling and the Vendor desk. [Devpost video instructions](https://help.devpost.com/article/85-uploading-a-demo-video) |
| Pitch deck | Submit an 8–10 slide deck via Devpost, as listed in the [official submission requirements](https://kaya-ai-grand-challenge.devpost.com/#requirements). |
| Team names and affiliations | Add the names and college affiliations for the confirmed team on Devpost. |
| Accuracy and data | [Evaluation](BLIND_EVAL.md) · [Data provenance](DATA.md) |
| Specialist reference | [Seven jobs and 14 tools](SPECIALISTS.md) · [machine-readable registry](TOOL_REGISTRY.json) |
| Deadline | December 6, 2026 at 11:45 p.m. IST. [Official rules](https://kaya-ai-grand-challenge.devpost.com/rules) |

To replay directly through Amber's protocol:

```sh
uv sync --locked
uv run --locked python examples/mcp_client_demo.py samples/buyer/target-tradeoff 2
uv run --locked python examples/mcp_client_demo.py samples/buyer/target-tradeoff 4
uv run --locked python examples/vendor_mcp_demo.py
```

For practitioner review, give the buyer the synthetic case and the two targets before sharing the recommendation. Ask which option they would pursue, who they would call, and which evidence they would require before committing.

### Pitch coverage

The team-managed deck should cover nine slides in this order.

1. Team names, affiliations, Students division and Track 03.
2. The buying decision and the delay cost at stake.
3. The same package at two targets, with the USD 15,000 and USD 57,000 alternatives.
4. The hold cases, including a usable existing-order expedite alongside an incomplete substitute.
5. The supplier and buyer evidence, and the named next call.
6. The seven specialist jobs and their MCP handoff.
7. Accuracy, false verdicts and citation results, with frozen misses visible.
8. Offline execution, measured latency, API fees and local model trade-offs.
9. Supported scope, limitations, GitHub and the demo replay.

Use the [official requirements](https://kaya-ai-grand-challenge.devpost.com/#requirements) to check the final uploaded materials.
