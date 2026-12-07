from hashlib import sha256
import json
import runpy
import stat
import sys
from pathlib import Path
import zipfile

import pytest

MOD = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/offline_bundle.py"))


def wheel(path, dangerous=None):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("test-1.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        archive.writestr("test-1.dist-info/RECORD", "")
        if dangerous:
            archive.writestr(dangerous, "not extracted")


def test_inspects_wheel_as_data_and_rejects_archive_escape(tmp_path):
    safe = tmp_path / "sample-1-py3-none-any.whl"
    wheel(safe)
    assert MOD["inspect_wheel"](safe)["sha256"] == sha256(safe.read_bytes()).hexdigest()
    wheel(safe, dangerous="../../outside")
    with pytest.raises(ValueError, match="Unsafe wheel archive member"):
        MOD["inspect_wheel"](safe)
    assert not (tmp_path / "outside").exists()


def test_rejects_symlink_members_and_wheels(tmp_path):
    binary = tmp_path / "sample-1-py3-none-any.whl"
    symlink = zipfile.ZipInfo("test/link")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    wheel(binary, dangerous=symlink)
    with pytest.raises(ValueError, match="Unsafe wheel archive member"):
        MOD["inspect_wheel"](binary)
    alias = tmp_path / "other-1-py3-none-any.whl"
    try:
        alias.symlink_to(binary)
    except OSError as exc:
        if sys.platform != "win32":
            raise
        pytest.skip(f"Creating symlinks needs an elevated privilege on this Windows account: {exc}")
    with pytest.raises(ValueError, match="nonregular"):
        MOD["inspect_wheel"](alias)


def test_verify_binds_inventory_to_manifest_and_pinned_runtime_lock(tmp_path, monkeypatch):
    # This test verifies synthetic wheels as archives; the live test uses actual pinned dependencies.
    eyes = MOD["verify"].__globals__
    monkeypatch.setitem(eyes, "platform_scope", lambda: {"test_scope": True})
    # Archive-only fixture; real metadata closure is covered by the CLI tests.
    monkeypatch.setitem(eyes, "_check_runtime_closure", lambda bundle, names, project: None)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    dep = bundle / "sample-1-py3-none-any.whl"
    project = bundle / "pharos-0.2.0-py3-none-any.whl"
    wheel(dep)
    wheel(project)
    lock = tmp_path / "uv.lock"
    lock.write_text(
        '[[package]]\nname="sample"\nsource={registry="https://pypi.org/simple"}\n'
        f'wheels=[{{url="https://files.pythonhosted.org/pkg/{dep.name}",'
        f'hash="sha256:{MOD["digest"](dep)}"}}]\n',
        encoding="utf-8",
    )
    manifest = bundle / "manifest.json"
    entries = [MOD["inspect_wheel"](path) for path in (dep, project)]
    data = dict(format=1, platform={"test_scope": True}, lock_sha256=MOD["digest"](lock),
                project_wheel=project.name, wheels=entries)
    manifest.write_text(json.dumps(data), encoding="ascii")
    trusted_manifest = MOD["digest"](manifest)
    assert MOD["verify"](bundle, trusted_manifest, lock)["wheels"] == entries

    extra = bundle / "extra-file"
    extra.touch()
    with pytest.raises(ValueError, match="inventory"):
        MOD["verify"](bundle, trusted_manifest, lock)
    extra.unlink()

    wheel(dep, dangerous="test/tampered")
    with pytest.raises(ValueError, match="Wheel hash"):
        MOD["verify"](bundle, trusted_manifest, lock)
    with pytest.raises(ValueError, match="Manifest"):
        MOD["verify"](bundle, "0" * 64, lock)


def test_lock_rejects_nonregistry_dependency(tmp_path):
    path = tmp_path / "uv.lock"
    path.write_text('[[package]]\nname="unexpected"\nsource={git="https://example.org/repo"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="registry"):
        MOD["locked_wheels"](path)
