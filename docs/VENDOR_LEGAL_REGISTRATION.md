# Binding a legal registration to the cited record

Vendor prequalification screens supplied records; it does not query
registrar systems or independently authenticate issuer, applicable
jurisdiction or effective status. Matching original document bytes does
not establish any of these facts.

The legal criterion accepts one self-contained excerpt beginning with the
registered entity's full name, followed by one explicit `Status: ...`
field, one exact jurisdiction (either bare or `Jurisdiction: ...`), and
one labeled registration identifier (e.g. `Registration No. ...`).
Separate the four fields with middle dots, semicolons, or newlines;
the last three fields can occur in any order. Comparisons are
case-insensitive and normalize whitespace, but do not borrow a status
from another row, equate a longer identifier with its substring, or
interpret a county as a state. The registered name in the excerpt
cannot substitute a different corporate suffix.

Use a narrowly cited line/record when a document contains multiple
entities or statuses. Ambiguous excerpts, unrecognized layouts and
different jurisdiction labels or aliases are held as `needs_data`.
This check does not parse arbitrary registrar layouts, resolve aliases
or subsidiaries, check temporal status histories, or search the
document for contradictory facts outside the selected excerpt. A pass
is a buyer-document pre-screen, not a finding of legal standing.
