"""Hardware-tiered open-weight model profile registry and offline bundle governance."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Mapping, Sequence

from pydantic import BaseModel, Field, field_validator, model_validator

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

class ModelProfile(BaseModel, frozen=True):
    """Specification for an open-weight model deployment profile."""

    model_id: str
    parameter_billions: float = Field(gt=0)
    quantization: QuantizationType
    min_ram_gb: float = Field(ge=0)
    min_vram_gb: float = Field(ge=0)
    license: str
    license_source: str
    commercial_use_allowed: bool = Field(description="Eligible for conservative Apache-only planning filter; verify exact weights and terms.")
    deployment_arch: DeploymentArch
    latency_tier: LatencyTier
    evidence_status: Literal["planning_only"] = "planning_only"


class ModelSelectionResult(BaseModel):
    """Planning recommendation only. No model was loaded or called."""

    mode: Literal["local_llm", "rules_only"]
    model_id: str
    profile: ModelProfile | None = None
    estimated_cost_usd: float | None = None
    model_calls: int = 0
    reason: str


class OfflineManifestEntry(BaseModel):
    """Single file record inside an offline deployment bundle manifest."""

    path: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size_bytes: int = Field(ge=0)


class OfflineManifest(BaseModel):
    """Reproducible SHA-256 manifest for an air-gapped deployment bundle."""

    schema_version: Literal["1.0"] = "1.0"
    generated_at: str
    root_name: str
    include_globs: list[str]
    total_files: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    bundle_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    files: list[OfflineManifestEntry] = Field(min_length=1)

    @field_validator("include_globs")
    @classmethod
    def safe_globs(cls, value: list[str]) -> list[str]:
        return _globs(value)

    @model_validator(mode="after")
    def validate_inventory(self) -> OfflineManifest:
        paths = [item.path for item in self.files]
        for path in paths:
            _relative(path)
        if paths != sorted(set(paths)) or self.total_files != len(paths):
            raise ValueError("Manifest paths must be unique and sorted, with a matching count.")
        if self.total_bytes != sum(x.size_bytes for x in self.files):
            raise ValueError("Manifest total size does not match its entries.")
        if self.bundle_sha256 != _compute_bundle_digest(self.files, self.include_globs):
            raise ValueError("Manifest inventory digest mismatch.")
        return self


class OfflineVerificationReport(BaseModel):
    """Structured integrity verification result for an offline bundle."""

    ok: bool
    trusted_inventory_matched: bool = False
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
    network_isolation_verified: Literal[False] = False
    network_isolation_attested: bool = False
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
        license_source="https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF",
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
        license="Qwen Research License",
        license_source="https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/14d7620ba47cf51be0b176e14e27e38a34d4ff88/LICENSE",
        commercial_use_allowed=False,
        deployment_arch="cpu_only",
        latency_tier="fast",
    ),
    ModelProfile(
        model_id="ministral-3-3b-instruct-2512",
        parameter_billions=3.0,
        quantization="Q4_K_M",
        min_ram_gb=8.0,
        min_vram_gb=0.0,
        license="Apache-2.0",
        license_source="https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/tree/eb599d408350ea2bb60452cb86be7c7b2fc28227",
        commercial_use_allowed=True,
        deployment_arch="cpu_only",
        latency_tier="balanced",
    ),
    ModelProfile(
        model_id="qwen2.5:7b",
        parameter_billions=7.0,
        quantization="Q4_K_M",
        min_ram_gb=8.0,
        min_vram_gb=6.0,
        license="Apache-2.0",
        license_source="https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF",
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
        license_source="https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct/blob/main/LICENSE",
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
        license_source="https://huggingface.co/Qwen/Qwen2.5-14B-Instruct-GGUF",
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

    if not all(math.isfinite(value) and value >= 0 for value in (ram_gb, vram_gb)):
        raise ValueError("RAM and VRAM must be finite, nonnegative GiB estimates.")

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
        estimated_cost_usd=None,
        model_calls=0,
        reason=(
            f"Planning recommendation only, not runtime or license verification: {selected.model_id} ({selected.quantization}, {selected.license}, "
            f"arch={selected.deployment_arch}) for ram_gb={ram_gb}, vram_gb={vram_gb}."
        ),
    )


def _relative(path: str) -> str:
    value = PurePosixPath(path)
    if not path or "\\" in path or ":" in path or any(ord(c) < 32 for c in path) or (
        value.is_absolute() or path != value.as_posix() or any(part in {"..", "."} for part in value.parts)
    ) or not value.parts:
        raise ValueError("Bundle inventory needs canonical relative paths.")
    return path


def _globs(patterns: Sequence[str]) -> list[str]:
    result = list(patterns)
    if not result:
        raise ValueError("Bundle inventory requires at least one include glob.")
    return [_relative(pattern) for pattern in result]


_HAS_DIR_FD = hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd


def _measure_file_portable(root: Path, parts: tuple[str, ...]) -> tuple[str, int]:
    """Fallback for platforms without directory descriptors (Windows): refuse links, then hash."""
    current = root
    for index, part in enumerate(parts):
        current = current / part
        info = current.lstat()  # raises FileNotFoundError for a missing component
        is_link = stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )
        if is_link:
            raise ValueError("Offline bundles may not contain links.")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise ValueError("Bundle path component is not a directory.")
    with current.open("rb") as fh:
        before = os.fstat(fh.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Offline bundles may contain regular files only.")
        digest = hashlib.sha256()
        size = 0
        while chunk := fh.read(65536):
            digest.update(chunk)
            size += len(chunk)
        after = os.fstat(fh.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or after.st_size != size:
            raise ValueError("Bundle changed during verification.")
        return digest.hexdigest(), size


def _measure_file(root: Path, relative_path: str) -> tuple[str, int]:
    # Walk using directory descriptors, never following a symlink or opening a
    # nonregular artifact. The expected deployment bundle is still immutable.
    parts = PurePosixPath(_relative(relative_path)).parts
    if not _HAS_DIR_FD:
        return _measure_file_portable(root, parts)
    parent = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for path in parts[:-1]:
            child = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
            os.close(parent)
            parent = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(descriptor, "rb") as fh:
            before = os.fstat(fh.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Offline bundles may contain regular files only.")
            digest = hashlib.sha256()
            size = 0
            while chunk := fh.read(65536):
                digest.update(chunk)
                size += len(chunk)
            after = os.fstat(fh.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_size, after.st_mtime_ns, after.st_ctime_ns
            ) or after.st_size != size:
                raise ValueError("Bundle changed during verification.")
            return digest.hexdigest(), size
    finally:
        os.close(parent)


def _collect_matching_files(root: Path, include_globs: Sequence[str]) -> dict[str, Path]:
    patterns = _globs(include_globs)
    matched: dict[str, Path] = {}
    for pattern in patterns:
        for candidate in root.glob(pattern):
            if candidate.is_file() or candidate.is_symlink():
                rel = _relative(candidate.relative_to(root).as_posix())
                matched[rel] = candidate
    return dict(sorted(matched.items(), key=lambda item: item[0]))


def _compute_bundle_digest(entries: Sequence[OfflineManifestEntry], include_globs: Sequence[str]) -> str:
    digest = hashlib.sha256()
    digest.update(b"pharos-offline-artifacts/v1\0")
    digest.update(json.dumps(list(include_globs), ensure_ascii=True, separators=(",", ":")).encode("ascii"))
    digest.update(b"\0")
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
    for rel_path in matched:
        digest, size_bytes = _measure_file(root, rel_path)
        entries.append(
            OfflineManifestEntry(
                path=rel_path,
                sha256=digest,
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
        bundle_sha256=_compute_bundle_digest(entries, globs),
        files=entries,
    )


def verify_offline_manifest(
    root_dir: str | Path,
    manifest: OfflineManifest | Mapping[str, Any],
    *,
    trusted_bundle_sha256: str,
) -> OfflineVerificationReport:
    """Verify every file in an offline bundle against its manifest and detect missing/modified/unexpected artifacts."""
    root = Path(root_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Offline bundle directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Offline bundle root is not a directory: {root}")

    parsed = OfflineManifest.model_validate(manifest.model_dump() if isinstance(manifest, OfflineManifest) else manifest)
    if not re.fullmatch(r"[a-f0-9]{64}", trusted_bundle_sha256) or not hmac.compare_digest(
        parsed.bundle_sha256, trusted_bundle_sha256
    ):
        return OfflineVerificationReport(
            ok=False, verified_files=0, expected_files=parsed.total_files,
            details=["Trusted inventory digest did not match; no files were opened."],
        )

    expected_by_path = {entry.path: entry for entry in parsed.files}
    missing_files: list[str] = []
    modified_files: list[str] = []
    details: list[str] = []
    verified_files = 0

    for rel_path, entry in sorted(expected_by_path.items()):
        try:
            actual_sha, actual_size = _measure_file(root, rel_path)
        except FileNotFoundError:
            missing_files.append(rel_path)
            details.append(f"MISSING: {rel_path}")
            continue

        except (OSError, ValueError):
            modified_files.append(rel_path)
            details.append(f"UNSAFE OR UNREADABLE: {rel_path}")
            continue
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
        trusted_inventory_matched=True,
        verified_files=verified_files,
        expected_files=len(parsed.files),
        missing_files=missing_files,
        modified_files=modified_files,
        unexpected_files=unexpected_files,
        details=details,
    )


def check_airgap_readiness(env: Mapping[str, str] | None = None) -> AirgapReadinessReport:
    """Report whether the declared configuration is a coherent air-gapped deployment.

    ``ready`` is True only when the operator has declared offline mode, no cloud
    credential is present, the provider is rules-only or an explicit local model,
    and ``PHAROS_EGRESS_BLOCKED=1`` attests that the runtime has no outbound route
    (internal Docker network, network namespace or firewall). This inspects the
    environment only: it cannot prove the attestation. ``network_isolation_verified``
    stays False; ``scripts/verify_offline.py`` performs the active egress probe and
    only sets the attestation after that probe fails to connect.
    """
    source = os.environ if env is None else env
    raw_offline = source.get("PHAROS_OFFLINE", "").strip().lower()
    offline_mode = raw_offline in {"1", "true", "yes", "on"}
    attested = source.get("PHAROS_EGRESS_BLOCKED", "").strip().lower() in {"1", "true", "yes", "on"}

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

    if offline_mode and provider_norm not in {"rules_only", "none", "local"}:
        blockers.append(
            f"Provider {active_provider!r} is not a supported offline configuration."
        )

    if offline_mode and present_cloud_keys:
        blockers.append(
            "Remove external credential variables before an offline deployment: "
            + ", ".join(present_cloud_keys)
        )

    if offline_mode and not attested:
        blockers.append("PHAROS_EGRESS_BLOCKED=1 is not set; no outbound-network isolation was attested.")

    if provider_norm == "local":
        warnings.append("Check that the model endpoint is inside the private network.")
    warnings.append(
        "Environment inspection does not verify an air gap; run scripts/verify_offline.py for an active egress probe."
    )

    return AirgapReadinessReport(
        offline_mode=offline_mode,
        ready=offline_mode and not blockers,
        cloud_keys_required=False,
        present_cloud_keys=present_cloud_keys,
        active_provider=active_provider,
        network_isolation_attested=attested,
        blockers=blockers,
        warnings=warnings,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Provide local-only artifact inspection without fetching or executing models."""
    import argparse

    parser = argparse.ArgumentParser(description=main.__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    inventory = commands.add_parser("manifest", help="List operator-provisioned regular files as SHA-256 JSON.")
    inventory.add_argument("root", type=Path)
    inventory.add_argument("--include", action="append", help="Relative glob; default covers all regular files.")
    verify = commands.add_parser("verify", help="Verify against a bundle digest pinned through a trusted channel.")
    verify.add_argument("root", type=Path)
    verify.add_argument("manifest", type=Path, help="Keep the inventory JSON outside the inventoried directory.")
    verify.add_argument("--trusted-bundle-sha256", required=True)
    profile = commands.add_parser("profile", help="Show an unmeasured hardware planning candidate; none is downloaded.")
    profile.add_argument("--ram-gb", required=True, type=float)
    profile.add_argument("--vram-gb", type=float, default=0)
    profile.add_argument("--tier", choices=list(_LATENCY_RANK), default="balanced")
    args = parser.parse_args(argv)
    try:
        if args.operation == "manifest":
            result = generate_offline_manifest(args.root, args.include)
        elif args.operation == "verify":
            if args.manifest.stat().st_size > 4 * 1024 * 1024:
                raise ValueError("Manifest JSON exceeds the 4 MiB inspection limit.")
            inspected = OfflineManifest.model_validate_json(args.manifest.read_bytes())
            result = verify_offline_manifest(
                args.root, inspected, trusted_bundle_sha256=args.trusted_bundle_sha256
            )
        else:
            result = select_model_profile(args.ram_gb, args.vram_gb, max_latency_tier=args.tier)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(result.model_dump_json(indent=2))
    return int(isinstance(result, OfflineVerificationReport) and not result.ok)


if __name__ == "__main__":
    raise SystemExit(main())
