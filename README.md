# Pharos

**Spend only what the recovery target requires.** Pharos helps equipment buyers compare delivered bid scope, check a substitute against the project requirements, and decide which recovery option to pursue. The workbench and Amber MCP share the same evidence and decision engine.

Run the workbench with `uv run --locked pharos-api` or start the private API and MCP together with `docker compose up --build`. The default decision path uses no model or API key.

## Try the buying decision

Open the workbench with `uv run --locked pharos-api` and click **Try a sample case**. Change the target to **4** and click **Recalculate**. Pharos uses the same documents and stores the new brief as a second decision version.

| Buyer target | What to pursue | Why |
| --- | --- | --- |
| 2 weeks | $15,000 transformer substitution | Meets the target on conservative dates. The $42,000 expedite premium buys four additional modeled weeks and adds a factory-slot condition. |
| 4 weeks | Call the switchgear vendor about the $57,000 combined option | The swap alone recovers two weeks. The combined path could recover six if the slot is confirmed. Its $50,000 maximum modeled contract benefit is $7,000 below its cost. |

![Pharos recovery workbench showing the two-week transformer substitution and competing recovery options](docs/images/recovery-workbench.png)

The [synthetic case](samples/buyer/target-tradeoff/) contains the spec, both equipment records, site constraints and cited quotes. Buyer guidance uses the lowest documented comparable cost among options that clear the compliance gate and meet the target on conservative dates with no unresolved conditions. If those prices are incomplete or in different currencies, the brief asks procurement for comparable quotes.

For competing expedite quotes, Pharos compares one offer per PO line and adds a premium only where the line would miss that plan's handoff cutoff. [Schedule inputs and quote ranges](docs/INPUTS.md#competing-expedite-quotes). Open a saved case to continue after a reload, or select **Download brief** to hand off the version, quotes and next call.

History shows how a revision changed the buyer's action, cost, dates, or next call. Each saved brief can be downloaded on its own. Browser edits check the version you opened, and a failed update leaves the last saved brief and its source documents together. Set a decision date to check any documented expedite quote validity. [Saved cases and dates](docs/INPUTS.md#cases-accumulate)

```sh
uv run --locked python examples/judge_replay.py
```

[Round 1 submission and demo](docs/SUBMISSION.md) · [Seven jobs and 14 tools](docs/SPECIALISTS.md) · [Tool registry](docs/TOOL_REGISTRY.json) · [Evaluation and published misses](docs/BLIND_EVAL.md)

### Compare delivered scope

Open **Compare three expedite offers on delivered scope**. The $8,000 rush premium becomes $46,000 when the separately quoted freight is added. The $27,000 delivered offer reaches the four-week target, so the combined plan costs $42,000 including the transformer. At six weeks, the $61,000 combined plan becomes the comparable option that meets the deadline. The tentative offer stays visible with its missing scope and a request for confirmation.

Open **Scope and price sources** in the options table to see each buyer requirement, supplier term and separately sourced adder. Eight targeted synthetic cohorts moved from 40/160 exact matches on the previous release to 160/160 on the same inputs. [Paired evaluation and limitations](docs/RECOVERY_SCOPE_EVAL.md)

### Level five bids, then track confirmed recovery offers

Choose **Bid leveling** and run the five-bid sample. Aster excludes freight and gets a **$7,500 planning plug** from two comparable peers. Dover's lines total **$111,000** against its **$104,000** stated subtotal. The matrix keeps those bids out of the comparable price list.

In a recovery brief, **Add a supplier expedite quote** previews the exact readiness, price, expiry and condition lines. Confirm the full quote and the PO line before saving. Pharos still evaluates a valid existing-order expedite if the substitute has no usable arrival date. [Quote format, bids and stage inputs](docs/INPUTS.md).

### Source and pre-qualify vendors without invented companies

Open **Vendor desk**. Discovery ranks only the registry you supply: every shortlisted vendor needs a source URL, a retrieval date, and a quoted claim whose text actually contains the required capability or certification. A vendor without a source, unsupported claim text, the required capability or the right location is excluded with the reason. If nothing qualifies, the result is `none_found` and Pharos states that it did not search the open market. If more vendors match than `max_candidates`, the omitted count is disclosed rather than silently dropped.

Pre-qualification scores a supplied evidence packet against your requirements. Each criterion is `pass`, `flag`, `fail` or `needs_data`, with a verbatim quote and page reference. A missing insurance certificate is a request to the vendor, not a pass: the result carries `pass_with_flags`, `fail` or `needs_data` at the packet level and names every item a human must resolve. Run `uv run --locked python examples/vendor_mcp_demo.py` to call both vendor tools over MCP and print their shortlists, exclusions, counts and fees.

## Procurement tools on one MCP server

Seven specialist jobs, 14 callable tools, one evidence contract. Every output returns `confidence`, `confidence_basis`, `needs_human` and `limitations`; evidence that is missing, unreadable or unsourced becomes a question, never a pass.

