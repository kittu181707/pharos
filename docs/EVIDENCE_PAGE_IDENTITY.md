# Evidence page identity

Two files can have the same SHA-256 because they contain identical bytes while
representing different case roles or submitted revisions. For example, a supplier
can submit identical bytes as revisions A and B, and a buyer may independently
have registered the same file under a different role or name. A digest alone
cannot identify which one the citation means.

The workbench now sends the citation's exact document name, role, and revision
in addition to the case, digest, and page. For API clients:

```text
GET /api/cases/{case_id}/page?sha=...&page=1&document=offer.txt&role=alternate&revision=A
```

URL-encode the query parameters. Provide all three identity parameters together.
An explicit empty `revision=` selects only an unlabelled source, not any
revision. The response returns the exact resolved identity, including revision. The workbench rejects a response whose identity does not match its link; links to OCR-review pages also carry source identity.
An exact identity that is absent returns 404. A legacy request containing only
`sha` and `page` still works if there is exactly one identity for that digest
in the case; multiple identities yield 409 without selecting the latest
submitted revision. Repeated parses of the same identity do not make it
ambiguous.

The normal authenticated private-API tenant and case boundaries still apply.
Resolving the correct local source does not authenticate the publisher or
establish that a quotation supports a conclusion.
