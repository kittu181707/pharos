"""Build and install a hash-verified CPython 3.12 Linux x86-64 Pharos wheel bundle."""

from __future__ import annotations

import argparse
from collections import deque
from email.parser import BytesParser
from email.policy import default as email_policy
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
MAX_WHEEL_METADATA_BYTES = 2 * 1024 * 1024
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



def _member_headers(archive: zipfile.ZipFile, key: str):
    item = archive.getinfo(key)
    if not 0 < item.file_size <= MAX_WHEEL_METADATA_BYTES or item.is_dir():
        raise ValueError("Invalid wheel metadata member size or type.")
    with archive.open(item) as stream:
        payload = stream.read(MAX_WHEEL_METADATA_BYTES + 1)
    if len(payload) > MAX_WHEEL_METADATA_BYTES:
        raise ValueError("Wheel metadata exceeds the parse limit.")
    return BytesParser(policy=email_policy).parsebytes(payload, headersonly=True)


def _singleton(message, key, *, optional=False):
    candidates = message.get_all(key, [])
    if not candidates and optional:
        return None
    if len(candidates) != 1 or not candidates[0].strip():
        raise ValueError(f"Wheel header {key} is absent, duplicate or empty.")
    return str(candidates[0]).strip()


def _runtime_metadata_check(wheels: list[str], project: str) -> dict:
    """Called only in a clean local bootstrap interpreter; never imports a wheel."""
    from pip._vendor.packaging.markers import default_environment
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.specifiers import SpecifierSet
    from pip._vendor.packaging.tags import parse_tag, sys_tags
    from pip._vendor.packaging.utils import canonicalize_name, canonicalize_version, parse_wheel_filename
    from pip._vendor.packaging.version import Version

    tags = set(sys_tags())
    current_python = Version(platform.python_version())
    env = default_environment()
    inventory = {}
    package_versions = {}
    for raw in wheels:
        wheel = Path(raw)
        try:
            name, filename_version, _, filename_tags = parse_wheel_filename(wheel.name)
            if tags.isdisjoint(filename_tags):
                raise ValueError("Wheel is not compatible with this interpreter's supported tags.")
            if name in inventory:
                raise ValueError("Multiple wheels for the same normalized distribution.")
            with zipfile.ZipFile(wheel) as archive:
                folders = [key.removesuffix("/WHEEL") for key in archive.namelist()
                           if key.count("/") == 1 and key.endswith(".dist-info/WHEEL")]
                if len(folders) != 1:
                    raise ValueError("Wheel has no unambiguous metadata directory.")
                meta = _member_headers(archive, folders[0] + "/METADATA")
                wheel_headers = _member_headers(archive, folders[0] + "/WHEEL")
                if not re.fullmatch(r"1\.[0-9]+", _singleton(wheel_headers, "Wheel-Version")):
                    raise ValueError("Wheel format metadata is not supported.")
                internal_tags = set().union(*(parse_tag(str(t)) for t in wheel_headers.get_all("Tag", [])))
                if internal_tags != filename_tags:
                    raise ValueError("Wheel metadata tags do not agree with its filename.")
                if (canonicalize_name(_singleton(meta, "Name"), validate=True) != name
                        or Version(_singleton(meta, "Version")) != filename_version):
                    raise ValueError("Distribution name/version differs from the wheel filename.")
                folder_name, sep, folder_version = folders[0].removesuffix(".dist-info").rpartition("-")
                if not sep or canonicalize_name(folder_name, validate=True) != name or Version(folder_version) != filename_version:
                    raise ValueError("Metadata directory does not match the wheel filename.")
                python_req = _singleton(meta, "Requires-Python", optional=True)
                if python_req is not None and current_python not in SpecifierSet(python_req):
                    raise ValueError("Requires-Python excludes the target interpreter.")
                reqs = [Requirement(str(req)) for req in meta.get_all("Requires-Dist", [])]
                if any(req.url is not None for req in reqs):
                    raise ValueError("Non-index direct-reference requirement is unsupported.")
                extras = {canonicalize_name(str(extra), validate=True) for extra in meta.get_all("Provides-Extra", [])}
                inventory[name] = (filename_version, reqs, extras)
                package_versions[name] = {
                    "wheel": wheel.name, "version": str(filename_version),
                    "normalized_version": canonicalize_version(filename_version),
                }
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Invalid runtime metadata in {wheel.name}: {exc}") from None

    root, *_ = parse_wheel_filename(project)
    if root != "pharos" or root not in inventory:
        raise ValueError("Missing Pharos distribution.")
    requested: dict[str, set[str]] = {root: {""}}
    visited: dict[str, set[str]] = {}
    todo = deque([root])
    while todo:
        name = todo.popleft()
        _, requirements, _ = inventory[name]
        seen = visited.setdefault(name, set())
        remaining = requested[name] - seen
        if not remaining:
            continue
        seen.update(remaining)
        for req in requirements:
            if req.marker is not None and not any(req.marker.evaluate({**env, "extra": extra}) for extra in remaining):
                continue
            dependency = canonicalize_name(req.name, validate=True)
            if dependency not in inventory:
                raise ValueError(f"Missing runtime dependency {dependency} required by {name}.")
            version, _, provided = inventory[dependency]
            if req.specifier and not req.specifier.contains(version, prereleases=True):
                raise ValueError(f"Bundled version does not satisfy {dependency} required by {name}.")
            new_extras = {canonicalize_name(extra, validate=True) for extra in req.extras}
            if not new_extras <= provided:
                raise ValueError(f"Missing runtime extra on {dependency} required by {name}.")
            targets = requested.setdefault(dependency, {""})
            targets.update(new_extras)
            if targets - visited.get(dependency, set()):
                todo.append(dependency)
    unused = inventory.keys() - requested.keys()
    if unused:
        raise ValueError(f"Bundle contains distributions outside the target runtime dependency graph: {', '.join(sorted(unused))}.")
    return package_versions


