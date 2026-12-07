# Architecture

Pharos shares one evidence and decision engine across the React workbench, FastAPI and Amber's MCP connection.

```mermaid
flowchart LR
    UI[React workbench] --> API[FastAPI]
    Amber[Amber or MCP client] --> MCP[MCP stdio or Streamable HTTP]
    API --> Core[Shared case preparation and tools]
    MCP --> Core
    Core --> Ingest[Read documents and isolate table rows]
    Ingest --> Facts[Cited fields and evidence holds]
    Facts --> Specialists[Compliance, logistics, schedule and commercial checks]
    Specialists --> Brief[Recovery options, buying action and next call]
    Core <--> Store[(SQLite revisions and briefs)]
    Brief --> Store
```

- `pharos/api.py` and `pharos/server.py` provide HTTP and MCP entry points. `pharos/core.py` resolves case inputs, loads allowed documents, and coordinates the shared tool calls.
- `ingest.py`, `tables.py`, and `extract.py` read source pages and produce cited facts. Local OCR and optional model proposals can surface leads for human review. The deterministic checks control the verdict.
- `compare.py`, `screen.py`, `schedule.py`, and `checks.py` assess technical and calendar constraints. `scope.py`, `bids.py`, and `vendors.py` provide standalone commercial and vendor checks.
- `decide.py`, `recovery_options.py`, and `exposure.py` compare schedule paths, quoted costs, and modeled delay exposure. `store.py` persists document revisions and versioned briefs in a transaction.
- Published tool contracts are in [schemas](schemas/) and the [tool registry](docs/TOOL_REGISTRY.json). Use the [private deployment instructions](docs/PRIVATE_DEPLOYMENT.md) for file boundaries and local services.
