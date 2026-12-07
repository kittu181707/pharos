# UK public award scope joins

Find a Tender results cannot attribute the whole tender's subject to a
supplier when the supplier's award scope is ambiguous. Pharos requires a
list of valid, unique tender lot identifiers and valid, unique
`relatedLots` references for each selected active award. All explicit
references must resolve. It will not replace malformed values with an
empty list, drop dangling references from a partial join, guess missing
lot IDs, or choose the last row when an identifier is repeated.

A title fallback is limited to a notice with exactly one declared award
(including inactive and pending award records when counting), and then
only if there are no declared lots and no explicit links, or one
unambiguously referenced lot has no title. A malformed lot title is not
an untitled placeholder. Resolved multi-lot awards retain exact linked
IDs and quote only lot titles matching the requested category.

`find_uk_award_leads` reports `withheld_scope_award_count` for active awards
in considered notices where a scope join could not be resolved. These
holds are uncertainty, not a supplier rejection or proof that no supplier
is active. The bounded query does not establish current capacity,
authorisation, or comprehensive market coverage.

Tests use synthetic records shaped like the existing publisher fixtures.
The failure cases were reproduced locally before the guard was changed;
no new publisher request or live sourcing benchmark was performed for
this patch.
