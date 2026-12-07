import asyncio
import tomllib
from pathlib import Path

import pytest

from pharos import eval_suite, local_speech, local_vision, server, whisper_speech
from pharos.checks import WeekFact
from pharos.persistence import copy_snapshot, verify_checksum
from pharos.schedule import PurchaseOrderLine, ReadyDate, assess_delivery_risk
from pharos.store import Store


def test_snapshot_copy_can_sync_staged_database(tmp_path):
    source = tmp_path / "source.db"
    destination = tmp_path / "snapshot.db"
    Store(str(source)).ensure_case("test-case")

    snapshot = copy_snapshot(source, destination)

    assert snapshot["row_counts"]["cases"] == 1
    assert verify_checksum(destination, snapshot["sha256"]) == snapshot["sha256"]
    assert not list(tmp_path.glob(".pharos-snapshot-*"))


@pytest.mark.parametrize(("tail", "target"), [(4, 3), (4.0, 3.0), (4, None)])
def test_plain_schedule_weeks_are_stated_and_reduce_confidence(tail, target):
    lines = [PurchaseOrderLine(line_id="UPS", baseline=ReadyDate(week=12, source="Order"),
                               proposed=ReadyDate(week=9, source="Vendor reply"))]
    sourced = assess_delivery_risk(lines, WeekFact(value=4, source="Schedule"),
                                  recovery_target_weeks=WeekFact(value=3, source="Milestone") if target else None)
    stated = assess_delivery_risk(lines, tail, recovery_target_weeks=target)

    assert stated.baseline.milestone_week == 16
    assert stated.potential_recovery_weeks == 3
    assert stated.recovery_target_status == ("met_on_stated_dates" if target else None)
    assert stated.post_handoff_weeks.value == 4
    assert "no source supplied" in stated.post_handoff_weeks.source
    if target:
        assert stated.recovery_target_weeks.value == 3
        assert "no source supplied" in stated.recovery_target_weeks.source
    assert stated.confidence < sourced.confidence


def test_eval_smoke_tests_every_registered_tool(monkeypatch):
    monkeypatch.setenv("PHAROS_DB", ":memory:")
    registered = {tool.name for tool in asyncio.run(server.mcp.list_tools())}

    report = eval_suite.evaluate_all_tools()

    assert {item.tool for item in report.results} == registered
    assert report.total_tools == report.passed_tools == len(registered), [
        item for item in report.results if not item.passed
    ]


def test_optional_media_extras_and_unavailable_install_hints(monkeypatch):
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    extras = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    assert any(dep.startswith("pocketsphinx==") for dep in extras["speech"])
    assert any(dep.startswith("pywhispercpp>=") for dep in extras["speech"])
    assert any(dep.startswith("mediapipe==") for dep in extras["vision"])

    monkeypatch.setattr(local_speech, "find_spec", lambda _: None)
    monkeypatch.delenv("PHAROS_WHISPER_CLI", raising=False)
    for transcribe in (local_speech.transcribe_audio, whisper_speech.transcribe_whisper_audio):
        result = transcribe(b"ID3\x00", "mp3")
        assert result.status == "unavailable"
        assert result.install_hint == 'python -m pip install ".[speech]"'

    engine = local_vision._engine(local_vision.OBJECT_MODEL, "unavailable")
    assert engine["install_hint"] == 'python -m pip install ".[vision]"'
