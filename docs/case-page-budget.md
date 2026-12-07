# Case page budget

Each case analysis accepts at most **1,200 parsed pages** across incoming documents and
revisions. Package and library files count too. The active set after a successful update
must also fit within 1,200 pages, including documents retained from earlier requests.
Individual file limits and the 64-document request limit still apply.

Replacing an active document with a shorter version releases capacity. Prior revisions
are retained and do not count toward the active page budget. If the final active set is
over budget, the update is rejected without saving revisions or input changes. Existing
cases above the limit are not truncated; reduce their active document set before
reanalyzing them. If splitting a case, keep the full evidence needed for each decision.

Authenticated MCP responds with `CASE_PAGE_LIMIT` and corrective guidance. A single-file
limit failure keeps its separate `DOCUMENT_LIMIT` response. The case budget limits
parsed pages delivered to analysis, not raw bytes across the whole case, storage of
historical revisions, aggregate memory, or concurrency across requests.
