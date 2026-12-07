# Synthetic procurement schedule scaling

Run from the repo with the locked environment:

```sh
uv run --locked python -m eval.schedule_scale --lines 500 2000 4000 --repeats 5 --seed 314159
```

The benchmark calls the local network planner's actual `NetworkRequest` and
`assess_network`, which are also used by the CLI and API. One purchase-order
line is a chain of approval, manufacture, shipment and installation.
Synthetic work packages also have site readiness and acceptance gates, plus
shared engineering and turnover milestones. The workload includes varying
durations/releases, a working calendar with holidays, cross-zone crew and
crane capacity, an expedite plan, and a two-case conditional risk analysis
that gives several shipments one linked disruption. Input activities are
shuffled to exercise topological sorting.

An independent reference operates in integer indexes of an explicitly
enumerated workday grid, using the original fixture's known dependency order.
It compares every baseline and alternative activity's start, finish,
duration, latest start and critical flag; checks the exact critical sets,
milestone dates, late days and days recovered; and recomputes resource peak
loads and overload intervals from per-workday demand. It also verifies the
joint scenario finish, criticality and capacity summaries and the resulting
weighted quantiles. Tests intentionally corrupt dates, capacity counts and
the late case weight to check that the reference rejects the errors. A
canonical output checksum is identical across repeats at each size.

## Measured local run

Python 3.12.16, x86-64 Linux cloud sandbox, December 7, 2026. CPU quota and
model were not verified. Values are wall-clock milliseconds (`perf_counter`)
for one in-process planner call including all four scenarios; validation is
separate, and input I/O, oracle work and response serialization are excluded
from both timings. Each row shows all five runs, plus the median and maximum.
The first sample has no warm-up for that size; it is not a server cold start.

| PO lines | Activities | Dependencies | Resource assignments | Validation (ms) | Planner runs (ms) | Median / max (ms) | Canonical result (bytes) |
| ---: | ---: | ---: | ---: | ---: | --- | --- | ---: |
| 500 | 2,028 | 3,013 | 600 | 6.050 | 66.144, 71.690, 88.224, 57.034, 70.105 | 70.105 / 88.224 | 918,910 |
| 2,000 | 8,102 | 12,050 | 2,400 | 31.883 | 426.180, 424.168, 383.542, 379.172, 363.438 | 383.542 / 426.180 | 3,606,365 |
| 4,000 | 16,202 | 24,100 | 4,800 | 69.567 | 1078.911, 1051.085, 1086.089, 1006.539, 1030.025 | 1051.085 / 1086.089 | 7,168,789 |

Baseline overload interval counts were 32, 230, and 255 respectively;
these are distinct resource/time intervals, not delayed jobs. Resource
assessment identifies conflicting demand on unchanged CPM dates; **it does
not level capacity**. Fewer than five thousand lines, one fixed graph family
and seed, and five repeats establish a reproducible smoke-scale result, not
an arbitrary graph complexity bound, p95/p99 estimate, production load or
throughput test, native-project import validation, or planner sign-off.
