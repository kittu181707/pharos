# Pharos

Pharos exposes three deterministic procurement tools over MCP stdio. They operate on facts you supply, return structured JSON, and preserve the supplied source references. They do not fetch or verify source documents, call a model, or require an API key.

## Run

From the repository root with [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer:

```sh
uv sync --locked
uv run --locked python -m pharos.server
```

The second command waits for an MCP client on stdin. To launch it from a client instead, use this configuration, replacing the directory with your checkout:

```json
{
  "mcpServers": {
    "pharos": {
      "command": "uv",
      "args": ["--directory", "D:/opencode/pharos", "run", "--locked", "python", "-m", "pharos.server"]
    }
  }
}
```

## Tools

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

The structured result gives **24–26 weeks after approval**, or **project weeks 30–32** on this calendar. Omit `approval_week` when it is unknown: the relative interval remains valid, `onsite_week_range` is null and the result requests the approval date. All weeks are nonnegative whole weeks with one origin. These are conditional quote bounds, not historical forecasts or committed delivery dates.

## Verify

```sh
uv run --locked python -m unittest discover -s tests -v
```

The tests exercise all 11 development cases in `tests/fixtures/pharos_development_cases.json` and additional boundary and conflict cases. The milestone-recovery and PO-slack fixtures run through an actual MCP stdio client/server subprocess, using only the fixture inputs in the tool calls. These are development checks, not blind evaluation results.
