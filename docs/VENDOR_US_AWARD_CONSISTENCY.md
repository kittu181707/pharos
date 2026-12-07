# U.S. award evidence: conflicting rows and dates

USAspending leads remain publisher-reported historical prime contract
records. They are not verified suppliers and do not establish availability,
capacity, product equivalence, or a supplier address.

Within a single response, Pharos checks requested evidence fields across
rows having the same publisher-generated award ID before it evaluates PSC,
date-window, or place-of-performance eligibility. When those rows disagree,
all considered rows for that ID are withheld instead of picking the first
row or whichever row passes the location filter. Duplicate equivalent award
rows produce at most one lead. An unexpected row beyond the requested limit
cannot create a lead, but can dispute a considered row. Withheld disputed rows
contribute to `withheld_count` with an explanatory limitation; they are not
counted as performance-location mismatches.

A start date must be a valid, exact `YYYY-MM-DD` calendar date, not an ISO
week date or basic form accepted and normalized by the underlying parser.
Consistency checks cover the returned data only, not other API pages or
independent/corroborating sources. Regression tests exercise the actual
provider with local synthetic responses; no live publisher claim or
increase in market coverage was measured.
