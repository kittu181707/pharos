# Pharos

**Spend only what the recovery target requires.** Pharos helps equipment buyers compare delivered bid scope, check a substitute against the project requirements, and decide which recovery option to pursue. The workbench and Amber MCP share the same evidence and decision engine.

Run the workbench with `uv run --locked pharos-api` or start the private API and MCP together with `docker compose up --build`. The default decision path uses no model or API key.

## Try the buying decision

Open the workbench with `uv run --locked pharos-api` and select **Buyer demo: two weeks for $15,000**. Change the target to **4** and click **Recalculate**. Pharos uses the same documents and stores the new brief as a second decision version.

| Buyer target | What to pursue | Why |
| --- | --- | --- |
| 2 weeks | $15,000 transformer substitution | Meets the target on conservative dates. The $42,000 expedite premium buys four additional modeled weeks and adds a factory-slot condition. |
| 4 weeks | Call the switchgear vendor about the $57,000 combined option | The swap alone recovers two weeks. The combined path could recover six if the slot is confirmed. Its $50,000 maximum modeled contract benefit is $7,000 below its cost. |

The [synthetic case](samples/buyer/target-tradeoff/) contains the spec, both equipment records, site constraints and cited quotes. Buyer guidance uses the lowest documented comparable cost among options that clear the compliance gate and meet the target on conservative dates with no unresolved conditions. If those prices are incomplete or in different currencies, the brief asks procurement for comparable quotes.

For competing expedite quotes, Pharos compares one offer per PO line and adds a premium only where the line would miss that plan's handoff cutoff. [Schedule inputs and quote ranges](docs/INPUTS.md#competing-expedite-quotes). Open a saved case to continue after a reload, or select **Download brief** to hand off the version, quotes and next call.

History shows how a revision changed the buyer's action, cost, dates, or next call. Each saved brief can be downloaded on its own. Browser edits check the version you opened, and a failed update leaves the last saved brief and its source documents together. Set a decision date to check any documented expedite quote validity. [Saved cases and dates](docs/INPUTS.md#cases-accumulate)

```sh
uv run --locked python examples/judge_replay.py
```

[Round 1 submission and demo](docs/SUBMISSION.md) · [Seven jobs and 14 tools](docs/SPECIALISTS.md) · [Tool registry](docs/TOOL_REGISTRY.json) · [Evaluation and published misses](docs/BLIND_EVAL.md)

### Compare delivered scope

Open **Buyer demo: compare three expedite offers on delivered scope**. The $8,000 rush premium becomes $46,000 when the separately quoted freight is added. The $27,000 delivered offer reaches the four-week target, so the combined plan costs $42,000 including the transformer. At six weeks, the $61,000 combined plan becomes the comparable option that meets the deadline. The tentative offer stays visible with its missing scope and a request for confirmation.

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

`recovery_brief` runs the document path end to end. A schedule gain is not an authorization to switch: `requirement_checks` and each option's `eligible_for_recommendation` report the compliance gate.

A schedule gain is not an authorization to switch: `requirement_checks` and each option's `eligible_for_recommendation` report the compliance gate. Incomplete prices return `incremental_cost: null` and separately cited `known_cost_components`. With an undated release or required drawing approval, the brief asks for the anchor rather than quoting a calendar week. Standalone schedule/arrival scores describe input completeness, not the probability a supplier will deliver.

**Worked example.** Transformer baseline week 82, alternate week 30, switchgear week 80, buyer needs 4 weeks: only **2** are recoverable and switchgear must be ready by
**week 78**. If switchgear is week 85 it controls both schedules and the swap gains **zero**.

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

Successful specialist and recovery calls return `meta`: elapsed tool wall time in milliseconds (excluding transport), attempted model calls, model IDs, tokens, and model API fees in USD. Values aggregate across documents and nested checks for the **current call**, including a reused decision; historic documents are not re-billed by reading a stored JSON record. With no model calls, tokens and fees are zero. If a provider doesn't report complete usage or an explicit USD fee, the corresponding total is `null`, not a guessed price. This is not a measure of local compute costs. The workbench footer shows the brief's live run metadata.

