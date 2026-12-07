"""Hardware-tiered open-weight model profile registry and offline bundle governance."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

from pydantic import BaseModel, Field

LatencyTier = Literal["fast", "balanced", "accurate"]
DeploymentArch = Literal["cpu_only", "single_gpu", "airgapped_compose"]
QuantizationType = Literal["Q4_K_M", "Q5_K_M", "Q8_0"]

_LATENCY_RANK: dict[str, int] = {
    "fast": 1,
    "balanced": 2,
    "accurate": 3,
}

_CLOUD_API_KEY_VARS: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "COHERE_API_KEY",
    "MISTRAL_API_KEY",
    "AZURE_OPENAI_API_KEY",
)

_CLOUD_PROVIDERS: frozenset[str] = frozenset(
    {"openai", "anthropic", "gemini", "google", "cohere", "mistral", "azure", "azure_openai"}
)


class ModelProfile(BaseModel):
    """Specification for an open-weight model deployment profile."""

    model_id: str
    parameter_billions: float = Field(gt=0)
    quantization: QuantizationType
    min_ram_gb: float = Field(ge=0)
    min_vram_gb: float = Field(ge=0)
    license: str
    commercial_use_allowed: bool
    deployment_arch: DeploymentArch
    latency_tier: LatencyTier


class ModelSelectionResult(BaseModel):
    """Deterministic outcome of hardware-tiered model profile selection."""

    mode: Literal["local_llm", "rules_only"]
    model_id: str
    profile: ModelProfile | None = None
    estimated_cost_usd: float = 0.0
    model_calls: int = 0
    reason: str


class OfflineManifestEntry(BaseModel):
    """Single file record inside an offline deployment bundle manifest."""

    path: str
    sha256: str
    size_bytes: int = Field(ge=0)


class OfflineManifest(BaseModel):
    """Reproducible SHA-256 manifest for an air-gapped deployment bundle."""

    schema_version: str = "1.0"
    generated_at: str
    root_name: str
    include_globs: list[str]
    total_files: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    bundle_sha256: str
    files: list[OfflineManifestEntry]


class OfflineVerificationReport(BaseModel):
    """Structured integrity verification result for an offline bundle."""

    ok: bool
    verified_files: int = Field(ge=0)
    expected_files: int = Field(ge=0)
    missing_files: list[str] = Field(default_factory=list)
    modified_files: list[str] = Field(default_factory=list)
    unexpected_files: list[str] = Field(default_factory=list)
    details: list[str] = Field(default_factory=list)


class AirgapReadinessReport(BaseModel):
    """Air-gap environment readiness assessment."""

    offline_mode: bool
    ready: bool
    cloud_keys_required: bool = False
    present_cloud_keys: list[str] = Field(default_factory=list)
    active_provider: str = "rules_only"
    blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


MODEL_PROFILES: tuple[ModelProfile, ...] = (
    ModelProfile(
        model_id="qwen2.5:0.5b",
        parameter_billions=0.5,
        quantization="Q8_0",
        min_ram_gb=2.0,
        min_vram_gb=0.0,
        license="Apache-2.0",
        commercial_use_allowed=True,
        deployment_arch="cpu_only",
        latency_tier="fast",
    ),
    ModelProfile(
        model_id="qwen2.5:3b",
        parameter_billions=3.0,
        quantization="Q4_K_M",
        min_ram_gb=4.0,
        min_vram_gb=0.0,
        license="Apache-2.0",
        commercial_use_allowed=True,
        deployment_arch="cpu_only",
        latency_tier="fast",
    ),
    ModelProfile(
        model_id="qwen2.5:7b",
        parameter_billions=7.0,
        quantization="Q4_K_M",
        min_ram_gb=8.0,
        min_vram_gb=6.0,
        license="Apache-2.0",
        commercial_use_allowed=True,
        deployment_arch="single_gpu",
        latency_tier="balanced",
    ),
    ModelProfile(
        model_id="llama3.1:8b",
        parameter_billions=8.0,
        quantization="Q5_K_M",
        min_ram_gb=16.0,
        min_vram_gb=8.0,
        license="Llama-3.1-Community",
        commercial_use_allowed=False,
        deployment_arch="single_gpu",
        latency_tier="balanced",
    ),
    ModelProfile(
        model_id="qwen2.5:14b",
        parameter_billions=14.0,
        quantization="Q4_K_M",
        min_ram_gb=24.0,
        min_vram_gb=12.0,
        license="Apache-2.0",
        commercial_use_allowed=True,
        deployment_arch="airgapped_compose",
        latency_tier="accurate",
    ),
)


def select_model_profile(
    ram_gb: float,
    vram_gb: float,
    commercial_only: bool = True,
    max_latency_tier: LatencyTier = "balanced",
) -> ModelSelectionResult:
    """Deterministically select the highest-capability eligible model profile or fall back to rules_only."""
    if max_latency_tier not in _LATENCY_RANK:
        raise ValueError(
            f"Unsupported max_latency_tier {max_latency_tier!r}; expected one of {tuple(_LATENCY_RANK)}."
        )

    max_rank = _LATENCY_RANK[max_latency_tier]
    candidates = [
        p
        for p in MODEL_PROFILES
        if ram_gb >= p.min_ram_gb
        and vram_gb >= p.min_vram_gb
        and (not commercial_only or p.commercial_use_allowed)
        and _LATENCY_RANK[p.latency_tier] <= max_rank
    ]

    if not candidates:
        return ModelSelectionResult(
            mode="rules_only",
            model_id="rules_only",
            profile=None,
            estimated_cost_usd=0.0,
            model_calls=0,
            reason=(
                f"No eligible open-weight profile for ram_gb={ram_gb}, vram_gb={vram_gb}, "
                f"commercial_only={commercial_only}, max_latency_tier={max_latency_tier}; "
                "falling back to deterministic rules_only ($0, 0 model calls)."
            ),
        )

    selected = max(
        candidates,
        key=lambda p: (p.parameter_billions, p.min_vram_gb, p.min_ram_gb, p.model_id),
    )
    return ModelSelectionResult(
        mode="local_llm",
        model_id=selected.model_id,
        profile=selected,
        estimated_cost_usd=0.0,
        model_calls=1,
        reason=(
            f"Selected {selected.model_id} ({selected.quantization}, {selected.license}, "
            f"arch={selected.deployment_arch}) for ram_gb={ram_gb}, vram_gb={vram_gb}."
        ),
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_matching_files(root: Path, include_globs: Sequence[str]) -> dict[str, Path]:
    patterns = list(include_globs) if include_globs else ["**/*"]
    matched: dict[str, Path] = {}
    for pattern in patterns:
        for candidate in root.glob(pattern):
            if candidate.is_file():
                rel = candidate.relative_to(root).as_posix()
                matched[rel] = candidate
    return dict(sorted(matched.items(), key=lambda item: item[0]))


def _compute_bundle_digest(entries: Sequence[OfflineManifestEntry]) -> str:
    digest = hashlib.sha256()
    for entry in entries:
        digest.update(f"{entry.path}\0{entry.sha256}\0{entry.size_bytes}\n".encode("utf-8"))
    return digest.hexdigest()


def generate_offline_manifest(
    root_dir: str | Path,
    include_globs: Sequence[str] | None = None,
) -> OfflineManifest:
    """Compute SHA-256 checksums, sizes, and metadata for an offline deployment bundle."""
    root = Path(root_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Offline bundle directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Offline bundle root is not a directory: {root}")

    globs = list(include_globs) if include_globs is not None else ["**/*"]
    matched = _collect_matching_files(root, globs)

    entries: list[OfflineManifestEntry] = []
    total_bytes = 0
    for rel_path, file_path in matched.items():
        size_bytes = file_path.stat().st_size
        entries.append(
            OfflineManifestEntry(
                path=rel_path,
                sha256=_sha256_file(file_path),
                size_bytes=size_bytes,
            )
        )
        total_bytes += size_bytes

    return OfflineManifest(
        generated_at=datetime.now(timezone.utc).isoformat(),
        root_name=root.name,
        include_globs=globs,
        total_files=len(entries),
        total_bytes=total_bytes,
        bundle_sha256=_compute_bundle_digest(entries),
        files=entries,
    )


def verify_offline_manifest(
    root_dir: str | Path,
    manifest: OfflineManifest | Mapping[str, Any],
) -> OfflineVerificationReport:
    """Verify every file in an offline bundle against its manifest and detect missing/modified/unexpected artifacts."""
    root = Path(root_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Offline bundle directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Offline bundle root is not a directory: {root}")

    parsed = manifest if isinstance(manifest, OfflineManifest) else OfflineManifest.model_validate(manifest)

    expected_by_path = {entry.path: entry for entry in parsed.files}
    missing_files: list[str] = []
    modified_files: list[str] = []
    details: list[str] = []
    verified_files = 0

    for rel_path, entry in sorted(expected_by_path.items()):
        target = root / rel_path
        if not target.is_file():
            missing_files.append(rel_path)
            details.append(f"MISSING: {rel_path}")
            continue

        actual_sha = _sha256_file(target)
        actual_size = target.stat().st_size
        if actual_sha != entry.sha256 or actual_size != entry.size_bytes:
            modified_files.append(rel_path)
            details.append(
                f"MODIFIED: {rel_path} (expected sha256={entry.sha256[:12]} size={entry.size_bytes}, "
                f"got sha256={actual_sha[:12]} size={actual_size})"
            )
            continue

        verified_files += 1

    current_files = _collect_matching_files(root, parsed.include_globs)
    unexpected_files = sorted(path for path in current_files if path not in expected_by_path)
    for rel_path in unexpected_files:
        details.append(f"UNEXPECTED: {rel_path}")

    ok = not missing_files and not modified_files and not unexpected_files
    if ok:
        details.append(f"All {verified_files} bundle files verified cleanly.")

    return OfflineVerificationReport(
        ok=ok,
        verified_files=verified_files,
        expected_files=len(parsed.files),
        missing_files=missing_files,
        modified_files=modified_files,
        unexpected_files=unexpected_files,
        details=details,
    )


def check_airgap_readiness(env: Mapping[str, str] | None = None) -> AirgapReadinessReport:
    """Verify air-gapped readiness and confirm no external cloud API keys are required in PHAROS_OFFLINE=1 mode."""
    source = os.environ if env is None else env
    raw_offline = source.get("PHAROS_OFFLINE", "").strip().lower()
    offline_mode = raw_offline in {"1", "true", "yes", "on"}

    present_cloud_keys = [
        key for key in _CLOUD_API_KEY_VARS if source.get(key, "").strip()
    ]
    active_provider = (
        source.get("PHAROS_LLM_PROVIDER") or source.get("LLM_PROVIDER") or "rules_only"
    ).strip() or "rules_only"
    provider_norm = active_provider.lower()

    blockers: list[str] = []
    warnings: list[str] = []

    if not offline_mode:
        blockers.append("PHAROS_OFFLINE=1 is not enabled; air-gapped mode is inactive.")

    if offline_mode and provider_norm in _CLOUD_PROVIDERS:
        blockers.append(
            f"Provider {active_provider!r} requires external cloud connectivity and cannot run in PHAROS_OFFLINE=1 mode."
        )

    if offline_mode and present_cloud_keys:
        warnings.append(
            "External cloud API keys are present in environment but unused in PHAROS_OFFLINE=1 mode: "
            + ", ".join(present_cloud_keys)
        )

    return AirgapReadinessReport(
        offline_mode=offline_mode,
        ready=len(blockers) == 0,
        cloud_keys_required=False,
        present_cloud_keys=present_cloud_keys,
        active_provider=active_provider,
        blockers=blockers,
        warnings=warnings,
    )
