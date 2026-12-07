"""Tests for hardware-tiered model profiles and offline bundle governance."""
from __future__ import annotations

from pathlib import Path

import pytest

from pharos.offline_kit import (
    MODEL_PROFILES,
    check_airgap_readiness,
    generate_offline_manifest,
    select_model_profile,
    verify_offline_manifest,
)


def test_model_profiles_catalog_completeness() -> None:
    sizes = {p.parameter_billions for p in MODEL_PROFILES}
    assert sizes == {0.5, 3.0, 7.0, 8.0, 14.0}
    assert {p.quantization for p in MODEL_PROFILES} == {"Q4_K_M", "Q5_K_M", "Q8_0"}
    assert {p.deployment_arch for p in MODEL_PROFILES} == {
        "cpu_only",
        "single_gpu",
        "airgapped_compose",
    }
    assert {p.license for p in MODEL_PROFILES} == {"Apache-2.0", "Llama-3.1-Community", "Qwen Research License"}


@pytest.mark.parametrize(
    ("ram_gb", "vram_gb", "commercial_only", "max_latency_tier", "expected_mode", "expected_id"),
    [
        (2.0, 0.0, True, "balanced", "local_llm", "qwen2.5:0.5b"),
        (4.0, 0.0, True, "balanced", "local_llm", "qwen2.5:0.5b"),
        (4.0, 0.0, False, "balanced", "local_llm", "qwen2.5:3b"),
        (8.0, 0.0, True, "balanced", "local_llm", "ministral-3-3b-instruct-2512"),
        (16.0, 8.0, True, "balanced", "local_llm", "qwen2.5:7b"),
        (16.0, 8.0, False, "balanced", "local_llm", "llama3.1:8b"),
        (32.0, 16.0, True, "accurate", "local_llm", "qwen2.5:14b"),
        (32.0, 16.0, True, "fast", "local_llm", "qwen2.5:0.5b"),
        (1.0, 0.0, True, "balanced", "rules_only", "rules_only"),
            ],
)
def test_select_model_profile_tiers_licensing_and_fallback(
    ram_gb: float,
    vram_gb: float,
    commercial_only: bool,
    max_latency_tier: str,
    expected_mode: str,
    expected_id: str,
) -> None:
    result = select_model_profile(
        ram_gb=ram_gb,
        vram_gb=vram_gb,
        commercial_only=commercial_only,
        max_latency_tier=max_latency_tier,  # type: ignore[arg-type]
    )
    assert result.mode == expected_mode
    assert result.model_id == expected_id
    assert result.model_calls == 0  # a planning recommendation never calls a model
    if expected_mode == "rules_only":
        assert result.profile is None
        assert result.estimated_cost_usd == 0.0
    else:
        assert result.profile is not None
        assert result.profile.model_id == expected_id
        assert result.estimated_cost_usd is None
        if commercial_only:
            assert result.profile.commercial_use_allowed is True


def test_select_model_profile_rejects_negative_resources() -> None:
    with pytest.raises(ValueError, match="nonnegative"):
        select_model_profile(ram_gb=-4.0, vram_gb=0.0)


def test_select_model_profile_rejects_invalid_latency_tier() -> None:
    with pytest.raises(ValueError, match="max_latency_tier"):
        select_model_profile(ram_gb=16.0, vram_gb=8.0, max_latency_tier="ultra")  # type: ignore[arg-type]


def test_offline_manifest_generation_and_clean_verification(tmp_path: Path) -> None:
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "weights.bin").write_bytes(b"weights-v1")
    (tmp_path / "config.json").write_bytes(b'{"offline": true}\n')
    (tmp_path / "ignore.tmp").write_text("scratch", encoding="utf-8")

    manifest = generate_offline_manifest(tmp_path, include_globs=["**/*.bin", "*.json"])
    assert manifest.total_files == 2
    assert [entry.path for entry in manifest.files] == ["config.json", "models/weights.bin"]
    assert manifest.total_bytes == len(b"weights-v1") + len(b'{"offline": true}\n')
    assert len(manifest.bundle_sha256) == 64

    report = verify_offline_manifest(tmp_path, manifest, trusted_bundle_sha256=manifest.bundle_sha256)
    assert report.ok is True
    assert report.verified_files == 2
    assert report.expected_files == 2
    assert report.missing_files == []
    assert report.modified_files == []
    assert report.unexpected_files == []

    # Also verify dict-deserialized manifest compatibility
    report_from_dict = verify_offline_manifest(tmp_path, manifest.model_dump(), trusted_bundle_sha256=manifest.bundle_sha256)
    assert report_from_dict.ok is True


