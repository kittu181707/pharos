# Review a quotation and its attachments

Supply the quote and any locally obtained PDF or text attachments explicitly:

```sh
uv run --locked python -m pharos.bid_documents quote.pdf --attachment addendum.pdf --attachment terms.txt
```

A single-file call keeps its original output shape. A packet returns separate
reviews for the quotation and each supplied attachment. Each review lead keeps
its own file digest and page number; do not assume page 2 in two files refers
to the same source. The packet accepts at most eight files and twice the
single-file byte budget. It uses the same per-file PDF parser and page limits.

The scan flags common English attachment references and qualifications such
as “does not cover”, “limited to”, “contingent upon”, and buyer expenses,
including on later pages and in footnote text. OCR snippets are review only.
A referenced annex is not proof that it was supplied. The reviewer must
check completeness, controlling revisions, document priority and conflicts.

The scanner does not open external links or embedded PDF files, associate
references with submitted files by filename, interpret legal effect, or
produce executable bid terms. No detected snippet clears a hold or is
passed directly into bid leveling. Custom wording, non-English clauses,
scanned documents, and complicated layouts may be missed; absence of a lead
is not proof that a qualification is absent.
