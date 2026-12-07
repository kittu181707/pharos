# Buyer-registry candidate ranking

A candidate must still pass the requested category, capability, certification,
location and freshness gates. If eligible positive claims compete, Pharos
chooses one with its own source URL and retrieval date over a registry
fallback, then the newest within that tier. A conflicting applicable claim
still blocks a match. Citation granularity is not independent verification:
these URLs, dates and assertions were supplied by the caller.

The explainable shortlist-ordering heuristic is
`0.75 + 0.15 × freshness + 0.10 × direct_citation_fraction`, rounded to
six places. Freshness is `365 / (365 + age_days)` using the oldest relied-on
citation date (including the registry row) and the request's `as_of` or
latest registry date. The citation fraction counts supported required
capability and certification matches with both a claim-level source and a
claim-level date. It is unavailable when no such requirements were requested
and does not add to the score then. Geography remains a buyer-registry
location label, not independently sourced shipping distance, service area,
or proof that a delivery route is viable.

`ranking_evidence` lists the inputs and `tied_candidate_count` shows ties
across all matching rows before display truncation. Retrieval date and name
provide a display order within a score tie, not additional preference
evidence. A higher score is not a verified recommendation or the probability
of safe delivery. Capacity, stock, price, lead time, beneficial ownership,
current certification and legal/financial/safety risk require separate
verification. Historical public awards do not change this score.
