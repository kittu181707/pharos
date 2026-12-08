"""Measure selected decision modules' conditional edges on CPython 3.12."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import redirect_stdout
import dis
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import CodeType

ROOT = Path(__file__).resolve().parents[1]
FILES = ("pharos/compare.py", "pharos/decide.py", "pharos/exposure.py", "pharos/vendors.py")
TESTS = ("tests/test_check_submittal.py", "tests/test_screen_decide.py", "tests/test_exposure.py",
         "tests/test_recovery_unsupported_credits.py", "tests/test_vendors.py",
         "tests/test_vendor_credential_conflicts.py")
_TOOL = 4


def _conditional(opname: str) -> bool:
    return opname.startswith(("POP_JUMP_", "JUMP_IF_"))


def _key(code: CodeType) -> tuple[str, int, str]:
    return code.co_qualname, code.co_firstlineno, hashlib.sha256(code.co_code + code.co_linetable).hexdigest()


def _edges(code: CodeType) -> dict:
    """Enumerate fall-through and jump-target edges for selected opcodes only."""
    record = {}
    instructions = list(dis.get_instructions(code))
    for i, item in enumerate(instructions[:-1]):
        if _conditional(item.opname) and isinstance(item.argval, int):
            line = item.positions.lineno if item.positions is not None else None
            record[(item.offset, item.argval)] = line
            record[(item.offset, instructions[i + 1].offset)] = line
    return record


def _inventory(code: CodeType) -> dict:
    index = {}
    stack = [code]
    while stack:
        current = stack.pop()
        key = _key(current)
        existing = index.setdefault(key, {})
        existing.update(_edges(current))
        stack.extend(child for child in current.co_consts if isinstance(child, CodeType))
    return index


def audit(root: Path, source_files: tuple[str, ...], tests: tuple[str, ...], *, unseen_limit: int = 10) -> dict:
    if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise RuntimeError("This conditional-opcode audit is defined only for CPython 3.12.")
    if not 0 <= unseen_limit <= 100:
        raise ValueError("Limit unseen source lines to 0–100 per module.")
    import pytest

    root = root.resolve()
    indexed = {}
    sources = {}
    for file in source_files:
        path = str(root / file)
        data = Path(path).read_bytes()
        indexed[path] = _inventory(compile(data, path, "exec", dont_inherit=True, optimize=sys.flags.optimize))
        sources[path] = (file, hashlib.sha256(data).hexdigest())
    resolved = {}
    observed = {file: set() for file in indexed}
    mismatched = set()
    monitoring = sys.monitoring
    if monitoring.get_tool(_TOOL) is not None:
        raise RuntimeError("Monitoring slot 4 is in use; start this audit in a fresh process.")

    def branch(code, offset, destination):
        filename = code.co_filename
        if filename not in indexed:
            return
        if code not in resolved:
            key = _key(code)
            resolved[code] = key, indexed[filename].get(key)
            if key not in indexed[filename]:
                mismatched.add(filename)
        key, known = resolved[code]
        if known and (offset, destination) in known:
            observed[filename].add((key, offset, destination))

    monitoring.use_tool_id(_TOOL, "pharos-conditional-edges")
    try:
        monitoring.register_callback(_TOOL, monitoring.events.BRANCH, branch)
        monitoring.set_events(_TOOL, monitoring.events.BRANCH)
        with TemporaryDirectory(prefix="pharos-branch-pytest-") as basetemp, redirect_stdout(sys.stderr):
            status = int(pytest.main([
                "-q", "-p", "no:cacheprovider", "--basetemp", basetemp, *[str(root / t) for t in tests],
            ]))
    finally:
        monitoring.set_events(_TOOL, 0)
        monitoring.register_callback(_TOOL, monitoring.events.BRANCH, None)
        monitoring.free_tool_id(_TOOL)
    if status:
        raise RuntimeError(f"Selected test suite failed with pytest exit code {status}; no coverage claim.")
    if mismatched:
        raise RuntimeError("Running decision module bytecode did not match the scanned source; no coverage claim.")
    rows = []
    for path, index in indexed.items():
        file, digest = sources[path]
        scanned = 0
        unseen_lines: Counter = Counter()
        for key, edges in index.items():
            for (offset, destination), line in edges.items():
                scanned += 1
                if line is not None and (key, offset, destination) not in observed[path]:
                    unseen_lines[line] += 1
        seen = len(observed[path])
        rows.append({
            "source": file, "sha256": digest, "observed": seen, "counted": scanned,
            "observed_fraction": seen / scanned if scanned else None,
            "largest_unseen_line_counts": [
                {"line": line, "unseen_edges": count}
                for line, count in sorted(unseen_lines.items(), key=lambda x: (-x[1], x[0]))[:unseen_limit]
            ],
        })
    return {
        "scope": "CPython 3.12 conditional bytecode edges; selected tests in this process only",
        "tests": list(tests), "modules": rows,
        "limitations": [
            "Excludes loop iteration, exceptions, subprocesses and other modules.",
            "Execution is not behavioral correctness, independent labels or complete source-level branch coverage.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unseen-limit", type=int, default=10)
    args = parser.parse_args(argv)
    try:
        result = audit(ROOT, FILES, TESTS, unseen_limit=args.unseen_limit)
    except (ValueError, RuntimeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
