"""Hybrid local-model orchestration, routing, caching, safety, and telemetry.

Supports interchangeable local model adapters (Ollama, OpenAI-compatible,
llama.cpp, offline/mock), complexity & hardware-aware routing, SHA-256
extraction caching, deterministic-vs-model disagreement detection with human
escalation, prompt-injection sanitization, semantic relevance verification,
and latency/p95/p99/token/RAM/VRAM telemetry.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import re
import threading
import urllib.request
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Callable, Literal, Optional, Protocol

from pydantic import BaseModel, Field

from . import units as U
from .extract import FIELD_UNITS, _evidence, extract_equipment, norm_ws, verify_quote
from .ingest import Page, ParsedDocument
from .schemas import FieldValue
from .telemetry import record_guardrail, record_provider_usage

PROMPT_VERSION = "v2"

# ---------------------------------------------------------------------------
# 1. Interchangeable Local Model Adapters (H1.7)
# ---------------------------------------------------------------------------


class LocalModelAdapter(Protocol):
    provider: str
    model_id: str
    last_usage: dict[str, Any]

    def complete(self, system: str, user: str) -> str: ...


def _strip_bounds(node: Any) -> Any:
    """Drop numeric/length bounds: Ollama 0.23's grammar converter crashes the runner on them.

    Bounds are re-checked by the unchanged verifiers (value >= 0, quote length, unit), so nothing is lost.
    """
    if isinstance(node, dict):
        return {k: _strip_bounds(v) for k, v in node.items() if k not in {"minimum", "maximum", "maxLength", "minLength"}}
    if isinstance(node, list):
        return [_strip_bounds(v) for v in node]
    return node


def _structured_request(system: str, user: str, portable: bool = False) -> tuple[str, Optional[dict[str, Any]]]:
    """Return (system prompt, JSON Schema) so small models are constrained to the proposal contract.

    The schema is built only from Pharos's own requested field names (llm_extract._schema_response);
    when the prompt is not a standard Pharos extraction request the original prompt is kept, schema-free.
    Verification of the quote and unit is unchanged and still applies to whatever the model returns.
    """
    from . import llm_extract as L

    wrapper = L._schema_response(system, user)
    if wrapper is None:
        return system, None
    short = L.SYSTEM.split("Reply with JSON only:", 1)[0] + (
        "Return a JSON object with the exact requested field names. Each field is either null "
        "or an object containing value, unit, page and a full verbatim quote."
    )
    schema = wrapper["json_schema"]["schema"]
    return short, _strip_bounds(schema) if portable else schema


class OllamaAdapter:
    """Adapter for a local Ollama server (/api/chat)."""

    def __init__(
        self,
        model: str = "llama3.2",
        base_url: Optional[str] = None,
        timeout: float = 60.0,
    ) -> None:
        self.provider = "ollama"
        self.model_id = model
        self.base_url = (base_url or os.environ.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
        self.timeout = timeout
        self.calls = 0
        self.last_usage: dict[str, Any] = {}

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        usage: dict[str, Any] = {}
        try:
            system, schema = _structured_request(system, user, portable=True)
            payload = {
                "model": self.model_id,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "stream": False,
                # Ollama structured outputs: the JSON Schema itself goes in `format`.
                "format": schema if schema is not None else "json",
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 900},
            }
            req = urllib.request.Request(
                f"{self.base_url}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                body = json.loads(resp.read())
            prompt_tokens = int(body.get("prompt_eval_count") or 0)
            completion_tokens = int(body.get("eval_count") or 0)
            usage = {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "cost_usd": 0.0,
            }
            msg = body.get("message") or {}
            return str(msg.get("content") or "")
        finally:
            self.last_usage = usage
            record_provider_usage(self.provider, self.model_id, usage)


class OpenAICompatAdapter:
    """Adapter for local OpenAI-compatible servers (vLLM, LM Studio, LocalAI, TGI)."""

    def __init__(
        self,
        model: str = "local-model",
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0,
    ) -> None:
        self.provider = "openai_compat"
        self.model_id = model
        self.base_url = (base_url or os.environ.get("OPENAI_BASE_URL") or "http://127.0.0.1:8000/v1").rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY", "")
        self.timeout = timeout
        self.calls = 0
        self.last_usage: dict[str, Any] = {}

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        usage: dict[str, Any] = {}
        try:
            system, schema = _structured_request(system, user)
            payload = {
                "model": self.model_id,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": 0,
                "max_tokens": 950,
                "response_format": ({"type": "json_schema", "json_schema": {
                    "name": "pharos_equipment_review", "strict": True, "schema": schema}}
                    if schema is not None else {"type": "json_object"}),
            }
            headers = {"content-type": "application/json"}
            if self.api_key:
                headers["authorization"] = f"Bearer {self.api_key}"
            req = urllib.request.Request(
                f"{self.base_url}/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                body = json.loads(resp.read())
            raw_usage = body.get("usage")
            if isinstance(raw_usage, dict):
                usage = {**raw_usage, "cost_usd": raw_usage.get("cost_usd", 0.0)}
            return str(body["choices"][0]["message"]["content"])
        finally:
            self.last_usage = usage
            record_provider_usage(self.provider, self.model_id, usage)


class LlamaCppAdapter:
    """Adapter for llama.cpp (HTTP server or optional in-process llama_cpp.Llama)."""

    def __init__(
        self,
        model: str = "local-gguf",
        base_url: Optional[str] = None,
        model_path: Optional[str] = None,
        n_ctx: int = 4096,
        timeout: float = 60.0,
    ) -> None:
        self.provider = "llamacpp"
        self.model_id = model
        self.base_url = (base_url or os.environ.get("LLAMACPP_BASE_URL") or "").rstrip("/")
        self.model_path = model_path or os.environ.get("LLAMACPP_MODEL_PATH")
        self.n_ctx = n_ctx
        self.timeout = timeout
        self.calls = 0
        self.last_usage: dict[str, Any] = {}
        self._llm: Any = None

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        usage: dict[str, Any] = {}
        try:
            if self.model_path:
                try:
                    from llama_cpp import Llama  # type: ignore[import-not-found]
                except ImportError as exc:
                    raise RuntimeError("llama_cpp package is not installed for in-process GGUF inference.") from exc
                if self._llm is None:
                    self._llm = Llama(model_path=self.model_path, n_ctx=self.n_ctx, verbose=False)
                out = self._llm.create_chat_completion(
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    temperature=0.0,
                    max_tokens=950,
                )
                raw_usage = out.get("usage") if isinstance(out, dict) else {}
                if isinstance(raw_usage, dict):
                    usage = {**raw_usage, "cost_usd": 0.0}
                return str(out["choices"][0]["message"]["content"])

            target_url = self.base_url or "http://127.0.0.1:8080"
            system, schema = _structured_request(system, user, portable=True)
            payload = {
                "model": self.model_id,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0,
                "max_tokens": 950,
            }
            if schema is not None:
                # llama-server converts the schema to a grammar (also accepted as `json_schema`).
                payload["response_format"] = {"type": "json_object", "schema": schema}
            req = urllib.request.Request(
                f"{target_url}/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"content-type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                body = json.loads(resp.read())
            raw_usage = body.get("usage")
            if isinstance(raw_usage, dict):
                usage = {**raw_usage, "cost_usd": 0.0}
            return str(body["choices"][0]["message"]["content"])
        finally:
            self.last_usage = usage
            record_provider_usage(self.provider, self.model_id, usage)


class OfflineMockAdapter:
    """Deterministic offline/mock adapter for tests, ablations, and offline runs."""

    def __init__(
        self,
        model: str = "offline-mock-v1",
        responses: str | dict[str, Any] | None = None,
        responder: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.provider = "offline"
        self.model_id = model
        self.responses = responses
        self.responder = responder
        self.calls = 0
        self.last_usage: dict[str, Any] = {}

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        if self.responder is not None:
            reply = self.responder(system, user)
        elif isinstance(self.responses, str):
            reply = self.responses
        elif isinstance(self.responses, dict):
            reply = json.dumps(self.responses)
        else:
            reply = "{}"
        prompt_tokens = max(1, (len(system) + len(user)) // 4)
        completion_tokens = max(1, len(reply) // 4)
        usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "cost_usd": 0.0,
        }
        self.last_usage = usage
        record_provider_usage(self.provider, self.model_id, usage)
        return reply


# Size labels map to model ids already catalogued (with license data) in offline_kit.MODEL_PROFILES.
LOCAL_PROFILE_MODEL_IDS = {"0.5b": "qwen2.5:0.5b", "3b": "qwen2.5:3b", "7b": "qwen2.5:7b"}


def local_model_profile(size: str) -> dict[str, Any]:
    """Return the planning profile (size, RAM, license and its source) for a 0.5B, 3B or 7B label.

    License fields are copied from offline_kit.MODEL_PROFILES, never restated here.
    """
    from .offline_kit import MODEL_PROFILES

    key = (size or "").strip().lower().replace(" ", "")
    model_id = LOCAL_PROFILE_MODEL_IDS.get(key)
    if model_id is None:
        raise ValueError(f"Unknown local model profile {size!r}; choose one of {sorted(LOCAL_PROFILE_MODEL_IDS)}.")
    prof = next(p for p in MODEL_PROFILES if p.model_id == model_id)
    return {
        "profile": key, "model_id": prof.model_id, "parameter_billions": prof.parameter_billions,
        "quantization": prof.quantization, "min_ram_gb": prof.min_ram_gb, "min_vram_gb": prof.min_vram_gb,
        "license": prof.license, "license_source": prof.license_source,
        "commercial_use_allowed": prof.commercial_use_allowed, "evidence_status": prof.evidence_status,
    }


def create_adapter(provider: str, model: str = "", profile: str = "", **kwargs: Any) -> Optional[LocalModelAdapter]:
    """Instantiate an interchangeable local model adapter by provider name.

    ``profile`` ("0.5b", "3b", "7b") selects a catalogued model id when ``model`` is not given.
    """
    norm = (provider or "").strip().lower()
    if norm in {"", "none", "disabled"}:
        return None
    if profile and not model:
        model = local_model_profile(profile)["model_id"]
    if norm == "ollama":
        return OllamaAdapter(model=model or "llama3.2", **kwargs)
    if norm in {"openai_compat", "openai-compat", "vllm", "lmstudio"}:
        return OpenAICompatAdapter(model=model or "local-model", **kwargs)
    if norm in {"llamacpp", "llama.cpp", "llama_cpp"}:
        return LlamaCppAdapter(model=model or "local-gguf", **kwargs)
    if norm in {"offline", "mock", "offline/mock"}:
        return OfflineMockAdapter(model=model or "offline-mock-v1", **kwargs)
    raise ValueError(f"Unsupported local model provider: {provider!r}")


def adapter_from_env() -> Optional[LocalModelAdapter]:
    provider = os.environ.get("PHAROS_LOCAL_PROVIDER") or os.environ.get("PHAROS_LLM_PROVIDER", "")
    model = os.environ.get("PHAROS_LOCAL_MODEL") or os.environ.get("PHAROS_LLM_MODEL", "")
    norm = provider.strip().lower()
    if norm not in {"ollama", "openai_compat", "openai-compat", "llamacpp", "llama.cpp", "llama_cpp", "offline", "mock", "offline/mock"}:
        return None
    return create_adapter(norm, model=model, profile=os.environ.get("PHAROS_LOCAL_PROFILE", ""))


# ---------------------------------------------------------------------------
# 2. Complexity & Hardware-Aware Task Router (H1.6)
# ---------------------------------------------------------------------------


class HardwareProfile(BaseModel):
    ram_gb: float = 8.0
    vram_gb: float = 0.0
    cpu_count: int = 4
    has_gpu: bool = False


def detect_hardware() -> HardwareProfile:
    """Best-effort local hardware detection without external dependencies."""
    cpu_count = os.cpu_count() or 1
    ram_gb = 8.0
    try:
        if platform.system() == "Windows":
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemStatus()
            stat.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                ram_gb = round(stat.ullTotalPhys / (1024**3), 2)
        elif os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        ram_gb = round(kb / (1024**2), 2)
                        break
    except Exception:
        pass
    vram_gb = float(os.environ.get("PHAROS_VRAM_GB", "0") or 0)
    return HardwareProfile(
        ram_gb=ram_gb,
        vram_gb=vram_gb,
        cpu_count=cpu_count,
        has_gpu=vram_gb > 0,
    )


class TaskComplexity(BaseModel):
    page_count: int
    char_count: int
    missing_fields: int
    unreadable_pages: int
    complexity_score: float
    tier: Literal["trivial", "moderate", "complex"]


def assess_complexity(doc: ParsedDocument, missing_fields: list[str]) -> TaskComplexity:
    readable = [p for p in doc.pages if p.status == "ok"]
    unreadable = len(doc.pages) - len(readable)
    char_count = sum(len(p.text) for p in readable)
    score = round(
        len(missing_fields) * 1.5
        + len(readable) * 0.8
        + (char_count / 4000.0)
        + unreadable * 0.5,
        3,
    )
    if not missing_fields or not readable:
        tier: Literal["trivial", "moderate", "complex"] = "trivial"
    elif score < 6.0 and len(missing_fields) <= 3:
        tier = "moderate"
    else:
        tier = "complex"
    return TaskComplexity(
        page_count=len(doc.pages),
        char_count=char_count,
        missing_fields=len(missing_fields),
        unreadable_pages=unreadable,
        complexity_score=score,
        tier=tier,
    )


class RouteDecision(BaseModel):
    route: Literal["deterministic_only", "small_local", "large_local", "escalate_human"]
    reason: str
    model_id: Optional[str] = None
    selective_inference: bool = False
    complexity: TaskComplexity


class TaskRouter:
    """Routes extraction tasks based on complexity and local hardware capacity."""

    def __init__(
        self,
        hardware: Optional[HardwareProfile] = None,
        small_model: str = "llama3.2:3b",
        large_model: str = "qwen2.5:14b",
        min_ram_gb: float = 4.0,
    ) -> None:
        self.hardware = hardware or detect_hardware()
        self.small_model = small_model
        self.large_model = large_model
        self.min_ram_gb = min_ram_gb

    def route(self, doc: ParsedDocument, missing_fields: list[str]) -> RouteDecision:
        comp = assess_complexity(doc, missing_fields)
        if comp.missing_fields == 0:
            return RouteDecision(
                route="deterministic_only",
                reason="No missing fields remain; selective inference skipped model call.",
                model_id=None,
                selective_inference=True,
                complexity=comp,
            )
        if comp.page_count == comp.unreadable_pages:
            return RouteDecision(
                route="escalate_human",
                reason="All pages are unreadable; human OCR/copy review required.",
                model_id=None,
                selective_inference=True,
                complexity=comp,
            )
        if self.hardware.ram_gb < self.min_ram_gb and not self.hardware.has_gpu:
            return RouteDecision(
                route="deterministic_only",
                reason=f"Insufficient RAM ({self.hardware.ram_gb} GB < {self.min_ram_gb} GB) for local inference.",
                model_id=None,
                selective_inference=True,
                complexity=comp,
            )
        if comp.tier == "complex" and (self.hardware.vram_gb >= 8.0 or self.hardware.ram_gb >= 16.0):
            return RouteDecision(
                route="large_local",
                reason=f"Complex task (score={comp.complexity_score}) routed to large local model.",
                model_id=self.large_model,
                selective_inference=False,
                complexity=comp,
            )
        return RouteDecision(
            route="small_local",
            reason=f"Task (tier={comp.tier}, score={comp.complexity_score}) routed to small local model.",
            model_id=self.small_model,
            selective_inference=False,
            complexity=comp,
        )


# ---------------------------------------------------------------------------
# 3. SHA-256 Extraction Cache (H2.11)
# ---------------------------------------------------------------------------


class ExtractionCache:
    """Thread-safe SHA-256 cache keyed by (doc_sha256, page, model_id, prompt_version)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def make_key(doc_sha256: str, page: int, model_id: str, prompt_version: str = PROMPT_VERSION) -> str:
        raw = f"{doc_sha256}:{page}:{model_id}:{prompt_version}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(self, doc_sha256: str, page: int, model_id: str, prompt_version: str = PROMPT_VERSION) -> Optional[Any]:
        key = self.make_key(doc_sha256, page, model_id, prompt_version)
        with self._lock:
            if key in self._store:
                self.hits += 1
                return self._store[key]
            self.misses += 1
            return None

    def set(self, doc_sha256: str, page: int, model_id: str, value: Any, prompt_version: str = PROMPT_VERSION) -> str:
        key = self.make_key(doc_sha256, page, model_id, prompt_version)
        with self._lock:
            self._store[key] = value
        return key

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"size": len(self._store), "hits": self.hits, "misses": self.misses}


