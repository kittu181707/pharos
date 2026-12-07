from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest


def score(report, reference):
    path = Path(__file__).resolve().parents[1] / "eval" / "catalogue_coverage.py"
    spec = spec_from_file_location("pharos_catalogue_coverage", path)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.score(report, reference)


SCOPE = {"publisher": "Manufacturer", "market": "US", "category": "transformer"}
REFERENCE = {**SCOPE, "provenance": "Mock independently enumerated roster", "models": ["A", "B", "C"]}


def test_precision_recall_include_misses_and_out_of_reference_models():
    report = {**SCOPE, "products": [{"model": n} for n in ["a", "B", "D", "D"]],
              "pages_attempted": 5, "skipped": [{"reason": "timeout"}]}
    result = score(report, REFERENCE)
    assert result["recall_against_reference"] == result["precision_against_reference"] == 2 / 3
    assert result["out_of_reference"] == ["d"] and result["missed_reference"] == ["c"]
    assert result["duplicate_results"] == result["skipped_pages"] == 1


def test_no_results_do_not_get_perfect_precision_or_recall():
    report = {**SCOPE, "products": [], "pages_attempted": 0, "skipped": []}
    result = score(report, REFERENCE)
    assert result["precision_against_reference"] is None
    assert result["recall_against_reference"] == 0
    with pytest.raises(ValueError, match="scope|must match"):
        score({**report, "market": "CA"}, REFERENCE)
