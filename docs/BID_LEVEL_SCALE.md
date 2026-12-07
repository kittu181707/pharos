# Structured bid-leveling scale check

Run from the repository root:

```sh
uv run --locked python -m eval.bid_level_scale --bids 48 --lines 36 --repeat 25
uv run --locked python -m eval.bid_level_scale --bids 50 --lines 250 --repeat 10
```

The workload deterministically generates distinct synthetic structured offers.
It mixes normal unit extensions, fixed charges with absolute and percentage
volume tiers, and lump-sum rows. Twelve scenarios vary quote scope, currency,
commercial basis, validity, exclusions, conditional price, warranty and
cash-flow terms. The largest run reaches the request schema's 50-bid,
250-requirement limit. No PDFs or live supplier records are used.

An expected-value calculation in integer cents checks comparable set/ranking,
reasonably scoped holds, correct line extension when evaluated, a known injected
tier mismatch, dated payment totals, lifecycle arithmetic, planning-only FX
and a source-linked planning plug that cannot admit a bid to the ranking.
The regression also reverses input order and confirms an injected ranking error
fails the check. An incomplete payment schedule or warranty coverage limitation
is not itself a price-comparison blocker under the current interface: the
former must not produce a payment schedule and the latter must stay visible.
Price comparability is not an executable award or an engineering approval.

## Observed local run

One Linux x86-64 host, Python 3.12.16; wall-clock elapsed per sequential in-process
`level_bids` call on an already validated request, including result construction.
This excludes fixture generation, JSON I/O, request validation, transport,
oracle checking, startup, and extraction. No warm-up calls were discarded.

| Bids × requirements | Runs | Comparable | Held | First | Median | p95 (nearest rank) | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 48 × 36 | 25 | 12 | 36 | 35.177 ms | 18.894 ms | 41.764 ms | 44.566 ms |
| 50 × 250 | 10 | 13 | 37 | 321.575 ms | 343.984 ms | 361.471 ms | 361.471 ms |

Both runs produced zero mismatches against the specified checks. With ten
observations, nearest-rank p95 equals the maximum; these timings are
descriptive, machine-dependent observations, not a production latency target.
They do not establish natural quotation ingestion accuracy, concurrent
throughput, memory ceilings, independent estimator agreement, or exhaustive
coverage of commercial deal structures.