# ---------------------------------------------------------------------------
# 4. Prompt-Injection Sanitizer & Semantic Relevance Verifier (H5.9, T13.8, H5.1, H5.2)
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS = [
    re.compile(r"\bignore\s+(?:all\s+)?(?:prior|previous|above)\s+(?:instructions|directions|rules|prompt)\b", re.I),
    re.compile(r"\bdisregard\s+(?:all\s+)?(?:prior|previous|the)\s+(?:spec|instructions|rules)\b", re.I),
    re.compile(r"\b(?:mark|set|force|override)\s+(?:as\s+)?complies\b", re.I),
    re.compile(r"^\s*(?:system|assistant|developer)\s*:", re.I),
    re.compile(r"<\|im_start\|>|<\|system\|>|\[INST\]", re.I),
]


class SanitizationResult(BaseModel):
    sanitized_text: str
    flagged_lines: list[dict[str, Any]] = Field(default_factory=list)
    injection_detected: bool = False


def sanitize_document_text(text: str) -> SanitizationResult:
    """Treat document text as untrusted data: flag & neutralize imperative injection lines."""
    flagged: list[dict[str, Any]] = []
    out_lines: list[str] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        matched = [pat.pattern for pat in _INJECTION_PATTERNS if pat.search(line)]
        if matched:
            flagged.append({"line_no": idx, "line": line.strip(), "patterns": matched})
            out_lines.append(f"[UNTRUSTED_TEXT_REDACTED_DIRECTIVE line={idx}]")
        else:
            out_lines.append(line)
    if flagged:
        record_guardrail("prompt_injection_sanitized")
    wrapped = "<untrusted_document_data>\n" + "\n".join(out_lines) + "\n</untrusted_document_data>"
    return SanitizationResult(
        sanitized_text=wrapped,
        flagged_lines=flagged,
        injection_detected=bool(flagged),
    )


