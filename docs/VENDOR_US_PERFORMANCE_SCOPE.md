# U.S. awards: reported performance is not supplier geography

The [USAspending data guide](https://www.usaspending.gov/federal-spending-guide)
distinguishes where the federally funded work is performed from the award
recipient's address. Pharos treats the award search's performance fields
as publisher-reported historical award metadata, not as a verified
supplier office, local contact, service area, or evidence of current
capacity and inventory.

A state/district filter requires both a supported two-letter subdivision
code and a compatible country code published on that same award record.
For the 50 states and D.C. this means `USA`; for AS, GU, MP, PR and VI the
matching territory country code is also accepted. The recognized subset
uses [USPS subdivision abbreviations](https://pe.usps.com/text/pub28/28apb.htm)
and excludes military mail-only and placeholder codes. A row reporting
`WA` and `AUS` is not evidence of performance in Washington; a row with
`WA` and no usable country code is not a match either. Unfiltered results
can still retain eligible award evidence, with the unresolved U.S.
performance subdivision suppressed and original well-formed publisher
codes separate in provider evidence.

The provider's `withheld_performance_location_count` counts otherwise
eligible considered rows that cannot meet the requested state/territory
filter; it is part of `withheld_count`. It does not measure vendor
rejections, market recall, or supplier coverage. A valid country and
subdivision pair is a source-consistency check, not independent
verification that work actually took place there.

Tests replay synthetic rows using the existing documented publisher
field shape. The old behavior admitted conflicting or missing-country
rows and invalid state filters. No live request, outreach, or new
vendor-data corpus was required for this test.