| Specialist job | Tools | Answers |
|---|---|---|
| Compliance review | `check_submittal`, `compare_substitution` | Requirement by requirement: complies / deviates / missing / unreadable / conflicting / needs_review, spec and submittal quoted side by side; then the documented differences and supplier gaps |
| Discovery | `find_alternatives`, `discover_vendors` | Which models in a library **you supply** could meet the spec; which vendors in a registry **you supply** have a sourced capability and location match |
| Change impact | `screen_consequences`, `check_elevator_load` | What each documented change does to a project constraint (elevator, floor, door, clearance, cooling); whether one lift clears its documented payload limit |
| Delivery risk | `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path` | Weeks recovered at the shared handoff, the controlling PO line, float and margin; an on-site week range from a quoted interval; the sourced post-handoff critical path |
| Commercial leveling | `level_bids`, `level_recovery_quote`, `preview_expedite` | Scope matrix, arithmetic re-addition and planning plugs; recovery premium against required delivered scope; reviewable expedite terms with exact source lines and a text hash |
| Vendor pre-qualification | `prequalify_vendor` | Criterion-by-criterion packet review: legal registration, licensing, insurance, safety, financial standing, litigation and capacity, each with evidence or `needs_data` |
| Recovery decision | `recovery_brief` | Options (substitute / expedite / combined) compared at the same milestone with sourced costs only, PO lines ranked by effect, a target-aware recommendation and drafted questions |

A schedule gain is not an authorization to switch: `requirement_checks` and each option's `eligible_for_recommendation` report the compliance gate. Incomplete prices return `incremental_cost: null` and separately cited `known_cost_components`. With an undated release or required drawing approval, the brief asks for the anchor rather than quoting a calendar week. Confidence reports evidence completeness, while outcome probabilities require separate calibration.

[Calculator walkthroughs](docs/CALCULATORS.md) · [Architecture and data flow](ARCHITECTURE.md)

## Run

```sh
uv sync --locked
uv run --locked python -m pharos.server            # MCP over stdio
uv run --locked python -m pharos.server --http --port 8808
uv run --locked pharos-api                          # web workbench + API on :8000
```

Private containers expose the workbench on `127.0.0.1:8000` and Streamable HTTP MCP on `127.0.0.1:8808/mcp`. A named volume stores both interfaces' cases. The container includes local Tesseract for scanned-page review. [Private deployment and local model setup](docs/PRIVATE_DEPLOYMENT.md).

MCP client configuration (replace the directory):

```json
{"mcpServers": {"pharos": {"command": "uv", "args": ["--directory", "/path/to/pharos", "run", "--locked", "python", "-m", "pharos.server"]}}}
```

Try it on the bundled synthetic packages: `package_dir: "samples/milestone/m-01-harbor"`. `examples/mcp_client_demo.py` is a complete client.

To run discovery and carry its supported offer into the recovery brief:

```sh
uv run --locked python examples/mcp_client_demo.py samples/dev/dev-02-birch 4 --candidate samples/dev/dev-01-oakridge/alternate.pdf --candidate samples/dev/dev-02-birch/alternate.pdf --facts examples/delay-exposure.json
```