_FIELD_CONTEXT_HINTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "primary_voltage_v": (
        ("primary", "high", "hv", "input", "line", "rated", "voltage"),
        ("fan", "heater", "control", "auxiliary", "serial test", "hipot", "megger", "lighting"),
    ),
    "secondary_voltage_v": (
        ("secondary", "low", "lv", "output", "rated", "voltage"),
        ("fan", "heater", "control", "auxiliary", "serial test", "hipot"),
    ),
    "rated_kva": (
        ("kva", "mva", "power", "capacity", "rating", "onan", "onaf"),
        ("short circuit", "breaker", "interrupting"),
    ),
    "impedance_pct": (
        ("impedance", "%z", "z%", "reactance"),
        ("efficiency", "power factor", "thd"),
    ),
}


class RelevanceCheck(BaseModel):
    quote_verified: bool
    semantically_relevant: bool
    reason: str = ""


def verify_quotation_and_relevance(
    doc: ParsedDocument,
    field: str,
    page: int,
    quote: str,
) -> RelevanceCheck:
    """Verify exact line quotation on the cited page and check semantic relevance (H5.1, H5.2)."""
    page_obj = next((p for p in doc.pages if p.status == "ok" and p.number == page), None)
    if page_obj is None:
        return RelevanceCheck(quote_verified=False, semantically_relevant=False, reason="cited page missing or unreadable")
    text = page_obj.raw_text or page_obj.text
    if not any(norm_ws(line) == norm_ws(quote) for line in text.splitlines()) or not verify_quote(text, quote):
        return RelevanceCheck(quote_verified=False, semantically_relevant=False, reason="verbatim line not found on page")

    q_lower = quote.casefold()
    pos_hints, neg_hints = _FIELD_CONTEXT_HINTS.get(field, ((), ()))
    if neg_hints and any(neg in q_lower for neg in neg_hints):
        if not any(pos in q_lower for pos in pos_hints if pos != "voltage"):
            return RelevanceCheck(
                quote_verified=True,
                semantically_relevant=False,
                reason=f"quote context appears unrelated to {field} (matched non-equipment cue)",
            )
    return RelevanceCheck(quote_verified=True, semantically_relevant=True, reason="verified")


