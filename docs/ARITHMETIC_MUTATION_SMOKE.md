# Arithmetic mutation smoke

Run `uv run --locked python -m eval.mutation_smoke`. The check first runs
selected lift weight and contract exposure tests against an unmodified
temporary source copy. It then reruns the **same** tests for each individual
source mutation. Mutations never enter the working tree. Missing runners,
collection errors and ambiguous anchors do not count as detected defects.
The report records baseline and mutant source hashes and distinguishes
surviving mutants, test failures and invalid runs.

The local reference run passed 52 baseline tests, then detected all three
selected defects: an elevator check rejecting the exact documented limit,
an elevator check dropping rigging mass, and a weekly penalty ignoring a
flat contractual cap. This is a deliberately small sentinel set, not a
project-wide mutation score or an engineering validation of the formulas.
