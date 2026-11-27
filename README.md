# Pharos

Pharos exposes two deterministic procurement checks over MCP stdio. They operate on facts you supply, return structured JSON, and echo the source reference for each input. They do not fetch or verify source documents. Neither tool calls a model or requires an API key.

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

The suite exercises the elevator and arrival development fixtures, boundary and conflict cases, and a real MCP client/server subprocess. The milestone-recovery and PO-slack cases in `tests/fixtures/pharos_development_cases.json` are specifications for a later checkpoint; those tools are not implemented here yet.
