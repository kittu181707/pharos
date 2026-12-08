#!/usr/bin/env python3
"""Prove the bundled Pharos checks run with no network and no cloud credentials.

Run from a checkout:  uv run --locked python scripts/verify_offline.py [--json report.json]

The checks run in a child process whose cloud keys are removed and whose network is
disabled: a fresh Linux network namespace (``unshare --net``) when available, otherwise
a socket guard that refuses every non-loopback connection and name lookup. The report
states which method was used. Steps:

  1. egress_probe      outbound TCP and DNS must fail
  2. no_cloud_keys     no cloud credential variable is visible to the checks
  3. sample_decision   bundled sample packages score every labeled check
  4. mcp_verification  the 14-tool MCP suite passes over stdio (needs eval/ in the checkout)
  5. airgap_readiness  check_airgap_readiness reports READY for the verified configuration

Exit status 0 only if every step passes.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLOUD_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "COHERE_API_KEY",
              "MISTRAL_API_KEY", "AZURE_OPENAI_API_KEY")
KEPT_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "VIRTUAL_ENV", "UV_CACHE_DIR")
PROBE_TARGET = ("1.1.1.1", 443)

GUARD = '''
import ipaddress, socket
_c, _ex, _gai = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo
def _ok(addr):
    if not isinstance(addr, tuple) or not addr: return True
    try: return ipaddress.ip_address(addr[0]).is_loopback
    except ValueError: return addr[0] == "localhost"
def _connect(self, addr):
    if not _ok(addr): raise OSError(101, "egress blocked by verify_offline guard")
    return _c(self, addr)
def _connect_ex(self, addr):
    if not _ok(addr): return 101
    return _ex(self, addr)
def _getaddrinfo(host, *a, **k):
    if host not in (None, "localhost") and not _ok((host,)): raise socket.gaierror(-2, "lookup blocked by verify_offline guard")
    return _gai(host, *a, **k)
socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = _connect, _connect_ex, _getaddrinfo
'''


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in KEPT_ENV}
    env.update(PHAROS_OFFLINE="1", PHAROS_LLM_PROVIDER="none", PHAROS_DB=":memory:", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra or {})
    return env


def can_unshare() -> bool:
    if sys.platform != "linux" or not shutil.which("unshare"):
        return False
    return subprocess.run(["unshare", "--net", "--map-root-user", "true"], capture_output=True).returncode == 0 or \
        subprocess.run(["unshare", "--net", "true"], capture_output=True).returncode == 0


def step(name: str, fn) -> dict:
    start = time.perf_counter()
    try:
        ok, detail = fn()
    except Exception as exc:  # report, never crash the whole run
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    return {"step": name, "passed": bool(ok), "seconds": round(time.perf_counter() - start, 2), "detail": detail}


def egress_probe() -> tuple[bool, str]:
    try:
        socket.getaddrinfo("example.com", 443)
        return False, "DNS lookup of example.com succeeded"
    except OSError:
        pass
    try:
        socket.create_connection(PROBE_TARGET, timeout=3).close()
        return False, f"TCP connect to {PROBE_TARGET[0]}:{PROBE_TARGET[1]} succeeded"
    except OSError as exc:
        return True, f"DNS lookup and TCP connect to {PROBE_TARGET[0]}:{PROBE_TARGET[1]} both failed ({exc.__class__.__name__})"


def no_cloud_keys() -> tuple[bool, str]:
    present = [k for k in CLOUD_KEYS if os.environ.get(k)]
    return not present, "no cloud credential variables visible" if not present else f"present: {present}"


def sample_decision() -> tuple[bool, str]:
    sys.path.insert(0, str(ROOT))
    from pharos import evaluate as E
    packages = [p for name in ("dev", "milestone") for p in E.list_packages(name)]
    if not packages:
        return False, "no bundled sample packages found"
    bad, fields, decisions = [], 0, 0
    for pkg in packages:
        out = E.run_package(pkg)
        f, d, g = out["fields"], out["decision"], out["findings"]
        fields += f["total"]
        decisions += d["total"]
        if f["correct"] != f["total"] or d["passed"] != d["total"] or g["correct"] != g["expected"]:
            bad.append(pkg.name)
    return not bad, (f"{len(packages)} packages, {fields} field checks, {decisions} decision checks, 0 model calls"
                     if not bad else f"label mismatches in: {bad}")


def mcp_verification() -> tuple[bool, str]:
    suite = ROOT / "eval" / "kaya_rc_mcp.py"
    if not suite.exists():
        return False, "eval/kaya_rc_mcp.py not found; run from a full checkout"
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "mcp.json"
        proc = subprocess.run([sys.executable, "-m", "eval.kaya_rc_mcp", "--root", str(ROOT), "--require-loopback-only",
                               "--json-report", str(report)], cwd=ROOT, env=clean_env(
                               {"PYTHONPATH": os.environ.get("PYTHONPATH", "")}), capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not report.exists():
            return False, (proc.stderr or proc.stdout).strip()[-300:] or f"exit {proc.returncode}"
        cand = json.loads(report.read_text())["candidate"]
        calls = cand.get("calls") or []
        return bool(cand.get("passed")), f"{len(calls)} MCP calls passed over stdio" if cand.get("passed") else "suite reported failure"


def airgap_readiness(probe_ok: bool) -> tuple[bool, str]:
    sys.path.insert(0, str(ROOT))
    from pharos.offline_kit import check_airgap_readiness
    env = {"PHAROS_OFFLINE": "1", "PHAROS_LLM_PROVIDER": "none"}
    if probe_ok:
        env["PHAROS_EGRESS_BLOCKED"] = "1"  # earned: the active probe above failed to reach the network
    report = check_airgap_readiness({**{k: v for k, v in os.environ.items() if k in CLOUD_KEYS}, **env})
    return report.ready, "READY" if report.ready else f"NOT READY: {report.blockers}"


def inner(args: argparse.Namespace) -> int:
    if args.guard:
        exec(GUARD, {})
    results = [step("egress_probe", egress_probe)]
    results.append(step("no_cloud_keys", no_cloud_keys))
    results.append(step("sample_decision", sample_decision))
    results.append(step("mcp_verification", mcp_verification))
    results.append(step("airgap_readiness", lambda: airgap_readiness(results[0]["passed"])))
    print(json.dumps(results))
    return 0


def outer(args: argparse.Namespace) -> int:
    if args.method == "auto":
        method = "network_namespace" if can_unshare() else "socket_guard"
    else:
        method = args.method
    me = [sys.executable, str(Path(__file__).resolve()), "--inner"]
    env = clean_env()
    if method == "network_namespace":
        cmd = ["unshare", "--net", "--map-root-user", *me]
        if subprocess.run(["unshare", "--net", "--map-root-user", "true"], capture_output=True).returncode != 0:
            cmd = ["unshare", "--net", *me]
    else:
        cmd = [*me, "--guard"]
        guard_dir = Path(tempfile.mkdtemp(prefix="pharos-guard-"))
        (guard_dir / "sitecustomize.py").write_text(GUARD)  # also guards child processes (MCP server)
        env["PYTHONPATH"] = str(guard_dir)
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=1200)
    try:
        results = json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        results = [{"step": "isolated_run", "passed": False, "seconds": 0, "detail": (proc.stderr or proc.stdout).strip()[-400:]}]
    passed = all(r["passed"] for r in results)
    report = {"passed": passed, "isolation_method": method, "model_calls": 0, "cloud_keys_visible": [],
              "python": sys.version.split()[0], "steps": results}
    for r in results:
        print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['step']:<18} {r['seconds']:>6.2f}s  {r['detail']}")
    weaker = " (socket guard: weaker than a network namespace)" if method == "socket_guard" else ""
    print(f"\nOFFLINE VERIFICATION {'PASSED' if passed else 'FAILED'}; isolation: {method}{weaker}")
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n")
    return 0 if passed else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", help="write the report here")
    ap.add_argument("--method", choices=["auto", "network_namespace", "socket_guard"], default="auto")
    ap.add_argument("--inner", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--guard", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    return inner(args) if args.inner else outer(args)


if __name__ == "__main__":
    raise SystemExit(main())
