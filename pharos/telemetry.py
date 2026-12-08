"""Request-local measurements. Persisted decisions and nested calculations are not new runs."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from math import isfinite
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, Field

from .review import ReviewEnvelope


class RunMeta(BaseModel):
    latency_ms: float = 0.0
    models_used: list[str] = Field(default_factory=list)
    model_calls: int = 0
    guardrail_log: dict[str, int] = Field(default_factory=dict)
    tokens: int | None = 0
    cost_usd: float | None = 0.0  # model API fees only; unknown if any call lacks a reported fee


class ToolOutput(ReviewEnvelope):
    meta: RunMeta | None = None  # absent on historical records
    confidence_semantics: Literal["evidence_heuristic"] = Field(
        default="evidence_heuristic",
        description="If a confidence score is present, it summarizes evidence, not the likelihood of a correct decision.",
    )
    decision_confidence: None = Field(
        default=None,
        description="Decision reliability has not been calibrated against independent outcomes.",
    )


class ReviewedOutput(ToolOutput):
    """Common evidence and handoff block for tools whose result is not a bare number."""

    confidence: float = Field(
        default=0.0, ge=0, le=1,
        description="Completeness of the supplied evidence for this calculation, not a probability of a business outcome.",
    )
    confidence_basis: str = "No evidence was evaluated."
    needs_human: list[str] = Field(
        default_factory=list,
        description="Items a named human must resolve before relying on this output.",
    )
    limitations: list[str] = Field(
        default_factory=list,
        description="What this output does not assess.",
    )


_run: ContextVar[RunMeta | None] = ContextVar("pharos_run", default=None)


@contextmanager
def measurement():
    """Allow a caller to finalize telemetry before saving its response atomically."""
    if _run.get() is not None:
        yield lambda result: result
        return
    meta = RunMeta()
    token = _run.set(meta)
    started = perf_counter()

    def finish(result):
        meta.latency_ms = round(1000 * (perf_counter() - started), 3)
        result.meta = meta
        return result

    try:
        yield finish
    finally:
        _run.reset(token)


def measured(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        with measurement() as finish:
            return finish(fn(*args, **kwargs))

    return call


def record_provider_usage(provider: str, model: str, usage: dict) -> None:
    meta = _run.get()
    if meta is None:
        return
    meta.model_calls += 1
    name = f"{provider}/{model}"
    if name not in meta.models_used:
        meta.models_used.append(name)
    counts = [usage.get("total_tokens")]
    if provider == "anthropic":
        counts = [usage.get("input_tokens"), usage.get("output_tokens"),
                  usage.get("cache_creation_input_tokens", 0), usage.get("cache_read_input_tokens", 0)]
    elif counts[0] is None:
        counts = [usage.get("prompt_tokens"), usage.get("completion_tokens")]
    if meta.tokens is not None and all(type(n) is int and n >= 0 for n in counts):
        meta.tokens += sum(counts)
    else:
        meta.tokens = None
    fee = usage.get("cost_usd")
    if meta.cost_usd is not None and type(fee) in (int, float) and isfinite(fee) and fee >= 0:
        meta.cost_usd += fee
    else:
        meta.cost_usd = None



def record_guardrail(event: str) -> None:
    meta = _run.get()
    if meta is not None:
        meta.guardrail_log[event] = meta.guardrail_log.get(event, 0) + 1