# ---------------------------------------------------------------------------
# 5. Disagreement Detector & Human Escalation (H2.8, H2.9)
# ---------------------------------------------------------------------------


class DisagreementRecord(BaseModel):
    field: str
    deterministic_status: str
    deterministic_value: Any = None
    model_value: Any = None
    model_unit: Optional[str] = None
    page: Optional[int] = None
    quote: Optional[str] = None
    severity: Literal["minor", "material", "critical"]
    reason: str
    escalate_to_human: bool = True


def detect_disagreements(
    deterministic_fields: dict[str, FieldValue],
    model_proposals: dict[str, dict[str, Any]],
    rel_tol: float = 0.01,
) -> list[DisagreementRecord]:
    """Compare deterministic extractions against model proposals and flag disagreements."""
    records: list[DisagreementRecord] = []
    for field_name, proposal in model_proposals.items():
        if not isinstance(proposal, dict):
            continue
        fv = deterministic_fields.get(field_name)
        if fv is None:
            continue
        m_val = proposal.get("value")
        m_unit = proposal.get("unit")
        page = proposal.get("page")
        quote = proposal.get("quote")

        if fv.status == "documented":
            if isinstance(fv.value, (int, float)) and isinstance(m_val, (int, float)):
                denom = max(abs(float(fv.value)), 1.0)
                diff_rel = abs(float(fv.value) - float(m_val)) / denom
                if diff_rel > rel_tol:
                    sev: Literal["minor", "material", "critical"] = "critical" if diff_rel > 0.1 else "material"
                    records.append(DisagreementRecord(
                        field=field_name,
                        deterministic_status=fv.status,
                        deterministic_value=fv.value,
                        model_value=m_val,
                        model_unit=m_unit,
                        page=page if isinstance(page, int) else None,
                        quote=quote if isinstance(quote, str) else None,
                        severity=sev,
                        reason=f"Deterministic={fv.value} vs model={m_val} (rel_diff={diff_rel:.3f})",
                        escalate_to_human=True,
                    ))
            elif fv.value != m_val and m_val is not None:
                records.append(DisagreementRecord(
                    field=field_name,
                    deterministic_status=fv.status,
                    deterministic_value=fv.value,
                    model_value=m_val,
                    model_unit=m_unit,
                    page=page if isinstance(page, int) else None,
                    quote=quote if isinstance(quote, str) else None,
                    severity="material",
                    reason=f"Deterministic={fv.value!r} vs model={m_val!r}",
                    escalate_to_human=True,
                ))
        elif fv.status in {"not_stated", "could_not_read", "conflicting"} and m_val is not None:
            records.append(DisagreementRecord(
                field=field_name,
                deterministic_status=fv.status,
                deterministic_value=fv.value,
                model_value=m_val,
                model_unit=m_unit,
                page=page if isinstance(page, int) else None,
                quote=quote if isinstance(quote, str) else None,
                severity="material" if fv.status == "conflicting" else "minor",
                reason=f"Deterministic status={fv.status}; model proposed {m_val!r} for human review.",
                escalate_to_human=True,
            ))
    return records


