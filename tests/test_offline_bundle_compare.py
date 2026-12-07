"""Real read-only CLI comparisons of trusted local synthetic bundle bytes."""

import json
from pathlib import Path
from shutil import copyfile
import subprocess
import sys

from test_offline_bundle_preflight import _metadata, _sha, _wheel, pytestmark as target_scope

pytestmark = target_scope
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/offline_bundle.py"


def _bundles(root):
    old_root, new_root = root / "old", root / "new"
    old, new = old_root / "bundle", new_root / "bundle"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    old_project = _wheel(old, "pharos", requirements=(
        "retired==1", "versioned==1", "stable==1", "same-release==1.0",
    ))
    new_project = _wheel(new, "pharos", requirements=(
        "introduced==1", "versioned==2", "stable==1", "same-release==1",
    ))
    old_stable = _wheel(old, "stable")
    new_stable = new / old_stable.name
    copyfile(old_stable, new_stable)
    old_lock, old_sha = _metadata(old_root, old, (
        old_project, _wheel(old, "retired"), _wheel(old, "versioned"), old_stable,
        _wheel(old, "same-release", "1.0"),
    ))
    new_lock, new_sha = _metadata(new_root, new, (
        new_project, _wheel(new, "introduced"), _wheel(new, "versioned", "2"), new_stable,
        _wheel(new, "same-release", "1"),
    ))
    return old, old_lock, old_sha, new, new_lock, new_sha


def _run(bundles):
    old, old_lock, old_sha, new, new_lock, new_sha = bundles
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "compare", str(old), str(new),
         "--current-manifest-sha", old_sha, "--current-lock", str(old_lock),
         "--candidate-manifest-sha", new_sha, "--candidate-lock", str(new_lock)],
        capture_output=True, text=True, check=False, timeout=90,
    )


def _snapshot(root):
    return {path.relative_to(root).as_posix(): _sha(path) for path in root.rglob("*") if path.is_file()}


def test_real_cli_reports_all_deltas_without_mutating_either_bundle(tmp_path):
    bundles = _bundles(tmp_path)
    before = _snapshot(tmp_path)
    result = _run(bundles)
    assert result.returncode == 0, result.stderr
    delta = json.loads(result.stdout)
    assert delta["status"] == "verified-read-only-bundle-comparison"
    assert delta["upgrade_applied"] is False and delta["lock_changed"]
    assert delta["current"]["manifest_sha256"] == bundles[2]
    assert delta["candidate"]["manifest_sha256"] == bundles[5]
    assert delta["current"]["wheel_count"] == delta["candidate"]["wheel_count"] == 5
    assert [r["distribution"] for r in delta["added"]] == ["introduced"]
    assert [r["distribution"] for r in delta["removed"]] == ["retired"]
    change, = delta["version_changed"]
    assert (change["distribution"], change["current"]["version"], change["candidate"]["version"]) == (
        "versioned", "1", "2",
    )
    assert [r["distribution"] for r in delta["same_version_artifact_changed"]] == ["pharos", "same-release"]
    assert delta["unchanged_distributions"] == ["stable"]
    assert _snapshot(tmp_path) == before


def test_real_cli_withholds_delta_when_candidate_manifest_cannot_be_verified(tmp_path):
    bundles = _bundles(tmp_path)
    result = _run((*bundles[:-1], "0" * 64))
    assert result.returncode != 0 and not result.stdout
    assert "Candidate bundle could not be verified" in result.stderr


def test_real_cli_withholds_delta_when_candidate_wheel_bytes_change(tmp_path):
    bundles = _bundles(tmp_path)
    changed = next(bundles[3].glob("introduced-*.whl"))
    changed.write_bytes(changed.read_bytes() + b"test fixture untrusted appended bytes")
    result = _run(bundles)
    assert result.returncode != 0 and not result.stdout
    assert "Wheel hash or recorded metadata is invalid" in result.stderr
