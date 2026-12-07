"""Regression guard: every blind scenario that passes today keeps passing. See docs/EVALUATION.md."""
from pharos.blind_eval import BLIND, run

KNOWN_FAILING = {"eskerhal-04", "fenwick-01", "fenwick-03", "kestrel-01", "kestrel-03", "kestrel-04"}


def test_no_regression_on_blind_set():
    if not BLIND.exists():
        return
    res = run("regression")
    failing = {r["id"] for r in res["scenarios"] if not r["scenario_ok"]}
    assert failing <= KNOWN_FAILING, sorted(failing - KNOWN_FAILING)
    assert res["totals"]["items_ok"] >= 127
