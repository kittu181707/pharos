# Recovery quote scope evaluation

We froze the scope-aware implementation at `7de019f` and scored it against the previous public release `f1e9f67`. Both received the same 160 generated case inputs and reference decisions, with the same SHA-256 fingerprint. A match requires the exact supplier offer, total recovery premium and buyer action. Inputs use a synthetic two-line handoff with the transformer substitution held fixed while offer prices, dates and ordering vary.

| Cohort | Previous release | Scope-aware release |
| --- | ---: | ---: |
| Freight add-on reverses price order | 0 / 20 | 20 / 20 |
| Silent scope item | 0 / 20 | 20 / 20 |
| Qualified scope item | 0 / 20 | 20 / 20 |
| Add-on misses required date | 0 / 20 | 20 / 20 |
| Add-on uses different currency | 0 / 20 | 20 / 20 |
| Only an incomplete offer is available | 0 / 20 | 20 / 20 |
| Sourced zero-cost add-on | 20 / 20 | 20 / 20 |
| Factory offer has expired | 20 / 20 | 20 / 20 |
| **Exact matches** | **40 / 160** | **160 / 160** |

The previous release ranked the quoted premium without testing scope coverage. The new release checks required items before using a comparable total. A second seed matched **800 / 800** variants of the same cohorts. The paired run reported **16.7 ms median tool wall time** for the new release and zero model calls or fees on this workload. [Previous results](../eval/results/recovery-scope-before.json) · [New results](../eval/results/recovery-scope-after.json) · [Stress results](../eval/results/recovery-scope-stress.json)

The cases are team-authored synthetic exercises over structured scope and prices. The cohorts deliberately target the behavior added in this release. They do not establish extraction accuracy from raw vendor PDFs, performance across unrelated packages, practitioner agreement, or a head-to-head ranking against another entrant. The earlier document evaluation remains separate. [Document evaluation](BLIND_EVAL.md)

From the repository root:

```sh
uv run --locked python eval/recovery_scope_check.py
uv run --locked python eval/recovery_scope_check.py --seed 32771 --per-cohort 100
uv run --locked python examples/mcp_client_demo.py samples/buyer/scope-tradeoff 4
```

To reproduce the previous score, run this release's evaluation script from a checkout of `f1e9f6736a1e38f905670ca2486510e13cc5af84` with `--record-only`. The working directory must be that baseline checkout so its installed Pharos code and sample inputs are used.
