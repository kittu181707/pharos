from pathlib import Path
import sys

import pytest

from eval.decision_branch_footprint import _inventory, audit


def test_static_conditional_inventory_distinguishes_both_edges():
    code = compile("def f(x):\n    if x:\n        return 1\n    return 0\n", "/tmp/fixture.py", "exec")
    parts = [edges for edges in _inventory(code).values() if edges]
    assert len(parts) == 1
    edges, = parts
    assert len(edges) == 2
    assert len({offset for offset, _ in edges}) == 1
    assert set(edges.values()) == {2}


@pytest.mark.skipif(sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12),
                    reason="The optional bytecode report currently supports CPython 3.12.")
def test_real_monitor_reports_unexecuted_edge(tmp_path, monkeypatch):
    folder = Path(tmp_path)
    (folder / "branch_fixture.py").write_text("def choose(x):\n    if x:\n        return 2\n    return 3\n")
    (folder / "test_monitor_fixture.py").write_text("from branch_fixture import choose\ndef test_yes():\n    assert choose(True) == 2\n")
    monkeypatch.syspath_prepend(str(folder))
    result = audit(folder, ("branch_fixture.py",), ("test_monitor_fixture.py",))
    row, = result["modules"]
    assert row["observed"] == 1
    assert row["counted"] == 2
    assert row["largest_unseen_line_counts"] == [{"line": 2, "unseen_edges": 1}]
