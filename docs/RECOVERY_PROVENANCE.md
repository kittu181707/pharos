# Export structural lineage from a recovery brief

Save the raw JSON result of one `recovery_brief` as a local file. Export
a graph without rerunning the procurement decision or accessing its case
database, original documents, or network:

```sh
umask 077
uv run --locked python -m pharos.provenance decision.json > lineage.json
```

The versioned JSON contains nodes and directed edges. Node IDs are JSON
Pointers into the submitted result (the empty string identifies its root).
The export lists the result version and declared input hash. It maps typed
requirement evidence and finding citations to declared document references,
keeping document, role, revision, SHA-256, page and quote. It links explicit
recommended, selected and assessed option IDs against unique listed options
and preserves quote IDs between those options. An assessment's ID may not be
in the listed alternatives, e.g. when a standalone baseline isn't listed;
the exporter reports that rather than inventing a node.

Null values, empty citation collections, missing documents, mismatched
metadata, out-of-range or unreadable pages, and ambiguous references are
visible. Caller fact assertions never link as verified document evidence.
Free-text source strings and untyped quote intake metadata aren't turned into
verified claims. The exporter deliberately reports no typed citation for
the currently untyped date/price claims, even if a source was described
elsewhere in the result.

A metadata match does **not** authenticate a document, verify a quote
against source bytes, establish semantic support or reconstruct how one tool
influenced another. Only reported local verification and structural
relationships are visible. This is a scoped recovery-brief lineage export,
not a comprehensive audit of all Pharos specialists or a proof of
engineering compliance. Because the graph includes verbatim evidence,
apply the same access controls as to the original brief.