## Evidence and honesty

- Every value carries document, revision, page and a verbatim quote that is checked against the page. A page that cannot be read is never reported as "not stated".
- Multi-model catalogue tables use the offered model's column or are withheld; a number is never taken from a neighbouring row.
- The historical frozen blind run scored 5/27 full scenarios. The 135 item labels split into **72 correct, 44 abstentions, and 19 other mismatches**. Zero submittal items produced false compliance, and five catalog candidates contradicted explicit labels. [Audit method and original results](docs/BLIND_EVAL.md#historical-item-audit).
- The tuned regression remains **21/27 scenarios and 127/135 items**. [Published misses](docs/BLIND_EVAL.md#failures-that-remain-and-why-we-did-not-fix-them).
- A second, independently authored synthetic set scored **16/29 scenarios and 148/205 items** before fixes. A clean post-hoc contract-alignment regression on the same set scored **28/29 and 203/205**: submittal checks matched **132/132 items** with no false compliance verdicts, and decision briefs matched **7/7 scenarios and 45/45 items**. The only remaining miss is a **6.2%** impedance offer against a **6.18125%** tolerance ceiling. The frozen run and every earlier regression remain published; this is a same-set regression, not a new independent score. [Frozen results and remaining misses](docs/BLIND_EVAL.md#contract-alignment-regression-post-hoc).
- A generated wording stress test renders the same numbers with different units, qualifiers and row orders. It found **289 wrong-direction answers** on "shall not exceed" phrasings, all fixed; the current build returns the expected verdict on **9,600/9,600 generated items** with no refusals. This measures wording robustness, not field accuracy. [Method and before/after numbers](docs/BLIND_EVAL.md#wording-robustness-generated-not-an-accuracy-score).
- On the frozen first run, when Pharos answered a submittal field with a definite verdict instead of refusing, it was right **42/46 (91.3 %)**; the tuned run answered 84/95 with no wrong verdict. [Split](docs/BLIND_EVAL.md#precision-when-answering-separately-from-refusals).
- Three hash-pinned vendor PDFs exposed four misses in 17 field checks. The development retest scored **17/17** after two layout fixes. A local Qwen2.5 run yielded the same score and no verified additional proposals. [Per-file scores and latency](docs/REVIEW_EVIDENCE.md).
- The [manifest](data/public_docs_manifest.json) pins six UFGS specs and three manufacturer PDFs. CI verifies downloaded hashes and reports whenever Schneider blocks a runner download. The PDFs stay with their publishers.
- A first run on [UFGS 26 11 16](docs/BLIND_EVAL.md#public-guide-specification-probe) exposed project voltage examples in editor notes. Pharos now treats explicit blank project ratings as human-review holds.
- Documents in the samples are synthetic with fictional vendors. No confidential data.

## The calculators (no documents needed)

**`assess_delivery_risk`** ranks PO lines required together at one handoff and compares the current schedule with a vendor revision or proposed substitution. Example arguments (illustrative references):

```json
{
  "po_lines": [
    {
      "line_id": "transformer",
      "baseline": {"week": 82, "source": "PO-17 rev A, line 1"},
      "proposed": {
        "week": 30,
        "source": "Substitution quote rev B, page 2",
        "open_conditions": [{"description": "Confirm transport route", "source": "Logistics register, item 4"}]
      }
    },
    {"line_id": "switchgear", "baseline": {"week": 80, "source": "PO-25 rev C, line 3"}}
  ],
  "post_handoff_weeks": {"value": 2, "source": "Schedule, install and test activity 9"},
  "recovery_target_weeks": {"value": 4, "source": "Package manager's recovery brief, page 1"}
}
```

On the supplied dates, baseline completion is **week 84** (`max(82, 80) + 2`). The proposed completion is **conditionally week 82** (`max(30, 80) + 2`). Potential recovery is **two weeks**, so the four-week target is `not_met` even if the route is confirmed. The proposed ranking puts switchgear first with action `seek_earlier_date`: both items would have to be ready by **week 78**. The transformer still has a separate `resolve_condition` action. Change the switchgear baseline to week 85 and it controls both schedules: potential recovery becomes **zero**.

- **Inputs:** use unique PO-line IDs, nonnegative whole readiness weeks with the same origin, and the same fixed post-handoff duration in both scenarios. Readiness means ready at the handoff, not shipped. Include only lines required at this joint handoff. This is not a general multi-stage critical-path engine.
- **Revisions:** omit `proposed` for unchanged lines. To withdraw a date, supply a proposed record with `week: null` and its source. A proposed record replaces the whole baseline readiness record for that line: include conditions that still apply. With no revisions the tool returns baseline triage only.
- **Slack and actions:** `float_to_handoff_weeks` is how far a line can slip before the scenario handoff moves. `margin_to_deadline_weeks` is relative to the earlier of an optional `required_handoff_week` and the handoff needed for the recovery target. Negative margin calls for an earlier date, even on a line with positive float. `keep_order` is a schedule-only recommendation. For example, with a week-82 handoff, a change from week 70 to 75 is five weeks late versus the prior promise but still has seven weeks of slack.
- **Uncertainty and ties:** undated lines are listed first for follow-up; an incomplete scenario has no milestone or controlling-line claim. Known dates are ordered latest first, with all ties retained and IDs breaking display ties. Open conditions make calculated dates conditional. If the baseline itself is uncertain, any computed delta is a what-if comparison and the recovery-target verdict is `needs_data`. A recovery target compares the two milestones, independently of the absolute need-by date. Negative recovery means the revision makes completion later.

**`check_elevator_load`** compares a single lift with its documented payload limit in kilograms. Example arguments (illustrative references):

```json
{
  "section_kg": {"value": 2100, "source": "Packing list rev B, row 2"},
  "limit_kg": {"value": 3600, "source": "Logistics plan rev A, page 3"}
}
```

This returns `needs_data`: section weight alone cannot clear the lift. Supply `additional_load_kg` for **all** other payload, or `documented_gross_kg` for the **entire** lift. A known overweight section fails even without rigging data. A documented gross is never added to rigging again. Conflicting totals return `needs_review`. A result of `within_weight_limit` concerns only this weight comparison, not route or installation approval.

**`estimate_arrival`** evaluates a vendor-quoted production interval starting at drawing approval, followed by transit. Example arguments:

```json
{
  "quoted_production_weeks": {"minimum": 22, "maximum": 24, "source": "Quote rev C, page 2"},
  "transit_weeks": {"value": 2, "source": "Freight terms, row 1"},
  "approval_week": {"value": 6, "source": "Schedule rev A, row 17"}
}
```

The structured result gives **24–26 weeks after approval**, or **project weeks 30–32** on this calendar. Omit `approval_week` when it is unknown: the relative interval remains valid, `onsite_week_range` is null and the result requests the approval date. All weeks are nonnegative whole weeks with one origin. These are conditional quote bounds. Five distinct comparable deliveries can add an observed range. With at least nine, Pharos can also report a nominal 90% upper arrival bound, its rank, assumptions and source rows. The forecast is conditional on comparability and does not establish a delivery commitment.

## Verify

```sh
uv run --locked python -m pytest -q            # unit, interface and regression tests
uv run --locked python examples/mcp_verify.py   # independent MCP client calls all 14 tools
uv run --locked python eval/audit_procurement.py # citation and decision metrics on the sealed regression
uv run --locked python -m unittest discover -s tests -v   # the calculators' original fixtures
uv run --locked pharos-blind --label rerun     # score the blind set (first-run file is never overwritten)
```

The calculators' fixtures in `tests/fixtures/pharos_development_cases.json` are development checks, not blind results.

## Layout

`pharos/` core (ingest, tables, extract, compare, discovery, screen, schedule, checks, decide, server, api) · `ui/` React workbench · `samples/` synthetic packages ·
`blind/` independently authored scenarios · `docs/` data, evaluation, submission notes · `schemas/` JSON Schemas for tool outputs.
