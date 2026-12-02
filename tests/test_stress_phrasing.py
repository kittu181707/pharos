"""Metamorphic guard: independent phrasings of the same numbers must not change a verdict.

`eval/stress_submittal.py` re-renders the same requirement and offer with randomly chosen units, qualifiers,
separators and table orders. The expected verdict comes from the canonical numbers, not from Pharos, so a
definite verdict that differs is a real error. Abstaining is allowed here but is counted and kept visible.
"""
from __future__ import annotations

import importlib.util
from collections import Counter
from pathlib import Path

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

ROOT = Path(__file__).resolve().parent.parent
ABSTAIN = {"missing", "unreadable", "conflicting", "needs_review", None}


def _load_stress():
    spec = importlib.util.spec_from_file_location("stress_submittal", ROOT / "eval" / "stress_submittal.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_phrasing_variants_never_flip_a_definite_verdict():
    stress = _load_stress()
    rng = stress.random.Random(11)
    tally = Counter()
    wrong = []
    for case in range(40):
        spec, alt, expected, templates = stress.build(rng)
        docs = [DocumentInput(role="spec", text=spec, name="spec.txt"),
                DocumentInput(role="alternate", text=alt, name="alternate.txt")]
        res = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
        got = {r.field: r.verdict for r in res.requirements}
        for field, want in expected.items():
            value = got.get(field)
            if value == want:
                tally["correct"] += 1
            elif value in ABSTAIN:
                tally["abstain"] += 1
            else:
                tally["wrong"] += 1
                wrong.append((case, field, want, value, templates[field]))
    assert tally["wrong"] == 0, f"verdict flipped by wording alone: {wrong[:3]}"
    assert tally["abstain"] == 0, f"unexpected abstention on a fully stated document (see eval/stress_submittal.py): {tally}"