def test_offline_manifest_detects_tamper_missing_and_unexpected(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "b.txt").write_text("beta", encoding="utf-8")
    manifest = generate_offline_manifest(tmp_path, include_globs=["*.txt"])

    # Tamper with a.txt, delete b.txt, add unexpected c.txt
    (tmp_path / "a.txt").write_text("ALPHA-TAMPERED", encoding="utf-8")
    (tmp_path / "b.txt").unlink()
    (tmp_path / "c.txt").write_text("rogue", encoding="utf-8")

    report = verify_offline_manifest(tmp_path, manifest, trusted_bundle_sha256=manifest.bundle_sha256)
    assert report.ok is False
    assert report.verified_files == 0
    assert report.expected_files == 2
    assert report.modified_files == ["a.txt"]
    assert report.missing_files == ["b.txt"]
    assert report.unexpected_files == ["c.txt"]


def test_offline_manifest_missing_root_raises(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist"
    with pytest.raises(FileNotFoundError):
        generate_offline_manifest(missing)
    with pytest.raises(FileNotFoundError):
        verify_offline_manifest(missing, {"generated_at": "x", "root_name": "x", "include_globs": [], "total_files": 0, "total_bytes": 0, "bundle_sha256": "0" * 64, "files": []}, trusted_bundle_sha256="0" * 64)


ATTESTED = {"PHAROS_OFFLINE": "1", "PHAROS_EGRESS_BLOCKED": "1"}


def test_check_airgap_readiness_reports_ready_when_attested_rules_only() -> None:
    report = check_airgap_readiness(ATTESTED)
    assert report.offline_mode is True
    assert report.ready is True
    assert report.network_isolation_attested is True
    assert report.network_isolation_verified is False  # the environment alone never proves isolation
    assert report.cloud_keys_required is False
    assert report.present_cloud_keys == []
    assert report.active_provider == "rules_only"
    assert report.blockers == []


def test_check_airgap_readiness_ready_with_local_provider() -> None:
    report = check_airgap_readiness({**ATTESTED, "PHAROS_LLM_PROVIDER": "local"})
    assert report.ready is True
    assert report.active_provider == "local"


def test_check_airgap_readiness_requires_attestation() -> None:
    report = check_airgap_readiness({"PHAROS_OFFLINE": "1"})
    assert report.ready is False
    assert any("PHAROS_EGRESS_BLOCKED" in b for b in report.blockers)


def test_check_airgap_readiness_blocks_cloud_keys_without_echoing_them() -> None:
    secret = "sk-should-not-appear-anywhere"
    report = check_airgap_readiness({**ATTESTED, "OPENAI_API_KEY": secret})
    assert report.ready is False
    assert report.present_cloud_keys == ["OPENAI_API_KEY"]
    assert secret not in report.model_dump_json()


def test_check_airgap_readiness_blocks_cloud_provider_or_inactive_offline() -> None:
    cloud_report = check_airgap_readiness({**ATTESTED, "PHAROS_LLM_PROVIDER": "anthropic"})
    assert cloud_report.offline_mode is True
    assert cloud_report.ready is False
    assert any("anthropic" in b for b in cloud_report.blockers)

    online_report = check_airgap_readiness({"PHAROS_OFFLINE": "0", "PHAROS_EGRESS_BLOCKED": "1"})
    assert online_report.offline_mode is False
    assert online_report.ready is False
    assert any("PHAROS_OFFLINE=1" in b for b in online_report.blockers)
