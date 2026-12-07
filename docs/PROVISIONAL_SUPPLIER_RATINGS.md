# Provisional technical ratings

An issued requirement of 1,250 kVA was shown as compliant against a supplier
quote of the same number even when that quote explicitly said “subject to
final confirmation”, “pending manufacturer confirmation”, “not yet
confirmed”, or “provisional, not a final submittal”. A matching number is
not proof of commitment.

The existing supplier provenance gate now holds documented alternate or
library ratings when their cited line contains one of these explicit
qualifications (including bounded manufacturer, supplier, engineering,
written, or final confirmation/verification variants). Pharos preserves the
exact quotation and page as evidence, removes the candidate numeric value
from the compliance comparison, and asks for a confirmed value. The same
decision prevents a provisional library candidate from becoming supported.
An unrelated purchasing or manufacturing qualifier does not trigger the
gate simply because it contains “subject to” or “pending”.

The regression covers explicit English wording on the cited rating line,
not uncited footnotes, arbitrary prose, verified manufacturers, or a
wider claim of complete extraction coverage.
