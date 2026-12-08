"""Run three selected non-security arithmetic mutants in disposable source copies."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Mutation:
    name: str
    path: str
    original: str
    replacement: str


MUTATIONS = (
    Mutation("elevator-rejects-exact-limit", "pharos/checks.py",
             "elif gross > limit_kg.value:", "elif gross >= limit_kg.value:"),
    Mutation("elevator-ignores-rigging", "pharos/checks.py",
             "gross = section_kg.value + additional_load_kg.value", "gross = section_kg.value"),
    Mutation("penalty-ignores-flat-cap", "pharos/exposure.py",
             "return min(total, term.cap) if isinstance(term, CappedDelayTerm) else total", "return total"),
)
SELECTORS = ("tests/test_checks.py", "tests/test_exposure.py", "tests/test_contract_exposure_properties.py")


def apply_mutation(source: str, mutation: Mutation) -> str:
    if source.count(mutation.original) != 1:
        raise ValueError(f"Mutation anchor is no longer unique: {mutation.name}")
    changed = source.replace(mutation.original, mutation.replacement)
    compile(changed, mutation.path, "exec")
    return changed


def _run_tests(workspace: Path) -> dict:
    report = workspace / "mutation-junit.xml"
    report.unlink(missing_ok=True)
    with tempfile.TemporaryFile() as output:
        process = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
             "--basetemp", str(workspace / "pytest-tmp"), "--junitxml", str(report), *SELECTORS],
            cwd=workspace, env={**os.environ, "PYTHONPATH": str(workspace), "PYTHONDONTWRITEBYTECODE": "1",
                                "PYTEST_ADDOPTS": ""},
            stdout=output, stderr=subprocess.STDOUT, timeout=90, check=False,
        )
    if not report.is_file():
        return {"status": "runner_error", "exit_code": process.returncode}
    suites = list(ElementTree.parse(report).getroot().iter("testsuite"))
    outcomes = {
        key: sum(int(suite.attrib.get(key, "0")) for suite in suites)
        for key in ("tests", "failures", "errors", "skipped")
    }
    status = "runner_error"
    if not outcomes["errors"] and outcomes["tests"] > outcomes["skipped"]:
        if process.returncode == 0 and not outcomes["failures"]:
            status = "passed"
        if process.returncode == 1 and outcomes["failures"]:
            status = "test_failed"
    return {"status": status, "exit_code": process.returncode, **outcomes}


def run(root: Path = ROOT) -> dict:
    with tempfile.TemporaryDirectory(prefix="pharos-mutation-") as temp:
        workspace = Path(temp)
        for name in ("pharos", "tests"):
            shutil.copytree(root / name, workspace / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("samples", "data", "eval", "examples", "schemas"):
            if os.name == "nt":
                shutil.copytree(root / name, workspace / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                (workspace / name).symlink_to(root / name, target_is_directory=True)
        shutil.copy2(root / "pyproject.toml", workspace / "pyproject.toml")
        baseline = _run_tests(workspace)
        results = []
        if baseline["status"] == "passed":
            for mutation in MUTATIONS:
                path = workspace / mutation.path
                original = path.read_bytes()
                changed = apply_mutation(original.decode("utf-8"), mutation).encode()
                try:
                    path.write_bytes(changed)
                    outcome = _run_tests(workspace)
                finally:
                    path.write_bytes(original)
                classification = {"passed": "survived", "test_failed": "killed"}.get(
                    outcome["status"], "invalid",
                )
                results.append({"mutation": mutation.name, "source": mutation.path,
                                "baseline_sha256": hashlib.sha256(original).hexdigest(),
                                "mutated_sha256": hashlib.sha256(changed).hexdigest(),
                                "classification": classification, **outcome})
        return {"scope": "selected_arithmetic_mutation_smoke", "baseline": baseline,
                "selected_tests": list(SELECTORS), "mutations": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args(argv)
    try:
        result = run()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0 if result["mutations"] and all(row["classification"] == "killed" for row in result["mutations"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
