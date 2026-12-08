import json
from unittest.mock import patch

import pytest

from pharos.hybrid_eval import _timings, evaluate

LINE = "Percent resistance and reactance combined, nominal: five point seven five percent, i.e. 5.75 pct on base."
CASE = {"id": "semantic-gap", "field": "impedance_pct", "expected": 5.75,
        "text": "Synthetic development document for a transformer.\n" + LINE}
MANIFEST = {"provenance": "Synthetic development labels; fixture model is not real inference.",
            "cases": [CASE, {**CASE, "id": "duplicate-text-distinct-case"}]}


class FixtureClient:
    review_cache_namespace = "fixture:stage-instrumentation"
    last_usage = {"prompt_tokens": 20, "completion_tokens": 10, "cost_usd": 0.0}

    def complete(self, system, user):
        return json.dumps({"impedance_pct": {"value": 5.75, "unit": "%", "page": 1, "quote": LINE}})


def test_inference_and_cache_measurements_are_separate():
    client = FixtureClient()
    with patch.object(client, "complete", wraps=client.complete) as invoke:
        result = evaluate(MANIFEST, client, cache_replays=2)
    assert invoke.call_count == 4  # two raw proposals, two cold hybrid calls, no replay inference
    assert result["review_cache_profile"]["hits"]["cases"] == 4
    assert result["review_cache_profile"]["hits"]["model_calls"] == 0
    assert result["review_cache_profile"]["misses_or_not_routed"]["cases"] == 0
    hybrid = result["architectures"]["hybrid"]
    assert hybrid["model_calls"] == 2
    assert (hybrid["prompt_tokens"], hybrid["completion_tokens"], hybrid["tokens"]) == (40, 20, 60)
    assert hybrid["reported_tokens_per_client_round_trip_second"] > 0
    assert hybrid["stages"]["model_client_round_trip"]["wall_ms"]["n"] == 2
    assert hybrid["stages"]["hybrid_routing_and_review_excluding_provider"]["wall_ms"]["n"] == 2
    assert result["input_parsing"]["wall_ms"]["n"] == 2
    assert result["architectures"]["deterministic"]["client_process_cpu"]["n"] == 2
    for row in result["review_cache_profile"]["replays"]:
        assert row["candidate"] == 5.75 and row["authoritative_value"] is None
        assert row["stages"]["model_client_round_trip"] is None


def test_failed_inference_does_not_reuse_tokens_from_prior_request():
    class Offline(FixtureClient):
        def complete(self, system, user):
            raise TimeoutError

    result = evaluate(MANIFEST, Offline(), cache_replays=1)
    hybrid = result["architectures"]["hybrid"]
    assert hybrid["provider_or_contract_errors"] == 2
    for key in ("tokens", "prompt_tokens", "completion_tokens", "model_api_fees_usd",
                "reported_tokens_per_client_round_trip_second"):
        assert hybrid[key] is None
    assert result["review_cache_profile"]["hits"]["cases"] == 0
    assert result["review_cache_profile"]["misses_or_not_routed"]["model_calls"] == 2


def test_no_default_cache_and_no_model_cost_samples():
    assert evaluate(MANIFEST, FixtureClient())["review_cache_profile"] is None
    result = evaluate(MANIFEST, None)
    deterministic = result["architectures"]["deterministic"]
    assert deterministic["tokens"] == 0 and deterministic["model_api_fees_usd"] == 0
    assert deterministic["stages"]["model_client_round_trip"]["wall_ms"]["median_ms"] is None
    with pytest.raises(ValueError, match="fingerprint"):
        evaluate(MANIFEST, None, cache_replays=1)
    with pytest.raises(ValueError, match="0–4"):
        evaluate(MANIFEST, FixtureClient(), cache_replays=5)


def test_quantiles_disclose_sample_size_and_suppress_spurious_tails():
    assert _timings([]) == {"n": 0, "median_ms": None, "p95_ms": None, "p99_ms": None, "total_ms": 0}
    assert _timings(range(19))["p95_ms"] is None
    assert _timings(range(1, 21))["p95_ms"] == 19
    assert _timings(range(1, 100))["p99_ms"] is None
    assert _timings(range(1, 101))["p99_ms"] == 99
