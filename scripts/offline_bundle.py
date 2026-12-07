"""Build and install a hash-verified CPython 3.12 Linux x86-64 Pharos wheel bundle."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from urllib.parse import urlsplit
import zipfile

MANIFEST = "manifest.json"
MAX_WHEELS = 80
MAX_WHEEL_BYTES = 80 * 1024 * 1024
MAX_BUNDLE_BYTES = 400 * 1024 * 1024
MAX_UNZIPPED_BYTES = 300 * 1024 * 1024
MAX_MEMBERS = 40_000
MAX_MANIFEST_BYTES = 64 * 1024
WHEEL_NAME = re.compile(r"[A-Za-z0-9_.+-]+\.whl")
SHA = re.compile(r"[0-9a-f]{64}")
BUILD_REQ = "setuptools==80.9.0 --hash=sha256:062d34222ad13e0cc312a4c02d73f059e86a4acbfbdea8f8f76b28c99f306922\n"
PIP = ["-m", "pip", "--isolated", "--disable-pip-version-check", "--no-cache-dir"]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _plain(path: Path) -> bool:
    return stat.S_ISREG(path.lstat().st_mode)


def platform_scope() -> dict:
    libc, version = platform.libc_ver()
    if (platform.system(), platform.machine(), platform.python_implementation(), sys.version_info[:2], libc) != (
        "Linux", "x86_64", "CPython", (3, 12), "glibc",
    ):
        raise ValueError("Bundle tooling currently supports CPython 3.12 on glibc Linux x86-64.")
    return {"system": "Linux", "machine": "x86_64", "python": "3.12", "libc": "glibc", "libc_version": version}


def locked_wheels(lock: Path) -> dict[str, str]:
    entries = tomllib.loads(lock.read_text(encoding="utf-8"))["package"]
    wheels = {}
    for package in entries:
        source = package["source"]
        if package["name"] == "pharos" and source == {"editable": "."}:
            continue
        if source != {"registry": "https://pypi.org/simple"}:
            raise ValueError("Only public PyPI registry packages may enter the bundle.")
        for wheel in package.get("wheels", []):
            url = urlsplit(wheel["url"])
            name = PurePosixPath(url.path).name
            checksum = wheel["hash"].removeprefix("sha256:")
            if (url.scheme, url.netloc, url.query, url.fragment) != ("https", "files.pythonhosted.org", "", ""):
                raise ValueError("Lock contains a wheel URL outside the pinned public registry.")
            if not WHEEL_NAME.fullmatch(name) or not SHA.fullmatch(checksum):
                raise ValueError("Lock contains an unsupported wheel name or hash.")
            if name in wheels and wheels[name] != checksum:
                raise ValueError("Lock contains conflicting hashes for one wheel filename.")
            wheels[name] = checksum
    return wheels


def inspect_wheel(path: Path) -> dict:
    if not WHEEL_NAME.fullmatch(path.name) or not _plain(path):
        raise ValueError(f"Invalid or nonregular wheel: {path.name}")
    size = path.stat().st_size
    if not 0 < size <= MAX_WHEEL_BYTES:
        raise ValueError(f"Wheel byte bound violated: {path.name}")
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if not members or len(members) > MAX_MEMBERS or sum(i.file_size for i in members) > MAX_UNZIPPED_BYTES:
            raise ValueError(f"Wheel archive bounds violated: {path.name}")
        names = set()
        metadata = {"WHEEL": set(), "RECORD": set()}
        for entry in members:
            name = entry.orig_filename.rstrip("/")
            parts = name.split("/")
            mode = stat.S_IFMT(entry.external_attr >> 16)
            if (not name or "\\" in name or "\x00" in name or ":" in name
                    or any(part in {"", ".", ".."} for part in parts)
                    or any(ord(char) < 32 or ord(char) == 127 for char in name)
                    or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
                    or entry.flag_bits & 1 or name in names):
                raise ValueError(f"Unsafe wheel archive member in {path.name}")
            names.add(name)
            if len(parts) == 2 and parts[0].endswith(".dist-info") and parts[1] in metadata:
                metadata[parts[1]].add(parts[0])
        if len(metadata["WHEEL"]) != 1 or metadata["WHEEL"] != metadata["RECORD"]:
            raise ValueError(f"Wheel metadata is missing or ambiguous: {path.name}")
    return {"name": path.name, "size": size, "sha256": digest(path)}


def _run(args: list[str], *, cwd: Path, offline: bool = False) -> None:
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull, SOURCE_DATE_EPOCH="1704067200", PYTHONHASHSEED="0")
    if offline:
        env.update(UV_OFFLINE="1", PIP_NO_INDEX="1", PIP_FIND_LINKS="")
        for name in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            env.pop(name, None)
    subprocess.run(args, cwd=cwd, env=env, check=True, timeout=300)


def prepare(repo: Path, bundle: Path) -> str:
    scope = platform_scope()
    lock = repo / "uv.lock"
    locked = locked_wheels(lock)
    lock_sha = digest(lock)
    bundle.mkdir()
    with tempfile.TemporaryDirectory(prefix="pharos-wheel-build-") as temp:
        stage = Path(temp)
        source = stage / "source"
        source.mkdir()
        for name in ("pyproject.toml", "README.md", "LICENSE", "uv.lock"):
            if not _plain(repo / name):
                raise ValueError(f"Build input is not a regular file: {name}")
            shutil.copyfile(repo / name, source / name)
        package = repo / "pharos"
        if package.is_symlink() or any(path.is_symlink() for path in package.rglob("*")):
            raise ValueError("The Pharos package tree must not contain symlinks.")
        shutil.copytree(package, source / "pharos", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if digest(source / "uv.lock") != lock_sha:
            raise ValueError("The lockfile changed while the build was being staged.")
        req = stage / "runtime.txt"
        constraints = stage / "build.txt"
        constraints.write_text(BUILD_REQ, encoding="ascii")
        _run(["uv", "--no-config", "export", "--locked", "--no-dev", "--no-emit-project", "--no-annotate",
              "--no-header", "--output-file", str(req)], cwd=source)
        # Only a lock with registry package entries (verified above) may be exported.
        _run([sys.executable, *PIP, "download", "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
              "--require-hashes", "--dest", str(bundle), "-r", str(req)], cwd=source)
        _run(["uv", "--no-config", "build", "--wheel", "--python", sys.executable, "--require-build-hashes",
              "--build-constraints", str(constraints), "--out-dir", str(stage)], cwd=source)
        app = list(stage.glob("pharos-*.whl"))
        if len(app) != 1:
            raise ValueError("Build did not produce exactly one Pharos wheel.")
        with app[0].open("rb") as build_wheel, (bundle / app[0].name).open("xb") as target:
            shutil.copyfileobj(build_wheel, target)
    paths = sorted(bundle.iterdir())
    if len(paths) > MAX_WHEELS or sum(path.stat().st_size for path in paths) > MAX_BUNDLE_BYTES:
        raise ValueError("Bundle exceeds its wheel count or byte budget.")
    entries = [inspect_wheel(path) for path in paths]
    for entry in entries:
        if entry["name"] != app[0].name and locked.get(entry["name"]) != entry["sha256"]:
            raise ValueError(f"Dependency does not match the pinned lock: {entry['name']}")
    if digest(lock) != lock_sha:
        raise ValueError("The lockfile changed during the build.")
    manifest = {"format": 1, "platform": scope, "lock_sha256": lock_sha, "project_wheel": app[0].name, "wheels": entries}
    path = bundle / MANIFEST
    path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="ascii")
    return digest(path)



def verify(bundle: Path, manifest_sha: str, lock: Path) -> dict:
    scope = platform_scope()
    path = bundle / MANIFEST
    if (not SHA.fullmatch(manifest_sha) or not _plain(path) or path.stat().st_size > MAX_MANIFEST_BYTES
            or digest(path) != manifest_sha):
        raise ValueError("Manifest does not match the trusted SHA-256.")
    manifest = json.loads(path.read_text(encoding="ascii"))
    if manifest.get("format") != 1 or manifest.get("platform") != scope or manifest.get("lock_sha256") != digest(lock):
        raise ValueError("Bundle format, target platform, or trusted lockfile does not match.")
    project = manifest.get("project_wheel")
    entries = manifest.get("wheels")
    if (not isinstance(project, str) or not re.fullmatch(r"pharos-[0-9][A-Za-z0-9_.+]*-py3-none-any\.whl", project)
            or not isinstance(entries, list) or not 1 <= len(entries) <= MAX_WHEELS):
        raise ValueError("Invalid bundle wheel inventory.")
    names = []
    for entry in entries:
        name = entry.get("name")
        if not isinstance(name, str) or not WHEEL_NAME.fullmatch(name):
            raise ValueError("Malformed wheel filename in manifest.")
        names.append(name)
    if len(set(names)) != len(names) or project not in names or set(names + [MANIFEST]) != {p.name for p in bundle.iterdir()}:
        raise ValueError("Bundle inventory has missing, duplicate or extra artifacts.")
    if sum((bundle / name).lstat().st_size for name in names) > MAX_BUNDLE_BYTES:
        raise ValueError("Bundle exceeds its byte budget.")
    locked = locked_wheels(lock)
    for entry in entries:
        inspected = inspect_wheel(bundle / entry["name"])
        if inspected != entry or entry["name"] != project and locked.get(entry["name"]) != entry["sha256"]:
            raise ValueError(f"Wheel hash or recorded metadata is invalid: {entry['name']}")
    return manifest


def install(bundle: Path, manifest_sha: str, lock: Path, target: Path) -> dict:
    manifest = verify(bundle, manifest_sha, lock)
    target.mkdir()
    with tempfile.TemporaryDirectory(prefix="pharos-no-index-") as temp:
        requirement = Path(temp) / "local-wheels.txt"
        requirements = "".join(f"./{e['name']} --hash=sha256:{e['sha256']}\n" for e in manifest["wheels"])
        requirement.write_text(requirements, encoding="ascii")
        _run([sys.executable, "-m", "venv", str(target)], cwd=bundle, offline=True)
        python = str(target / "bin/python")
        _run([python, *PIP, "install", "--no-index", "--no-deps", "--only-binary=:all:", "--require-hashes",
              "-r", str(requirement)], cwd=bundle, offline=True)
        _run([python, *PIP, "check"], cwd=bundle, offline=True)
        smoke = ("import pharos, mcp, fastapi, pdfplumber; "
                 "from pharos.jobs import JobQueue; "
                 "from pharos.schedule_network import NetworkRequest, assess_network; "
                 "request=NetworkRequest.model_validate({'project_start':'2026-01-05','activities':"
                 "[{'id':'example','duration':1,'source':'offline smoke fixture'}]}); "
                 "assert assess_network(request)['baseline']['finish_boundary'] == '2026-01-06'")
        _run([python, "-I", "-c", smoke], cwd=bundle, offline=True)
    return {"wheels": len(manifest["wheels"]), "status": "no-index-install-and-smoke-passed"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("prepare")
    build.add_argument("bundle", type=Path)
    build.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    for action in ("verify", "install"):
        command = commands.add_parser(action)
        command.add_argument("bundle", type=Path)
        command.add_argument("--manifest-sha", required=True)
        command.add_argument("--lock", required=True, type=Path)
        if action == "install":
            command.add_argument("--venv", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = {"manifest_sha256": prepare(args.repo.resolve(), args.bundle.resolve())}
        elif args.action == "verify":
            verified = verify(args.bundle.resolve(), args.manifest_sha, args.lock.resolve())
            result = {"status": "verified", "wheels": len(verified["wheels"])}
        else:
            result = install(args.bundle.resolve(), args.manifest_sha, args.lock.resolve(), args.venv.resolve())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Offline bundle {args.action} failed: {exc}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
