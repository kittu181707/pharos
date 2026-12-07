from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

from pharos.offline_kit import (
    check_airgap_readiness,
    generate_offline_manifest,
    select_model_profile,
    verify_offline_manifest,
)


def test_manifest_verifies_actual_nested_artifacts_and_flags_changes(tmp_path: Path):
    models = tmp_path / "models"
    models.mkdir()
    weights = models / "weights.gguf"
    weights.write_bytes(b"operator-supplied GGUF test artifact" * 4200)
    info = tmp_path / "runtime.json"
    info.write_text('{"profile":"manifest-test"}\n')
    info_hash = hashlib.sha256(info.read_bytes()).hexdigest()
    manifest = generate_offline_manifest(tmp_path, ["*.json", "**/*.gguf"])
    expected = manifest.bundle_sha256
    assert manifest.total_files == 2
    assert manifest.files[0].size_bytes == weights.stat().st_size
    assert manifest.files[1].sha256 == info_hash
    result = verify_offline_manifest(tmp_path, manifest.model_dump(), trusted_bundle_sha256=expected)
    assert result.ok and result.trusted_inventory_matched and result.verified_files == 2

    weights.unlink()
    info.write_text('{"profile":"changed"}\n')
    (tmp_path / "another.json").write_text("{}\n")
    result = verify_offline_manifest(tmp_path, manifest, trusted_bundle_sha256=expected)
    assert not result.ok and result.trusted_inventory_matched
    assert result.modified_files == ["runtime.json"]
    assert result.missing_files == ["models/weights.gguf"]
    assert result.unexpected_files == ["another.json"]


def test_new_inventory_cannot_replace_the_operator_pin(tmp_path: Path):
    item = tmp_path / "local-sample.txt"
    item.write_text("baseline")
    first = generate_offline_manifest(tmp_path)
    item.write_text("different")
    rebuilt = generate_offline_manifest(tmp_path)
    assert first.bundle_sha256 != rebuilt.bundle_sha256
    report = verify_offline_manifest(tmp_path, rebuilt, trusted_bundle_sha256=first.bundle_sha256)
    assert not report.ok and not report.trusted_inventory_matched
    assert report.verified_files == 0


def test_bundle_verifier_rechecks_manifest_shape_and_duplicate_names(tmp_path: Path):
    (tmp_path / "operator.bin").write_bytes(b"manifest record")
    manifest = generate_offline_manifest(tmp_path)
    copied = manifest.model_dump()
    copied["files"].append(copied["files"][0].copy())
    with pytest.raises(ValueError, match="unique"):
        verify_offline_manifest(tmp_path, copied, trusted_bundle_sha256=manifest.bundle_sha256)


def test_symlink_artifacts_are_unsupported_even_if_bytes_match(tmp_path: Path):
    artifact = tmp_path / "artifact.bin"
    actual = tmp_path / "holding"
    actual.mkdir()
    artifact.write_bytes(b"same content")
    (actual / "standin.bin").write_bytes(artifact.read_bytes())
    manifest = generate_offline_manifest(tmp_path, ["artifact.bin"])
    artifact.unlink()
    try:
        artifact.symlink_to(actual / "standin.bin")
    except OSError as exc:
        if sys.platform != "win32":
            raise
        pytest.skip(f"Creating symlinks needs an elevated privilege on this Windows account: {exc}")
    report = verify_offline_manifest(tmp_path, manifest, trusted_bundle_sha256=manifest.bundle_sha256)
    assert not report.ok
    assert report.modified_files == ["artifact.bin"]


def test_environment_flags_and_catalogue_never_imply_runtime_measurements():
    env = {"PHAROS_OFFLINE": "1", "PHAROS_LLM_PROVIDER": "local", "OPENAI_API_KEY": "opaque-for-test"}
    checks = check_airgap_readiness(env)
    assert checks.offline_mode and not checks.ready and not checks.network_isolation_verified
    assert "opaque-for-test" not in checks.model_dump_json()
    assert "OPENAI_API_KEY" in checks.present_cloud_keys
    recommendation = select_model_profile(8.0, 4.0)
    assert recommendation.profile is not None and recommendation.profile.evidence_status == "planning_only"
    assert recommendation.estimated_cost_usd is None and recommendation.model_calls == 0
    assert select_model_profile(1.0, 0.0).mode == "rules_only"
    with pytest.raises(ValueError, match="finite"):
        select_model_profile(float("inf"), 16)


def test_bundle_pin_binds_scope_in_addition_to_entries(tmp_path: Path):
    (tmp_path / "runtime.json").write_text("{}")
    manifest = generate_offline_manifest(tmp_path, ["*.json"])
    changed_scope = manifest.model_dump()
    changed_scope["include_globs"] = ["runtime.json"]
    with pytest.raises(ValueError, match="digest mismatch"):
        verify_offline_manifest(tmp_path, changed_scope, trusted_bundle_sha256=manifest.bundle_sha256)


def test_research_license_not_recommended_by_apache_only_filter():
    unrestricted_planning = select_model_profile(4.0, 0.0, commercial_only=False)
    assert unrestricted_planning.model_id == "qwen2.5:3b"
    assert unrestricted_planning.profile is not None
    assert unrestricted_planning.profile.license == "Qwen Research License"
    assert not unrestricted_planning.profile.commercial_use_allowed
    restrictive = select_model_profile(4.0, 0.0)
    assert restrictive.model_id == "qwen2.5:0.5b"


def test_model_manifest_cli_flags_bytes_changed_after_independent_pin(tmp_path: Path, capsys):
    from pharos.offline_kit import OfflineManifest, OfflineVerificationReport, main

    root = tmp_path / "operator-assets"
    root.mkdir()
    art = root / "metadata.json"
    art.write_text('{"stage":"provisioned"}')
    assert main(["manifest", str(root), "--include", "*.json"]) == 0
    original = capsys.readouterr().out
    pinned = OfflineManifest.model_validate_json(original).bundle_sha256
    saved = tmp_path / "inventory.json"
    saved.write_text(original)
    operation = ["verify", str(root), str(saved), "--trusted-bundle-sha256", pinned]
    assert main(operation) == 0
    assert OfflineVerificationReport.model_validate_json(capsys.readouterr().out).verified_files == 1
    art.write_text('{"stage":"other"}')
    assert main(operation) == 1
    assert OfflineVerificationReport.model_validate_json(capsys.readouterr().out).modified_files == ["metadata.json"]
