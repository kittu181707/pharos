# Credential contradictions in prequalification

A pasted, apparently unexpired license does not pass when the packet also
contains a matching number and an explicit adverse status or inconsistent
expiry. The tool shows both excerpts and marks the criterion `needs_data`;
it does not decide which excerpt is current or authentic.

When the original-byte check succeeds for a proposed license pass, Pharos
also looks for explicit status or expiry conflicts tied to the exact
credential number on readable lines of the same cited document. It does
the same for a certification when the buyer supplied the certificate
number. A numbered line such as `License DEMO-221 · Status: Suspended`
blocks the pass despite an unexpired excerpt on another page. A different
number or an explicitly negated statement is not treated as that
credential's adverse status. The added citation carries the exact
original-file SHA-256, document label, readable page, extracted row and line.

The existing `source_verification` field describes whether this workflow
attempted original-byte checks. The additive `original_document_checks`
field says whether the cited criteria's quote-to-original checks all
completed, were incomplete, or were not requested. `complete` does not
mean the packet contains evidence for every requirement. It does not
mean an issuer, embedded signature, or license is verified, and it can
coexist with `needs_data` when those exact bytes contain a conflict.

The check deliberately matches a narrow set of explicit numbered lines
in cited readable files, not all document layouts, notices, languages,
or external registries. It does not validate a licensing authority's
current record, certificate validity, insurance policy binding, issue
dates, or signing times. A valid detached signature from an operator's
trusted key authenticates the exact bytes against that key only. It
cannot clear contradictory content. If a credential matters to selection,
confirm its exact identifier and status directly with its issuer.