def _check_runtime_closure(bundle: Path, names: list[str], project: str, *,
                           export_versions: bool = False) -> dict | None:
    # The verifier itself has no installed third-party prerequisites. Start a
    # throwaway venv using the interpreter's bundled offline ensurepip, then
    # reuse pip's vendored PEP 425/508 parsers rather than hand-parsing tags,
    # markers, and version specifiers. Do not install or import wheel content.
    bundle = bundle.absolute()
    with tempfile.TemporaryDirectory(prefix="pharos-wheel-preflight-") as temp:
        root = Path(temp)
        venv = root / "bootstrap"
        src = str(Path(__file__).resolve())
        _run([sys.executable, "-I", "-m", "venv", str(venv)], cwd=root, offline=True)
        child = ("import json,pathlib,runpy,sys\n"
                 "try:\n"
                 " result=runpy.run_path(sys.argv[1])['_runtime_metadata_check'](sys.argv[4:],sys.argv[2])\n"
                 " if sys.argv[3]: pathlib.Path(sys.argv[3]).write_text(json.dumps(result),encoding='utf-8')\n"
                 "except (ValueError,OSError) as error:\n sys.exit(str(error))")
        report = root / "versions.json"
        try:
            _run([str(venv / "bin/python"), "-I", "-c", child, src, project, str(report) if export_versions else "",
                  *[str(bundle / n) for n in names]], cwd=root, offline=True)
        except subprocess.CalledProcessError:
            raise ValueError("Runtime wheel compatibility or dependency preflight failed.") from None
        return json.loads(report.read_text(encoding="utf-8")) if export_versions else None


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
    _check_runtime_closure(bundle, [entry["name"] for entry in entries], app[0].name)
    manifest = {"format": 1, "platform": scope, "lock_sha256": lock_sha, "project_wheel": app[0].name, "wheels": entries}
    path = bundle / MANIFEST
    path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="ascii")
    return digest(path)



