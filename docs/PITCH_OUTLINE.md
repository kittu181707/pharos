# Pitch outline (10 slides + judge-deck vendor appendix)

1. **Pharos.** "The vendor says 52 weeks faster. Pharos tells the buyer how many of those weeks the project can actually use, and what has to be true to get them." Track 03, Vertical Agents.
2. **The problem.** Switchgear and transformers take 52–160 weeks, so buyers accept alternates every week. Today a deviation is flagged but its consequences and its effect on the milestone are not.
3. **The question.** "We need to recover N weeks. Will this substitute do it, and what else has to be true?" Who asks: the procurement or package manager. Amber calls it when an alternate appears.
4. **Seven specialist jobs, 14 callable tools.** Compliance (`check_submittal`, `compare_substitution`), discovery (`find_alternatives`, `discover_vendors`), change impact (`screen_consequences`, `check_elevator_load`), delivery risk (`assess_delivery_risk`, `estimate_arrival`, `assess_stage_path`), commercial leveling (`level_bids`, `level_recovery_quote`, `preview_expedite`), vendor pre-qualification (`prequalify_vendor`), recovery decision (`recovery_brief`). Structured JSON, page-and-quote evidence, one core behind MCP, API and UI.
5. **One finding vocabulary.** conclusive / cleared (one constraint only) / needs engineer / not stated / could not read. No "approved", ever.
6. **The demo case.** 52 weeks earlier on paper, 2 weeks at the milestone, because switchgear controls. The elevator limit blocks the route. Next call: the switchgear vendor.
7. **Trust.** Every number cites page and quote; a quote not found on the page is dropped; no electrical clearance, no invented costs; "not stated" and "could not read" are different questions.
8. **Unfamiliar inputs and revisions.** A scanned page, a layout never seen, a revised vendor reply that changes the same decision and shows what changed.
9. **Honest evaluation.** First-run results on unfamiliar documents (milestone findings 2/11; final fields 125/144, findings 7/16), what broke, the generic fixes, the regression tests. Self-authored synthetic data, no engineer review yet.
10. **Build quality and next steps.** Default path needs no model: $0 and about 0.06 s per call; 273 passing tests, 4 skipped by design; blind set published with its poor first run. Round 2: engineer-checked electrical method, OCR with citations, nameplate-at-delivery check against accepted conditions (Track 02 bridge).
11. **Vendor appendix (judge deck).** Discovery is registry-backed; pre-qualification treats missing evidence as `needs_data`. Sample: 10 pass, 1 litigation flag, `pass_with_flags`.
