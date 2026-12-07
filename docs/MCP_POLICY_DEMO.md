# Independent MCP procurement policy demo

```sh
uv run --locked python examples/pharos_procurement_policy_agent.py --scenario all
```

This is a standalone, rule-based MCP client, not a script invoked by the server. It negotiates stdio, discovers the tool contracts, then selects its next call from the evidence it receives. Pharos runs in a fresh process with in-memory cases and model inference disabled. Everything in the example, including the purported supplier availability statement, is synthetic or comes from Pharos's bundled synthetic sample. The child disallows Python socket connections. Nothing is uploaded to a hosted service or written to durable case storage.

The client first asks Pharos to find supported alternatives. It checks that the proposed exact model has a matching local document and evidence on both sides of each requirement. For these local text fixtures, it independently checks document names, SHA-256, page numbers and literal quote text. It independently calls the submittal tool on that model. It requests recovery options only after both technical checks pass and the supplied availability statement explicitly names that model. It does not infer supplier availability from a catalogue listing, technical pass, or lead-time claim. Possible stops include missing evidence, deviation, unavailable or unconfirmed supply, and a missing or malformed tool response.

`tests/test_mcp_procurement_policy_agent.py` verifies all five scenarios over a real local MCP connection. It also corrupts one otherwise-real reply at each handoff to verify that missing evidence, unexpected models and malformed results block further action. The example reports a policy action and a trace, not an engineering approval or purchase. All outputs require human approval; the client has no ordering function. There is no Kaya Amber connection, no OAuth negotiation, no production load result, and no independent confirmation of real vendor availability or document authenticity.
