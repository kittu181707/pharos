# Release-candidate integration record

Starting point: `5937785035c41ac107d8c7dc31f2b5279a69377b` (PR #24), which includes
PR #12's newer authenticated API/MCP, persisted cases, and original
verification work. `main` was inspected at `45afa7d9479344004776aeffeff8ca71233ebe12`
and is not the target of a direct push. At inventory time there were 25
remote branches and 24 PRs. PRs #1–11 were merged. The open #13–23
branches were single-commit siblings of #12, not already integrated.

| Branch or PR | Candidate disposition |
| --- | --- |
| #12 product discovery and private operation; #24 real browser media | Start here to preserve the verified authentication, provenance, restart, browser and model boundary. #24's CI picked Python 3.14 and fell back to an incompatible PocketSphinx source build; pin 3.12 to the Docker/runtime version, retain optional tests. |
| #13 document understanding | Port source-bound standards, review-only multilingual/drawings and guarded extraction. Preserve abstention for ambiguous columns, inferred engineering values and footnotes. Regenerate original and changed schemas; schema drift caused the branch's failure. |
| #14 commercial/discovery | Port sourced planning NPV/lifecycle timing and cautious category/duplicate handling. Do not invent quote pages, signature authenticity or jurisdiction authority. Regenerate schemas (branch failed its schema gate). |
| #15 schedule/forecast | Add a bounded, source-linked conditional simulation. Reuse stricter V41 XER/XML parsers and chronological fit; the sibling's alternate parser dropped unsupported logic and its interval did not justify a prospective reliability claim. |
| #16 storage/security/ops | Preserve existing tested tenant SQLite and protected transports. Do not activate an alternate middleware or claim PostgreSQL from mock-driver tests. |
| #17 hybrid/eval | Preserve existing evidence-gated local model route and authenticated MCP. Do not switch to a parallel middleware or treat canned model replies as verified extraction. |
| #18 multimodal/linkage | Retain real #24 codec path; implement source-cited bounded exact-anchor linkage and quarantine ambiguous joins. Do not replace native speech/video with caller transcripts. |
| #19 provenance/reliability | Retain existing scoped recovery lineage and trust boundaries. Do not make benchmark or production/security assurances from historical workstation results. |
| #20 adjudication | Port local review packets and freshness gates only with fail-closed operator trust; not a public signing or approval tool. |
| #21 offline profiles | Port SHA-256/operator manifest and bounded planning metadata, preserve the verified wheel installer, no network-isolation claim from environment variables alone. |
| #22 specialist suite | Replace dynamic wrappers that could return unavailable with four explicitly typed, actual MCP/API tools and runtime assertions. Catalog, bid, doc and vendor improvements land in their existing tools. |
| #23 accuracy | Preserve the date-or-lead-time vendor question. Cite uncertainty for rounding near a threshold without clearing an explicit out-of-band value. Frozen inputs/labels and the original engineering regression remain unchanged. |
| Other existing refs | Audited historical/merged lane refs (`docs/submission-release`, `feat/case-integrity`, `feat/kaya-judge-release`, `feat/recovery-scope`, `feat/workbench-visual-refresh`, and `fix/{evidence-coverage-backtest,final-release-verification,procurement-evidence-audit}`) are already represented by the base/ancestry. Divergent `feat/{frozen-eval-audit,review-accuracy}` and `fix/recovery-plan-answer` contain earlier replays and overlapping case logic; retain stable datasets and higher-confidence checks rather than replay those commits wholesale or present their historical scores as new. |

Full scope is listed in the [official requirements map](KAYA_RC_REQUIREMENTS.md).
A verified regression is not a completed blind assessment or submission.
