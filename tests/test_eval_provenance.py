import json

import pytest

from pharos import blind_eval

def test_sealed_eval_refuses_worktree_changes_before_running(monkeypatch):
    monkeypatch.setattr(blind_eval, "source_fingerprint", lambda: {"source_clean": False})
    with pytest.raises(ValueError, match="source must be clean"):
        blind_eval.run("sealed", require_clean=True)


def test_sealed_eval_rejects_changed_labels(monkeypatch, tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    labels = case / "labels.json"
    labels.write_text(json.dumps({"id": "case", "package": "fixture",
                                 "kind": "assess_delivery_risk", "expected": {"line_actions": {"A": "keep_order"}}}),
                      encoding="utf-8")
    monkeypatch.setattr(blind_eval, "source_fingerprint", lambda: {"source_clean": True})

    def run_and_mutate(_directory, _label):
        labels.write_text(labels.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return {"checks": {"action:A": {"expected": "keep_order", "got": "keep_order", "ok": True}}}

    monkeypatch.setattr(blind_eval, "run_scenario", run_and_mutate)
    with pytest.raises(ValueError, match="dataset changed"):
        blind_eval.run("sealed", tmp_path, require_clean=True)
