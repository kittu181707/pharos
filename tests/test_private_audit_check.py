import json
import subprocess
import sys

import pytest

from scripts.check_private_audit import summarize


def _event(num, phase, status=None, **edit):
    return dict(schema=1, request=f"{num:032x}", principal_sha256="a" * 64,
                method="POST", operation="cases", phase=phase, status=status, at="2026-12-07T00:00:00+00:00") | edit


def _write(path, events):
    path.write_text("".join(json.dumps(event) + "\n" for event in events))


def test_cli_reports_redacted_missing_and_unknown_outcomes(tmp_path):
    path = tmp_path / "closed.jsonl"
    _write(path, [_event(1, "admitted"), _event(2, "admitted"), _event(2, "finished", 201),
                  _event(3, "admitted"), _event(3, "finished")])
    run = subprocess.run([sys.executable, "-m", "scripts.check_private_audit", str(path)], capture_output=True, text=True)
    assert run.returncode == 1
    result = json.loads(run.stdout)
    assert result["admitted"] == 3
    assert result["finished_with_status"] == 1
    assert result["finished_without_status"] == 1
    assert result["outcome_missing"] == 1
    assert result["status_counts"] == {"201": 1}
    assert "a" * 64 not in run.stdout


@pytest.mark.parametrize("tail", [
    _event(2, "finished", 200),
    _event(1, "finished", 200, operation="upload"),
    _event(1, "admitted"),
])
def test_pair_errors_are_refused(tmp_path, tail):
    path = tmp_path / "closed.jsonl"
    _write(path, [_event(1, "admitted"), tail])
    with pytest.raises(ValueError, match="outcome|admission"):
        summarize(path)


def test_no_report_when_event_is_invalid_or_cut_off(tmp_path):
    path = tmp_path / "closed.jsonl"
    path.write_bytes(b'{"truncated":')
    with pytest.raises(ValueError, match="incomplete"):
        summarize(path)
    _write(path, [_event(1, "admitted", note="sensitive fixture value")])
    with pytest.raises(ValueError, match="invalid audit event") as raised:
        summarize(path)
    assert "sensitive fixture value" not in str(raised.value)


def test_duplicate_json_key_is_rejected_without_echo(tmp_path):
    path = tmp_path / "closed.jsonl"
    row = json.dumps(_event(1, "admitted"))
    path.write_text(row[:-1] + ', "phase": "finished"}\n')
    with pytest.raises(ValueError, match="invalid audit event"):
        summarize(path)
