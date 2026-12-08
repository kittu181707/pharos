"""Smoke the complete MCP tool inventory on the offline sample path."""

import asyncio

import pytest

from eval.tool_latency_benchmark import measure, offline_run, registered_cases, sample_payloads

PAYLOADS = sample_payloads()


@pytest.fixture(scope="module")
def cases():
    return asyncio.run(registered_cases(PAYLOADS))


@pytest.mark.parametrize("tool", sorted(PAYLOADS))
def test_tool_latency_and_model_usage(cases, tool):
    async def run():
        with offline_run() as guard:
            return await measure(cases[tool], guard)

    observation = asyncio.run(run())
    assert observation.error is None, observation.error
    assert observation.output_bytes > 0
    assert observation.latency_ms < 5_000, f"{tool} took {observation.latency_ms:.1f} ms"
    assert observation.model_calls == 0
    assert observation.model_api_cost_usd == 0.0
    assert observation.network_attempts == 0