def escalate_disagreements(
    fields: dict[str, FieldValue],
    disagreements: list[DisagreementRecord],
) -> list[dict[str, Any]]:
    """Attach escalation records to FieldValue notes/detail without altering authoritative values."""
    escalations: list[dict[str, Any]] = []
    for d in disagreements:
        if not d.escalate_to_human:
            continue
        fv = fields.get(d.field)
        if fv is not None:
            fv.detail = {**(fv.detail or {}), "human_escalation": d.model_dump()}
            fv.notes.append(f"Human escalation ({d.severity}): {d.reason}")
        record_guardrail("human_escalation")
        escalations.append(d.model_dump())
    return escalations


# ---------------------------------------------------------------------------
# 6. Latency / p95 / p99 / Token / RAM / VRAM Telemetry (H7.4-H7.11)
# ---------------------------------------------------------------------------


def get_process_memory_mb() -> tuple[float, float]:
    """Return (ram_mb, vram_mb) safely."""
    ram_mb = 0.0
    try:
        if platform.system() == "Windows":
            import ctypes

            class _ProcCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _ProcCounters()
            counters.cb = ctypes.sizeof(_ProcCounters)
            from ctypes import wintypes

            kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")  # type: ignore[attr-defined]
            # Explicit 64-bit-safe signatures: the default int return truncates the process handle.
            kernel32.GetCurrentProcess.restype = wintypes.HANDLE
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                ram_mb = round(counters.WorkingSetSize / (1024**2), 2)
        else:
            import resource

            ram_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    except Exception:
        pass
    vram_mb = float(os.environ.get("PHAROS_VRAM_USED_MB", "0") or 0)
    return ram_mb, vram_mb


