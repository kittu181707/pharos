# MCP smoke fixture source-claim audit

Run the existing local verifier with its JSON report:

```sh
uv run --locked python examples/mcp_verify.py --json-report /tmp/pharos-mcp-contract.json
```

The verifier checks every registered specialist's bundled smoke response contract.
For a **selected subset**, it also derives expected values from specific
lines in fixture files or inline excerpts, not from the tool's result or the
mere presence of evidence. It checks that values agree, that a citation names
the right document and content hash, and that its quote is the exact supporting
line. It uses the existing quote verifier and validates the tool's page or
line locator where applicable.

The report keeps these checks distinct:

- `supported`: selected values and their citations agree with the fixtures.
- `mismatch`: a selected claim differs or its supporting citation does not match.
- `unavailable`: no suitable retained original source or reviewed mapping for this sample.
- `fixture_invalid`: a mapped source cannot be located or unambiguously parsed.

The current bundled inputs map 17 claims across 7 tools. The comparison,
consequence screening, submittal inspection, recovery, alternatives and
expedite preview samples account for 13 named source-line checks. The bid
leveling sample contributes four separately counted buyer-excerpt checks.
Those checks cross-check normalized bid cells against the quotation excerpt
at the reported JSON pointer, match the exact vendor and scope in the tool
response, and retain the fixture JSON hash. The original supplier quotations
are not shipped: the excerpt's declared page and document are checked only
for consistency with the fixture, not as independently verified locators.
Seven tools are reported unavailable for this additional audit. Mismatches and invalid mapped fixtures fail the verifier; the report
is written first when requested. This is a bounded regression on overlapping
bundled inputs, not a claim of general citation correctness, external issuer
authenticity, independent adjudication, or holdout accuracy.
