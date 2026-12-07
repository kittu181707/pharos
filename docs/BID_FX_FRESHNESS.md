# FX observation freshness and provenance

For bid planning, check the captured feed against the buyer's decision date:

```sh
uv run --locked python -m pharos.bid_fx --xml saved-rates.xml \
  --to USD --from EUR GBP --decision-as-of 2026-03-29 --max-age-days 2
```

The feed supplies one real calendar publication date in YYYY-MM-DD form. If
you provide a decision date, a future observation or a snapshot older than
the permitted number of calendar days is rejected with no JSON observation
output. The bound is inclusive, defaults to seven days with a decision date,
and can be set to zero (same-day only). Without a decision date, capture
records provenance and dates but does not assert freshness. The bid leveler
still validates age, date, currency direction and latest-date agreement when
the data is used; reconcile its policy with the capture policy.

For weekends, holidays, or outages, a permissible prior observation retains
its original date. The tool does not infer a missing day's rate, labor
calendar, time of publication, or when the snapshot became accessible.
The cross-rate divides target units per EUR by source units per EUR; a
forward observation is not treated as its inverse.

Capture via the fixed `--live` endpoint records both the source URL and
SHA-256 of the bytes received. A saved local file records its own byte
digest, not a claim that its bytes are authentic publisher records. Retain
the original XML separately if the hash needs to be replayed. A digest
checks which bytes were used, not who authored them. Fixed-destination
and redirect-rejection behavior were tested using a mocked transport, not
a live network call. This does not establish availability, a guaranteed
current quote, or executable FX pricing.
