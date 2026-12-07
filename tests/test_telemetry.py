import io
import json
from concurrent.futures import ThreadPoolExecutor

from pharos import core
from pharos.llm_extract import HTTPClient
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store
from pharos.telemetry import ToolOutput, measured


def test_all_provider_calls_count_once_in_brief(monkeypatch):
    monkeypatch.setenv("PHAROS_LLM_PROVIDER", "openai")
    monkeypatch.setenv("PHAROS_LLM_MODEL", "fixture")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-test-key")
    calls = []

    def respond(req, **kw):
        calls.append(1)
        body = {"model": "fixture-version-1", "usage": {"prompt_tokens": 3, "completion_tokens": 5, "cost_usd": 0.001},
                "choices": [{"message": {"content": "{}"}}]}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr("urllib.request.urlopen", respond)
    result = core.decide_and_ask(CaseInput(documents=[
        DocumentInput(role=role, name=f"{role}.txt", text="Transformer rated capacity: 2500 kVA. A synthetic development document.")
        for role in ("spec", "original", "alternate")]), Store(":memory:"))
    assert len(calls) == result.meta.model_calls == 3
    assert result.meta.tokens == 24 and result.meta.cost_usd == .003
    assert result.meta.latency_ms > 0 and result.meta.models_used == ["openai/fixture-version-1"]


def test_failed_call_does_not_reuse_previous_usage(monkeypatch):
    replies = iter([io.BytesIO(b'{"usage":{"input_tokens":2,"output_tokens":3},"content":[]}'), None])
    def respond(*a, **kw):
        body = next(replies)
        if body is None:
            raise TimeoutError()
        return body
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture")
    monkeypatch.setattr("urllib.request.urlopen", respond)

    @measured
    def run():
        client = HTTPClient("anthropic", "fixture")
        client.complete("", "")
        try:
            client.complete("", "")
        except TimeoutError:
            pass
        return ToolOutput()

    meta = run().meta
    assert meta.model_calls == 2 and meta.tokens is None and meta.cost_usd is None


def test_concurrent_and_nested_runs_have_isolated_totals():
    from pharos.telemetry import record_provider_usage

    @measured
    def inner(n):
        record_provider_usage("anthropic", str(n), {"input_tokens": n, "cache_read_input_tokens": 3, "output_tokens": 1})
        return ToolOutput()

    @measured
    def outer(n):
        inner(n)
        return ToolOutput()

    with ThreadPoolExecutor(2) as pool:
        a, b = [r.meta for r in pool.map(outer, [2, 9])]
    assert (a.tokens, b.tokens) == (6, 13) and a.model_calls == b.model_calls == 1
    assert a.cost_usd is None and a.models_used != b.models_used
