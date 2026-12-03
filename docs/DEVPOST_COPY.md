# Devpost submission copy

Copy-paste blocks for the Round 1 entry. Replace every `[...]` before submitting. Numbers here match the submitted repository commit.

## Project basics

| Field | Value |
| --- | --- |
| Project name | Pharos |
| Tagline | Pharos tells procurement teams which equipment recovery plan meets the deadline, what it costs, and who to call before spending. |
| Track | 03 — Vertical Agents |
| Division | Students |
| Repository | https://github.com/kittu181707/pharos |
| Video | `[YouTube or Vimeo URL — upload docs/media/pharos-judge-demo.mp4]` |
| Demo / try it | Run `uv run --locked pharos-api` and open http://127.0.0.1:8000. No API key or model is needed. |
| Team | `[names, roles and college affiliations]` |

## Description

Paste the block below into the Devpost description. It is intentionally shorter than [SUBMISSION.md](SUBMISSION.md). Devpost's editor may not render Markdown; the text is structured to read correctly without formatting.

---

**The problem.** A vendor offers a transformer that ships 52 weeks sooner. A document checker says the impedance is 0.75 % low. Neither tells the buyer how many weeks the project can actually recover, what the recovery costs, or who must act next.

**What Pharos does.** Pharos is a procurement pre-screen for equipment substitutions and schedule recovery. It checks the submittal against the specification, links each documented change to a project constraint, calculates the milestone across every required PO line, levels the delivered commercial scope, and recommends a recovery path against the buyer's target. Every claim carries a document, revision, page and verbatim quote. Missing, unreadable, conflicting or unsourced evidence becomes a named question, never a pass.

**The demo.** The two-week target selects the **$15,000** transformer substitution for buyer review; switchgear still controls the milestone. Change only the target to four weeks and Pharos routes the **$57,000** combined option to the switchgear vendor for a written factory-slot confirmation. The example contract makes only two late weeks avoidable, so the buyer sees the **$7,000** shortfall before committing. A separate delivered-scope case turns an **$8,000** expedite into **$46,000** once freight is added, selects a **$27,000** offer at four weeks, and a **$61,000** combined plan at six.

**The suite.** Seven specialist jobs, 14 callable tools: compliance review (`check_submittal`, `compare_substitution`), discovery (`find_alternatives`, `discover_vendors`), change impact (`screen_consequences`, `check_elevator_load`), delivery risk (`assess_delivery_risk`, `estimate_arrival`, `assess_stage_path`), commercial leveling (`level_bids`, `level_recovery_quote`, `preview_expedite`), vendor pre-qualification (`prequalify_vendor`) and the recovery decision (`recovery_brief`). The workbench, HTTP API and MCP server call the same engine.

**Vendor desk.** Discovery ranks only a registry the buyer supplies: a shortlist entry needs a source URL, a retrieval date and a quoted claim whose text contains every requirement. An entry without a source, with unsupported claim text or with a missing capability is excluded with its reason; an empty result says Pharos did not search the open market. Pre-qualification scores a supplied packet on legal registration, licensing, insurance, safety, financial standing, litigation and capacity. Each criterion is `pass`, `flag`, `fail` or `needs_data`, with evidence or an explicit request.

**Evaluation and limits.** The default path is deterministic: zero model calls and **$0** model API fees. Pharos is a pre-screen; the buyer and engineer retain approval. On 29 independently authored synthetic scenarios, the frozen first run matched **16/29 scenarios and 148/205 items**. The latest same-set regression matched **21/29 and 188/205**. Submittal checks matched **132/132 items**, with zero false compliance verdicts among the labeled checks. Recovery decisions matched **30/45 items; no decision scenario fully matched its labels**, including several documented contract/label disagreements. [Reports and misses](https://github.com/kittu181707/pharos/blob/main/docs/BLIND_EVAL.md#independent-round-1-frozen-result-and-regression). The documents and vendors are fictional; a fresh unseen run and practitioner review remain pending.

**Build.** Python, FastAPI, React, TypeScript, SQLite, Pydantic and MCP. The repo includes a verification suite and 20 published JSON Schemas. The workbench reports live latency, model calls, tokens and reported fees for every call. Median tool time on the bundled text package was **15.6 ms**; the 50-page public-spec probe took about **4.1 s**.

---

## Built with

`Python` · `FastAPI` · `React` · `TypeScript` · `Vite` · `SQLite` · `Pydantic` · `MCP` · `JSON Schema` · `Playwright` · `Docker` · `Tesseract`

## Video upload

| Field | Value |
| --- | --- |
| Title | Pharos — Track 03 Vertical Agents demo |
| File | `docs/media/pharos-judge-demo.mp4` (2:01, captioned) |
| Description | A two-week transformer target selects a $15,000 substitution; a four-week target routes the $57,000 combined option to the switchgear vendor. Pharos shows the cited evidence, the contract economics and the delivered-scope trade-off. Pre-screen only: no engineering approval, no invented costs. Code: https://github.com/kittu181707/pharos |
| Visibility | Public or unlisted with judge-accessible playback; no sign-in |

## Final checklist

- [x] Public repository with the seven-job / 14-tool engine, tests, schemas and samples
- [x] 11-slide judge deck and PDF (`docs/Pharos-judge-deck.pptx`)
- [x] 2:01 captioned MP4 (`docs/media/pharos-judge-demo.mp4`)
- [x] Working workbench, HTTP API and MCP server from one codebase
- [x] Accuracy, trust and build-quality evidence in the repository
- [x] Eligibility confirmed by the team: 2–4 members, one entry, original work, no Edition 1 top-10 member
- [x] Team size and division eligible for the Students category
- [ ] Devpost team invitations sent and accepted (2 named members)
- [ ] Team names and college affiliations on Devpost (and slide 1 if the deck is submitted)
- [ ] MP4 uploaded to YouTube or Vimeo; URL pasted into Devpost
- [ ] Devpost gallery and submission form completed before **December 6, 2026, 11:45 p.m. IST**

## Where each judging weight is answered

| Weight | Evidence |
| --- | --- |
| Accuracy (40 %) | Cited claims, requirement-by-requirement statuses, arithmetic re-addition, sourced dates and units, published blind misses. |
| Customer value (30 %) | Target-aware recommendation, delivered-scope ranking, exact next call, versioned brief and saved-case workflow. |
| Trustworthiness (20 %) | Confidence and basis, `needs_human`, limitations, `needs_data` instead of a pass, no open-market vendor invention, no engineering approval. |
| Build quality (10 %) | One engine behind UI/API/MCP, verification suite, 20 schemas, health endpoints, a Docker image built and health-probed in CI, documented inputs. |
