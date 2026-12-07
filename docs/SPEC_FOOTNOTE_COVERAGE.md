# Specification footnote review

A buyer reference such as `see Note 2`, `subject to footnote A`, or
`[2]` on verified requirement evidence prevents a definitive result until
the qualification is reviewed. The submittal and library results preserve
the provisional numerical values, change a definitive verdict to
`needs_review`, and cite any readable candidate note on its original page.
Existing missing, unreadable, and conflicting verdicts are preserved. A
reference with no readable definition or competing definitions is explicit
about the uncertainty instead of assuming the note does not apply.

Scope is inline bracketed numeric or single-letter labels and named note
references, with matching standalone named or bracketed definitions in
readable buyer text. Labels are matched across pages of the same buyer
document only; repeated definitions on different pages are ambiguous, even
when their text happens to match. Unlinked and supplier-only notes do not
change the buyer verdict. Repeated text, arbitrary cross-document or
across-revision references, superscripts, unlabeled continuations, OCR-only
notes, implicit conditions, and resolution of a note's engineering meaning
are not supported. Treat the existing result as document screening, not
technical approval. Never infer that the document contains no further notes
from an absence of detected references.
