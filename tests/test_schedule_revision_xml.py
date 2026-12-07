import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pharos.schedule_network import Calendar
from pharos.schedule_revision import compare_project_xml_revisions

FIXTURE = Path(__file__).parent / "fixtures" / "procurement_synthetic_unstarted.xml"
PROJECT_GUID = b"11111111-2222-4333-8444-555555555555"
TASK_GUID = b"21111111-2222-4333-8444-555555555555"


def _compare(before, after):
    return compare_project_xml_revisions(
        before, after, before_filename="original.xml", after_filename="revised.xml",
        before_calendar=Calendar(), after_calendar=Calendar(), before_version="R1", after_version="R2",
    )


def test_actual_cli_reports_task_changes_and_keeps_inputs_untouched(tmp_path):
    before = tmp_path / "prior.xml"
    after = tmp_path / "revised.xml"
    prior = FIXTURE.read_bytes()
    changed = prior.replace(b"PT16H0M0S", b"PT24H0M0S", 1).replace(b"<PredecessorUID>12", b"<PredecessorUID>39")
    before.write_bytes(prior)
    after.write_bytes(changed)
    calendar = tmp_path / "review.json"
    calendar.write_text(Calendar().model_dump_json())
    response = subprocess.check_output(
        [sys.executable, "-m", "pharos.schedule_revision", str(before), str(after),
         "--format", "project-xml", "--before-version", "R1", "--after-version", "R2",
         "--before-calendar", str(calendar), "--after-calendar", str(calendar)],
        text=True, cwd=Path(__file__).resolve().parents[1],
    )
    result = json.loads(response)
    assert result["status"] == "review_only"
    assert result["after"]["sha256"] == hashlib.sha256(changed).hexdigest()
    assert [(r["source_id"], r["fields"]) for r in result["changes"]] == [
        ("12", ["working_days"]), ("27", ["predecessor_ids"]),
    ]
    assert result["changes"][0]["after"]["working_days"] == 3
    assert result["changes"][1]["after"]["predecessor_ids"] == ["39"]
    assert result["unchanged_count"] == 1
    assert before.read_bytes() == prior and after.read_bytes() == changed


def test_reports_complete_identity_additions_and_deletions_not_name_heuristics():
    old = FIXTURE.read_bytes()
    new = old.replace(b"<UID>39</UID><GUID>411", b"<UID>44</UID><GUID>511")
    result = _compare(old, new)
    assert [r["source_id"] for r in result["adds"]] == ["44"]
    assert [r["source_id"] for r in result["deletions"]] == ["39"]


def test_missing_project_ancestry_or_mismatch_holds_all_task_comparison():
    original = FIXTURE.read_bytes()
    for candidate in (
        original.replace(b"<GUID>" + PROJECT_GUID + b"</GUID>", b""),
        original.replace(PROJECT_GUID, b"61111111-2222-4333-8444-555555555555", 1),
    ):
        report = _compare(original, candidate.replace(b"PT16H0M0S", b"PT24H0M0S"))
        assert report["status"] == "unresolved_project_identity"
        assert report["changes"] == report["adds"] == report["deletions"] == []


def test_uid_remap_guid_change_or_missing_guid_propagates_a_dependency_hold():
    original = FIXTURE.read_bytes()
    for candidate, expected in (
        (original.replace(b"<UID>12", b"<UID>18").replace(b"<PredecessorUID>12", b"<PredecessorUID>18"),
         "native_guid_retained_but_uid_changed"),
        (original.replace(TASK_GUID, b"61111111-2222-4333-8444-555555555555"), "uid_reused_with_different_guid"),
        (original.replace(b"<GUID>{" + TASK_GUID + b"}</GUID>", b""), "native_task_guid_missing"),
    ):
        report = _compare(original, candidate)
        assert report["status"] == "unresolved_mapping_or_context"
        assert report["unresolved_mappings"][0]["reason"] == expected
        assert report["adds"] == report["deletions"] == []
        assert report["changes"][0]["source_id"] == "27"
        assert "12" in report["changes"][0]["unresolved_predecessor_ids"]


def test_missing_old_task_identity_does_not_confirm_apparent_addition():
    good = FIXTURE.read_bytes()
    old = good.replace(b"<GUID>41111111-2222-4333-8444-555555555555</GUID>", b"")
    new = good.replace(b"<UID>39</UID>", b"<UID>44</UID>")
    result = _compare(old, new)
    assert not result["adds"] and not result["deletions"]
    assert [row["reason"] for row in result["unresolved_mappings"]] == [
        "native_task_guid_missing", "prior_guid_missing_cannot_confirm_addition",
    ]


def test_xml_importer_safety_guards_and_dependency_validation_are_preserved():
    good = FIXTURE.read_bytes()
    missing = good.replace(b"<PredecessorUID>12", b"<PredecessorUID>63")
    cyclic = good.replace(b"<PredecessorUID>12", b"<PredecessorUID>27")
    entity = good.replace(b"<Project", b'<!DOCTYPE Project [<!ENTITY inject "test">]>\n<Project')
    for raw, error in ((missing, "unknown predecessor"), (cyclic, "dependency cycle"),
                       (entity, "document type"), (good.replace(b"<Type>1", b"<Type>0"), "finish-to-start"),
                       (good.replace(b"<UID>39</UID>", b"<UID>27</UID>"), "UIDs must be unique"),
                       (good.replace(b"41111111", b"31111111"), "GUIDs must be unique")):
        with pytest.raises(ValueError, match=error):
            _compare(good, raw)


def test_embedded_calendar_changes_hold_without_native_calendar_interpretation():
    good = FIXTURE.read_bytes()
    result = _compare(good, good.replace(b"Reviewed week", b"Modified native week"))
    assert result["status"] == "unresolved_mapping_or_context"
    assert set(result["project_context_changes"]) == {"embedded_calendar_fingerprint"}
