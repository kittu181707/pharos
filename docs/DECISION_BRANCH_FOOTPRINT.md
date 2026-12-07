# Conditional-edge test footprint

Run with the locked CPython 3.12 development environment:

```sh
uv run --locked python -m eval.decision_branch_footprint --unseen-limit 10
```

The audit runs six named existing test modules, statically enumerates
conditional jump/fall-through edges in four decision modules, and observes
actual transitions with CPython's monitoring API. It emits the source
hash, observed/possible edge counts, and source lines with the most
unobserved counted edges. Unexpected test failures or mismatched decision
bytecode invalidate the report rather than generating a reassuring score.

In one local reference run, all 82 selected tests passed. The report
observed 139/250 counted edges in comparison, 838/1,226 in recovery
decisions, 42/52 in exposure, and 333/558 in vendor analysis. This names
areas to test next; it does not establish correctness of observed branches.
Python version, source revision, runtime configuration and test selection
matter. Loops, exception edges, subprocess work and other modules are
outside this slice, as are semantic labels and requirement completeness.
