import json

import pytest

from pharos.hybrid_eval import evaluate

VALID = "Percent resistance and reactance combined, nominal: five point seven five percent, i.e. 5.75 pct on base."
IRRELEVANT = "Test-bench observation unrelated to transformer ratings: 7.50 percent."
MANIFEST = {
    "provenance": "Synthetic development labels, not a production benchmark.",
    "cases": [
        {"id": "semantic-gap", "field": "impedance_pct", "expected": 5.75,
         "text": "Synthetic development document for a transformer.\n" + VALID},
        {"id": "misleading", "field": "impedance_pct", "expected": None,
         "text": "Synthetic development document for a transformer.\n" + IRRELEVANT},
    ],
}


class FixtureModel:
    last_usage = {"prompt_tokens": 20, "completion_tokens": 10, "cost_usd": 0.0}

    def complete(self, system, user):
        if VALID in user:
            value, unit, quote = 5.75, "%", VALID
        else:
            value, unit, quote = 7.5, "%", IRRELEVANT
        return json.dumps({"impedance_pct": {"value": value, "unit": unit, "page": 1, "quote": quote}})


def test_ablation_keeps_raw_proposals_and_hybrid_leads_separate_from_authority():
    report = evaluate(MANIFEST, FixtureModel())
    arms = report["architectures"]
    assert set(arms) == {"deterministic", "model_only_untrusted", "hybrid"}
    assert arms["model_only_untrusted"]["precision"] == 0.5
    assert arms["hybrid"]["precision"] == arms["hybrid"]["recall"] == 1
    assert arms["hybrid"]["wrong_or_unsupported_authoritative_values"] == 0
    assert arms["hybrid"]["tokens"] == 60 and arms["hybrid"]["model_api_fees_usd"] == 0.0
    hybrid = report["cases_by_architecture"]["hybrid"]
    assert hybrid[0]["candidate"] == 5.75 and hybrid[0]["authoritative_value"] is None
    assert hybrid[1]["candidate"] is None


def test_ablation_can_run_a_deterministic_control_without_provisioning():
    report = evaluate(MANIFEST, None)
    assert list(report["architectures"]) == ["deterministic"]
    assert report["architectures"]["deterministic"]["model_calls"] == 0
    assert report["architectures"]["deterministic"]["precision"] is None


def test_broken_model_remains_visible_as_a_failure_without_approval():
    class Offline:
        def complete(self, system, user):
            raise TimeoutError

    report = evaluate(MANIFEST, Offline())
    arms = report["architectures"]
    assert arms["hybrid"]["provider_or_contract_errors"] == 2
    assert arms["hybrid"]["model_api_fees_usd"] is None
    assert arms["hybrid"]["wrong_abstentions"] == 1


def test_reference_provenance_and_unique_case_ids_are_required():
    with pytest.raises(ValueError, match="provenance"):
        evaluate({"cases": MANIFEST["cases"]}, None)
    with pytest.raises(ValueError, match="case ID"):
        evaluate({**MANIFEST, "cases": MANIFEST["cases"] * 2}, None)