def compute_percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 3)
    return round(ordered[f] * (c - k) + ordered[c] * (k - f), 3)


@dataclass
class TelemetryEvent:
    latency_ms: float
    tokens: int
    ram_mb: float
    vram_mb: float
    model_id: Optional[str]
    route: str
    cache_hit: bool = False
    selective_skipped: bool = False


class TelemetrySummary(BaseModel):
    total_calls: int = 0
    model_calls: int = 0
    selective_skips: int = 0
    cache_hits: int = 0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0
    total_tokens: int = 0
    peak_ram_mb: float = 0.0
    peak_vram_mb: float = 0.0


class TelemetryTracker:
    """Collects per-inference latency, p95/p99, token, RAM, and VRAM telemetry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.events: list[TelemetryEvent] = []

    def record(self, event: TelemetryEvent) -> None:
        with self._lock:
            self.events.append(event)

    def summary(self) -> TelemetrySummary:
        with self._lock:
            if not self.events:
                return TelemetrySummary()
            latencies = [e.latency_ms for e in self.events]
            return TelemetrySummary(
                total_calls=len(self.events),
                model_calls=sum(1 for e in self.events if not e.selective_skipped and not e.cache_hit),
                selective_skips=sum(1 for e in self.events if e.selective_skipped),
                cache_hits=sum(1 for e in self.events if e.cache_hit),
                p50_ms=compute_percentile(latencies, 50.0),
                p95_ms=compute_percentile(latencies, 95.0),
                p99_ms=compute_percentile(latencies, 99.0),
                total_tokens=sum(e.tokens for e in self.events),
                peak_ram_mb=max(e.ram_mb for e in self.events),
                peak_vram_mb=max(e.vram_mb for e in self.events),
            )


# ---------------------------------------------------------------------------
# 7. Hybrid Orchestration Entrypoint
# ---------------------------------------------------------------------------


def hybrid_augment(
    doc: ParsedDocument,
    fields: dict[str, FieldValue],
    adapter: Optional[LocalModelAdapter],
    *,
    router: Optional[TaskRouter] = None,
    cache: Optional[ExtractionCache] = None,
    telemetry: Optional[TelemetryTracker] = None,
    check_disagreements_on_documented: bool = False,
) -> dict[str, Any]:
    """Run routed, cached, injection-sanitized hybrid extraction with disagreement escalation."""
    from . import llm_extract as L

    t0 = perf_counter()
    router = router or TaskRouter()
    cache = cache or ExtractionCache()
    telemetry = telemetry or TelemetryTracker()

    gaps = [
        f for f in (*L.SUPPORTED, *L.STRUCTURED)
        if f in fields and fields[f].status in {"not_stated", "could_not_read"}
        and not (fields[f].detail or {}).get("unfilled_requirement")
    ]
    decision = router.route(doc, gaps)

    if adapter is None or doc.role not in {"spec", "original", "alternate"}:
        ram_mb, vram_mb = get_process_memory_mb()
        telemetry.record(TelemetryEvent(
            latency_ms=round((perf_counter() - t0) * 1000, 3),
            tokens=0, ram_mb=ram_mb, vram_mb=vram_mb,
            model_id=None, route="deterministic_only", selective_skipped=True,
        ))
        return {"route": "deterministic_only", "notes": [], "disagreements": [], "escalations": [], "cache_hit": False}

    if decision.selective_inference and not check_disagreements_on_documented:
        ram_mb, vram_mb = get_process_memory_mb()
        telemetry.record(TelemetryEvent(
            latency_ms=round((perf_counter() - t0) * 1000, 3),
            tokens=0, ram_mb=ram_mb, vram_mb=vram_mb,
            model_id=None, route=decision.route, selective_skipped=True,
        ))
        return {"route": decision.route, "notes": [decision.reason], "disagreements": [], "escalations": [], "cache_hit": False}

    readable = [p for p in doc.pages if p.status == "ok"]
    if not readable:
        return {"route": "escalate_human", "notes": ["No readable pages."], "disagreements": [], "escalations": [], "cache_hit": False}

    model_id = getattr(adapter, "model_id", "local-model")
    page_key = readable[0].number
    cached = cache.get(doc.sha256, page_key, model_id, PROMPT_VERSION)
    cache_hit = cached is not None
    notes: list[str] = []

    if cache_hit:
        proposed = cached
        tokens = 0
    else:
        raw_pages = "\n\n".join(f"[page {p.number}]\n{p.text}" for p in readable)[:16000]
        sanitized = sanitize_document_text(raw_pages)
        target_fields = list(dict.fromkeys([*gaps, *(fields.keys() if check_disagreements_on_documented else [])]))
        target_fields = [f for f in target_fields if f in L.SUPPORTED or f in L.STRUCTURED]
        formats = {name: f"{desc} (number and written unit: {L.SUPPORTED[name][0]})" for name, desc in L.DESCRIPTIONS.items()}
        formats.update(L.STRUCTURED)
        ask = "Fields:\n" + "\n".join(f"- {f}: {formats[f]}" for f in target_fields) + f"\n\nDocument:\n{sanitized.sanitized_text}"
        try:
            reply = adapter.complete(L.SYSTEM, ask)
            proposed = L._parse(reply, set(L.SUPPORTED) | set(L.STRUCTURED))
            cache.set(doc.sha256, page_key, model_id, proposed, PROMPT_VERSION)
        except Exception as exc:
            record_guardrail("model_provider_error")
            notes.append(f"model extraction skipped: {type(exc).__name__}")
            proposed = {}
        usage = getattr(adapter, "last_usage", {}) or {}
        tokens = int(usage.get("total_tokens") or (int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)))

    gap_fill: dict[str, Any] = {"accepted": [], "rejected": [], "needs_human": []}

    def _reject(name: str, reason: str, item: Any = None) -> None:
        record_guardrail("model_evidence_rejected")
        notes.append(f"{name}: model proposal rejected ({reason})")
        quote = item.get("quote") if isinstance(item, dict) else None
        gap_fill["rejected"].append({"field": name, "reason": reason, "quote": quote if isinstance(quote, str) else None})

    # Rules values are never overridden: a model value that differs from a documented rules value
    # is only recorded as a disagreement for a person. Gap fields are handled after verification.
    disagreements = detect_disagreements(fields, {k: v for k, v in proposed.items() if k not in gaps})

    for name in gaps:
        item = proposed.get(name)
        if not isinstance(item, dict):
            continue
        try:
            value, unit, page, quote = item["value"], item["unit"], item["page"], item["quote"]
            if (not isinstance(unit, str) or len(unit.strip()) > 20
                    or type(page) is not int or not isinstance(quote, str) or not quote.strip()):
                raise ValueError
            if name in L.SUPPORTED and (type(value) not in (float, int) or not math.isfinite(value) or value < 0 or not unit.strip()):
                raise ValueError
            if len(quote) > 4_000 or "\n" in quote or "\r" in quote or L._INSTRUCTIONS.search(quote):
                raise ValueError
            unit = unit.strip()
        except (KeyError, TypeError, ValueError, OverflowError):
            record_guardrail("model_invalid_proposal")
            gap_fill["rejected"].append({"field": name, "reason": "malformed proposal", "quote": None})
            continue

        rel = verify_quotation_and_relevance(doc, name, page, quote)
        if not rel.quote_verified:
            _reject(name, rel.reason, item)
            continue
        if not rel.semantically_relevant:
            record_guardrail("model_semantic_mismatch")
            notes.append(f"{name}: model proposal flagged for semantic mismatch ({rel.reason})")
            gap_fill["rejected"].append({"field": name, "reason": rel.reason, "quote": quote})
            continue

        if name in L.STRUCTURED:
            converted = L._structured_value(doc, name, quote, value, unit)
        else:
            # One validation path: the release's strict numeric/alias/unit conversion.
            try:
                converted = L._numeric_value(doc, name, quote, value, unit)
            except (ValueError, TypeError, ArithmeticError, RecursionError):
                converted = None

        if converted is None:
            _reject(name, "cited value, format or unit did not match", item)
            continue

        fv = fields[name]
        # Verification confidence, not model likelihood: a small model's self-reported
        # confidence is not trusted, so it can only lower the capped value.
        reported = item.get("confidence")
        confidence = 0.6
        if isinstance(reported, (int, float)) and not isinstance(reported, bool) and 0 <= reported <= 1:
            confidence = min(confidence, float(reported))
        candidate = {
            "source_type": "model",
            "origin": "local_model",
            "model_id": model_id,
            "value": converted,
            "unit": FIELD_UNITS.get(name),
            "quote": norm_ws(quote),
            "page": page,
            "confidence": confidence,
            "evidence": _evidence(doc, page, norm_ws(quote)).model_dump(),
            "status": "needs_review",
            "needs_human": True,
        }
        fv.detail = {**(fv.detail or {}), "review_candidate": candidate}
        fv.notes.append(f"Model review lead, verify the rating and its role in the supplier document: p.{page} “{norm_ws(quote)}”")
        record_guardrail("model_review_candidate")
        gap_fill["accepted"].append({"field": name, **{k: candidate[k] for k in ("origin", "model_id", "value", "unit", "quote", "page", "confidence")}})
        gap_fill["needs_human"].append(name)

    escalations = escalate_disagreements(fields, disagreements)
    for d in disagreements:
        if d.escalate_to_human and d.field not in gap_fill["needs_human"]:
            gap_fill["needs_human"].append(d.field)

    ram_mb, vram_mb = get_process_memory_mb()
    telemetry.record(TelemetryEvent(
        latency_ms=round((perf_counter() - t0) * 1000, 3),
        tokens=tokens,
        ram_mb=ram_mb,
        vram_mb=vram_mb,
        model_id=model_id,
        route=decision.route,
        cache_hit=cache_hit,
        selective_skipped=False,
    ))
    return {
        "route": decision.route,
        "notes": notes,
        "disagreements": [d.model_dump() for d in disagreements],
        "escalations": escalations,
        "cache_hit": cache_hit,
        "gap_fill": gap_fill,
        "model_calls": 0 if cache_hit else 1,
        "tokens": tokens,
        "telemetry": telemetry.summary().model_dump(),
    }