def verify(bundle: Path, manifest_sha: str, lock: Path, *, package_versions: dict | None = None) -> dict:
    scope = platform_scope()
    path = bundle / MANIFEST
    if not SHA.fullmatch(manifest_sha) or not _plain(path):
        raise ValueError("Manifest does not match the trusted SHA-256.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES or hashlib.sha256(raw).hexdigest() != manifest_sha:
        raise ValueError("Manifest does not match the trusted SHA-256.")
    manifest = json.loads(raw.decode("ascii"))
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
    if package_versions is None:
        _check_runtime_closure(bundle, names, project)
    else:
        verified_versions = _check_runtime_closure(bundle, names, project, export_versions=True)
        if not isinstance(verified_versions, dict) or {row["wheel"] for row in verified_versions.values()} != set(names):
            raise ValueError("Could not establish a complete verified package inventory.")
        package_versions.update(verified_versions)
    return manifest



def compare(current: Path, current_sha: str, current_lock: Path,
            candidate: Path, candidate_sha: str, candidate_lock: Path) -> dict:
    """Read-only delta between two trusted and target-compatible wheel bundles."""
    versions: dict[str, dict] = {}
    side_metadata = {}
    side_packages = {}
    for side, bundle, checksum, lock in (
        ("current", current, current_sha, current_lock), ("candidate", candidate, candidate_sha, candidate_lock)
    ):
        versions[side] = {}
        try:
            manifest = verify(bundle, checksum, lock, package_versions=versions[side])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
            raise ValueError(f"{side.capitalize()} bundle could not be verified: {exc}") from None
        entries = {entry["name"]: entry for entry in manifest["wheels"]}
        side_packages[side] = {
            name: {"version": pkg["version"], **entries[pkg["wheel"]]}
            for name, pkg in versions[side].items()
        }
        side_metadata[side] = {
            "manifest_sha256": checksum, "lock_sha256": manifest["lock_sha256"],
            "wheel_count": len(entries), "target_platform": manifest["platform"],
        }

    before, after = side_packages["current"], side_packages["candidate"]
    added = [{"distribution": name, **after[name]} for name in sorted(after.keys() - before.keys())]
    removed = [{"distribution": name, **before[name]} for name in sorted(before.keys() - after.keys())]
    version_changed, same_version_artifact_changed, unchanged = [], [], []
    for name in sorted(before.keys() & after.keys()):
        change = {"distribution": name, "current": before[name], "candidate": after[name]}
        if versions["current"][name]["normalized_version"] != versions["candidate"][name]["normalized_version"]:
            version_changed.append(change)
        elif before[name]["sha256"] != after[name]["sha256"] or before[name]["name"] != after[name]["name"]:
            same_version_artifact_changed.append(change)
        else:
            unchanged.append(name)
    return {
        "status": "verified-read-only-bundle-comparison",
        "current": side_metadata["current"], "candidate": side_metadata["candidate"],
        "lock_changed": side_metadata["current"]["lock_sha256"] != side_metadata["candidate"]["lock_sha256"],
        "added": added, "removed": removed, "version_changed": version_changed,
        "same_version_artifact_changed": same_version_artifact_changed, "unchanged_distributions": unchanged,
        "upgrade_applied": False,
    }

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
    diff = commands.add_parser("compare", help="Verify two trusted bundles and report their read-only package delta.")
    diff.add_argument("current_bundle", type=Path)
    diff.add_argument("candidate_bundle", type=Path)
    for side in ("current", "candidate"):
        diff.add_argument(f"--{side}-manifest-sha", required=True)
        diff.add_argument(f"--{side}-lock", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = {"manifest_sha256": prepare(args.repo.resolve(), args.bundle.resolve())}
        elif args.action == "verify":
            verified = verify(args.bundle.resolve(), args.manifest_sha, args.lock.resolve())
            result = {"status": "verified", "wheels": len(verified["wheels"])}
        elif args.action == "install":
            result = install(args.bundle.resolve(), args.manifest_sha, args.lock.resolve(), args.venv.resolve())
        else:
            result = compare(args.current_bundle.resolve(), args.current_manifest_sha, args.current_lock.resolve(),
                             args.candidate_bundle.resolve(), args.candidate_manifest_sha, args.candidate_lock.resolve())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Offline bundle {args.action} failed: {exc}\n")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