This example uses disclosed synthetic inputs. The same `examples/delay-exposure.json` can be pasted into **Project facts** in the workbench before opening Birch. It models **one** late week at USD 25,000 versus a USD 30,000 premium: even if the schedule improves by 22 weeks, the conditional net benefit under that clause is **−USD 5,000**. The recommendation still respects technical holds. See [contract term inputs](docs/INPUTS.md#optional-delay-exposure).

## Models, cost and speed

| Execution path | Benchmark | Correct | Median tool time | Model calls / tokens | Model API fees |
| --- | --- | ---: | ---: | ---: | --- |
| Rules, default | Original three manufacturer PDFs | 17/17 | 131 ms per PDF | 0 / 0 | USD 0 |
| Rules plus local Qwen2.5 0.5B review | Same three PDFs | 17/17 | 10.74 s per PDF | 3 / 2,075 total | USD 0 via local inference |

The paired review model yielded zero additional verified proposals. Timings describe that published Windows development run, excluding transport. Local compute and electricity were unmeasured. [Raw runs and limitations](docs/REVIEW_EVIDENCE.md#public-manufacturer-pdfs)

Successful specialist and recovery calls return `meta`: elapsed tool wall time in milliseconds (excluding transport), attempted model calls, model IDs, tokens, and model API fees in USD. Values aggregate across documents and nested checks for the **current call**, including a reused decision; historic documents are not re-billed by reading a stored JSON record. With no model calls, tokens and fees are zero. If a provider doesn't report complete usage or an explicit USD fee, the corresponding total is `null`, not a guessed price. This is not a measure of local compute costs. The workbench footer shows the brief's live run metadata.

## Evidence and honesty

- Every value carries document, revision, page and a verbatim quote that is checked against the page. A page that cannot be read is never reported as "not stated".
- Multi-model catalogue tables use the offered model's column or are withheld; a number is never taken from a neighbouring row.
- The historical frozen blind run scored 5/27 full scenarios. The 135 item labels split into **72 correct, 44 abstentions, and 19 other mismatches**. Zero submittal items produced false compliance, and five catalog candidates contradicted explicit labels. [Audit method and original results](docs/BLIND_EVAL.md#historical-item-audit).
- The tuned regression remains **21/27 scenarios and 127/135 items**. [Published misses](docs/BLIND_EVAL.md#failures-that-remain-and-why-we-did-not-fix-them).
- A second, independently authored synthetic set scored **16/29 scenarios and 148/205 items** before fixes. A clean post-hoc contract-alignment regression on the same set scored **28/29 and 203/205**: submittal checks matched **132/132 items** with no false compliance verdicts, and decision briefs matched **7/7 scenarios and 45/45 items**. The only remaining miss is a **6.2%** impedance offer against a **6.18125%** tolerance ceiling. The frozen run and every earlier regression remain published; this is a same-set regression, not a new independent score. [Frozen results and remaining misses](docs/BLIND_EVAL.md#contract-alignment-regression-post-hoc).
- The fresh Round 2 sealed run matched **6/11 scenarios and 60/66 labeled items** on independently AI-authored cases based on public records. Recovery briefs matched **2/7 exact**, and structured delivery risk matched **4/4 exact**. A clean post-hoc contract regression on the unchanged set matched **10/11 and 65/66** after fixing the purchase-order lead-time anchor, an excluded-transport hold, and the keep-plan milestone value; the remaining miss is next-call wording. [Frozen inputs, first-run misses and regression](docs/BLIND_EVAL.md#round-2-post-hoc-contract-regression)
- A generated wording stress test renders the same numbers with different units, qualifiers and row orders. It found **289 wrong-direction answers** on "shall not exceed" phrasings, all fixed; the current build returns the expected verdict on **9,600/9,600 generated items** with no refusals. This measures wording robustness, not field accuracy. [Method and before/after numbers](docs/BLIND_EVAL.md#wording-robustness-generated-not-an-accuracy-score).
- On the frozen first run, when Pharos answered a submittal field with a definite verdict instead of refusing, it was right **42/46 (91.3 %)**; the tuned run answered 84/95 with no wrong verdict. [Split](docs/BLIND_EVAL.md#precision-when-answering-separately-from-refusals).
- Three hash-pinned vendor PDFs exposed four misses in 17 field checks. The development retest scored **17/17** after two layout fixes. A local Qwen2.5 run yielded the same score and no verified additional proposals. [Per-file scores and latency](docs/REVIEW_EVIDENCE.md).
- The [manifest](data/public_docs_manifest.json) pins six UFGS specs and three manufacturer PDFs. CI verifies downloaded hashes and reports whenever Schneider blocks a runner download. The PDFs stay with their publishers.
- A first run on [UFGS 26 11 16](docs/BLIND_EVAL.md#public-guide-specification-probe) exposed project voltage examples in editor notes. Pharos now treats explicit blank project ratings as human-review holds.
- Documents in the samples are synthetic with fictional vendors. No confidential data.

## Verify

```sh
uv run --locked ruff check pharos tests eval examples scripts
uv run --locked python -m pytest -q            # unit, interface and regression tests
uv run --locked python examples/mcp_verify.py   # independent MCP client calls all 14 tools
uv run --locked python eval/audit_procurement.py # citation and decision metrics on the sealed regression
uv run --locked python -m unittest discover -s tests -v   # the calculators' original fixtures
uv run --locked pharos-blind --label rerun     # score the blind set (first-run file is never overwritten)
```

Fetch the publisher PDFs before running the public-document checks.

```sh
uv run --locked python scripts/fetch_public_docs.py --allow-blocked schneider-470r480.pdf
uv run --locked python eval/vendor_pdf_probe.py --expect-all --allow-missing schneider-470r480.pdf
```

With all three PDFs the original probe scores 17 checks. If Schneider returns HTTP 403, the probe reports the omitted file and scores 12 checks. A previously downloaded copy can be used if its SHA-256 matches the manifest. [Expanded five-PDF probe](docs/REVIEW_EVIDENCE.md#five-manufacturer-datasheets)

The calculators' fixtures in `tests/fixtures/pharos_development_cases.json` are development checks, not blind results.

## Layout

`pharos/` core (ingest, tables, extract, compare, discovery, screen, schedule, checks, decide, server, api) · `ui/` React workbench · `samples/` synthetic packages ·
`blind/` independently authored scenarios · `docs/` data, evaluation, submission notes · `schemas/` JSON Schemas for tool outputs.
