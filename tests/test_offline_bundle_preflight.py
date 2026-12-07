"""Exercise the actual offline verify CLI with hash-pinned, synthetic wheels."""
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import zipfile

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/offline_bundle.py"
pytestmark = pytest.mark.skipif(
    (platform.system(), platform.machine(), platform.python_implementation(), sys.version_info[:2],
     platform.libc_ver()[0]) != ("Linux", "x86_64", "CPython", (3, 12), "glibc"),
    reason="Offline bundle target is CPython 3.12 on glibc Linux x86-64",
)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _wheel(directory, name, version="1", *, tag="py3-none-any", metadata_tag=None,
           metadata_name=None, python=None, requirements=(), extras=()):
    normalized = name.replace("-", "_")
    path = directory / f"{normalized}-{version}-{tag}.whl"
    folder = f"{normalized}-{version}.dist-info"
    headers = ["Metadata-Version: 2.3", f"Name: {metadata_name or name}", f"Version: {version}"]
    if python:
        headers.append(f"Requires-Python: {python}")
    headers.extend(f"Provides-Extra: {x}" for x in extras)
    headers.extend(f"Requires-Dist: {x}" for x in requirements)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(folder + "/METADATA", "\n".join(headers) + "\n\n")
        z.writestr(folder + "/WHEEL", f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {metadata_tag or tag}\n\n")
        z.writestr(folder + "/RECORD", "")
    return path


def _metadata(root, directory, wheels):
    lock = root / "uv.lock"
    lock.write_text("\n".join(
        '[[package]]\nname="synthetic"\nsource={registry="https://pypi.org/simple"}\n'
        f'wheels=[{{url="https://files.pythonhosted.org/pkg/{path.name}",hash="sha256:{_sha(path)}"}}]\n'
        for path in wheels if not path.name.startswith("pharos-")
    ), encoding="utf-8")
    manifest = directory / "manifest.json"
    manifest.write_text(json.dumps({
        "format": 1, "lock_sha256": _sha(lock),
        "platform": {"system": "Linux", "machine": "x86_64", "python": "3.12",
                     "libc": "glibc", "libc_version": platform.libc_ver()[1]},
        "project_wheel": next(path.name for path in wheels if path.name.startswith("pharos-")),
        "wheels": [{"name": path.name, "size": path.stat().st_size, "sha256": _sha(path)} for path in wheels],
    }), encoding="ascii")
    return lock, _sha(manifest)


def _verify(root, directory, wheels, action="verify"):
    lock, trusted_sha = _metadata(root, directory, wheels)
    args = [sys.executable, "-I", str(SCRIPT), action, str(directory), "--manifest-sha", trusted_sha,
            "--lock", str(lock)]
    if action == "install":
        args += ["--venv", str(root / "must-not-be-created")]
    return subprocess.run(args, check=False, capture_output=True, text=True, timeout=60)


def test_real_cli_resolves_transitive_extras_and_does_not_follow_other_platform_marker(tmp_path):
    directory = tmp_path / "bundle"
    directory.mkdir()
    project = _wheel(directory, "pharos", requirements=(
        "sample[feature] == 1", 'windows-only ; sys_platform == "win32"',
    ))
    dep = _wheel(directory, "sample", extras=("feature",),
                 requirements=('leaf >= 2 ; extra == "feature"',))
    leaf = _wheel(directory, "leaf", version="2")
    result = _verify(tmp_path, directory, (project, dep, leaf))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"status": "verified", "wheels": 3}
    assert not (tmp_path / "must-not-be-created").exists()

    leaf.unlink()
    result = _verify(tmp_path, directory, (project, dep), action="install")
    assert result.returncode != 0
    assert "Missing runtime dependency leaf required by sample" in result.stderr
    assert not (tmp_path / "must-not-be-created").exists()


@pytest.mark.parametrize(("wheel_options", "expected"), [
    ({"tag": "cp312-cp312-win_amd64"}, "Wheel is not compatible"),
    ({"python": ">=3.13"}, "Requires-Python excludes"),
    ({"metadata_tag": "py2-none-any"}, "metadata tags do not agree"),
    ({"metadata_name": "not-sample"}, "name/version differs"),
    ({"version": "2"}, "Bundled version does not satisfy"),
    ({"requirements": ("sample2 @ https://example.invalid/synthetic.whl",)}, "direct-reference requirement"),
])
def test_real_cli_rejects_self_consistent_but_unusable_locked_bundle(tmp_path, wheel_options, expected):
    directory = tmp_path / "bundle"
    directory.mkdir()
    project = _wheel(directory, "pharos", requirements=("sample == 1",))
    sample = _wheel(directory, "sample", **wheel_options)
    result = _verify(tmp_path, directory, (project, sample))
    assert result.returncode != 0
    assert expected in result.stderr
