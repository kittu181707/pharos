# Linked MCP tool regression matrix

This supplements the 14-tool individual contract replay and the local
alternative/submittal policy demo. The tests launch the actual authenticated
Pharos MCP server with temporary SQLite state and connect over localhost
using the Python MCP SDK. Only bundled or synthetic data is used. No public
registry, model provider, supplier, or Amber connection is made.

```sh
uv run --locked pytest -q tests/test_mcp_handoff_matrix.py
```

| Linked calls | Positive check | Hold or error checked |
| --- | --- | --- |
| Arrival estimate + post-handoff stage path → joint delivery-risk assessment | For two cited weeks, a different PO line is controlling. Both scenarios recover four modeled weeks; quoted dates remain conditional and the critical-stage sources reach the downstream request. | Missing approval holds the arrival handoff; an undated sibling withholds both milestone dates and recovery. A malformed duration or a missing stage dependency stops the downstream call with a structured error. |
| Expedite preview → scope leveling and recovery brief | A real MCP preview provides exact quote lines, digest, terms and candidate ID. A sourced on-time freight add-on plus included offload closes scope; the recovery brief reproduces the scoped upgrade cost and the best/conservative recovery. | Conflicting price lines produce no draft. Missing offload or an add-on in the wrong currency keeps the full plan price unknown and prevents a purchase-switch recommendation in this fixture. |
| Registry discovery → vendor prequalification | An evidence-backed candidate exactly matches one supplied packet; quoted registry claims do not establish availability or risk clearance, and excerpt-only prequalification is still labeled excerpt-only. | A stale registry stops the handoff. Missing required originals leaves the qualification unresolved; a documented expired license produces a failure. |

The client checks negotiated contract versions and declared successful
structured outputs against their JSON schemas when the registry exposes
them. Structured application errors must have a stable code, an actionable
explanation, and no successful structured payload. The scope tool's
review is checked against recovery's review of the **same underlying
quote and scope**, rather than treating the earlier decision as executable.
The tests are not a simulation of supplier behavior, live source authenticity,
an independent accuracy benchmark, proof of a hosted deployment, or coverage
of every possible tool pairing. They do not import a live quote or place an
order.
