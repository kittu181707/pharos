# Catalogue observation freshness

Discovery preserves what the manufacturer page said under
`manufacturer_observation`, along with the original source URL, hash and
UTC retrieval timestamp. Top-level availability, price and lifecycle
fields describe listing claims still inside the review window; they do not
verify warehouse stock, a factory delivery slot, a binding offer or current
manufacturer support. The two verification fields in `claim_freshness`
remain `not_verified` even while a listing claim is within its window.

A timestamp must include a UTC offset. The default maximum observation age
is 24 hours; the clock expires **at** the exact cutoff. A timestamp missing
its offset or later than the review time cannot support a current claim.
With supported Schneider Offer metadata, `validThrough` also cuts off its
availability, price and any lifecycle inferred from Offer availability;
`priceValidUntil` can cut off price earlier without changing other claims.
Date-only deadlines use midnight UTC on the named date as a conservative
review policy, not the seller's time zone. Malformed explicit deadlines
suppress the affected claim. On expiry the current values become unknown
(no price), while the historical observation remains reviewable.

For a previously saved catalogue report, run an offline review before using
it in a decision:

```sh
uv run --locked python -m pharos.public_catalog --review-report catalogue.json \
  --max-claim-age-hours 6 --output catalogue-reviewed.json
```

The offline command never re-fetches a page, reissues its retrieval time,
validates report authorship, or reopens a previously shorter review window.
Use a fresh manufacturer lookup and obtain a supplier confirmation when
current procurement terms matter.

A December 7, 2026 UTC CLI smoke retrieved Rockwell model
[25B-D024N104](https://configurator.rockwellautomation.com/api/Product/25B-D024N104/cutsheet)
at approximately 13:27 UTC. The record was inside its retrieval window,
while availability, price and lifecycle remained not stated. Exact public
source SHA-256: `fcbf81b6f1fa60c72bc7241f6159bf483d285912e86b75d581ad487fe9830841`.
The expiry boundary, expired prices, malformed times and historical
observation replay are tested with controlled snapshots.
