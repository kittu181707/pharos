import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from pharos.schedule_primavera_xer import XERCalendarReview, import_primavera_xer, review_reference
from pharos.schedule_revision import compare_xer_revisions

FIXTURE = Path(__file__).parent / "fixtures" / "procurement_synthetic_unstarted.xer"


def _read():
    return FIXTURE.read_bytes().replace(b"\\t", b"\t")


def _calendar(raw, **calendar):
    record = review_reference(raw)
    return XERCalendarReview(calendar_id=record["calendar_id"], calendar_payload_sha256=record["calendar_payload_sha256"],
                             workday_start_local="08:00", source="Planner-reviewed five-day calendar",
                             calendar=calendar)


def _cmp(old, new, **kwargs):
    return compare_xer_revisions(
        import_primavera_xer(old, "before.xer", _calendar(old)),
        import_primavera_xer(new, "after.xer", _calendar(new, **kwargs)),
        before_version="approval-1", after_version="approval-2",
    )


def _edit_first(raw, prefix, field, updated):
    return b"\n".join(row.replace(field, updated, 1)
                      if row.startswith(prefix) else row for row in raw.split(b"\n"))


def test_cli_reports_add_delete_and_changes_without_applying_revisions(tmp_path):
    old = _read()
    new = _edit_first(old, b"%R\t101\t200", b"\t16\t", b"\t24\t")
    # Keep the task UID and code for 102, but remove its predecessor; replace
    # independent work under a completely new ID and code, not a guessed remap.
    new = b"\n".join(row for row in new.split(b"\n") if not row.startswith((b"%R\t501\t200", b"%R\t502\t200")))
    new = _edit_first(new, b"%R\t103\t200", b"\t103\t", b"\t105\t")
    new = _edit_first(new, b"%R\t105\t200", b"\tQA-GATE\t", b"\tINSPECT\t")
    before, after = tmp_path / "before.xer", tmp_path / "after.xer"
    before.write_bytes(old)
    after.write_bytes(new)
    review = tmp_path / "calendar.json"
    review.write_text(_calendar(old).model_dump_json())
    result = subprocess.check_output([
        sys.executable, "-m", "pharos.schedule_revision", str(before), str(after),
        "--before-version", "R1", "--after-version", "R2", "--before-calendar", str(review), "--after-calendar", str(review),
    ], text=True, cwd=Path(__file__).resolve().parents[1])
    report = json.loads(result)
    assert report["status"] == "review_only"
    assert report["after"]["sha256"] == hashlib.sha256(new).hexdigest()
    assert [row["source_id"] for row in report["adds"]] == ["105"]
    assert [row["source_id"] for row in report["deletions"]] == ["103"]
    assert [row["fields"] for row in report["changes"]] == [["working_days"], ["predecessor_ids"]]
    assert report["changes"][0]["after"]["working_days"] == 3
    assert report["changes"][1]["before"]["predecessor_ids"] == ["101"]
    assert before.read_bytes() == old and after.read_bytes() == new


def test_retained_code_with_new_id_is_unresolved_and_blocks_safe_predecessor_mapping():
    old = _read()
    new = _edit_first(old, b"%R\t101\t200", b"\t101\t", b"\t999\t")
    new = _edit_first(new, b"%R\t501\t200", b"\t101\t", b"\t999\t")
    report = _cmp(old, new)
    assert report["status"] == "unresolved_mapping_or_context"
    assert not report["adds"] and not report["deletions"]
    assert report["unresolved_mappings"][0]["reason"] == "activity_code_retained_but_source_id_changed"
    assert report["changes"][0]["unresolved_predecessor_ids"] == ["101", "999"]


def test_retained_id_with_replaced_code_is_unresolved_even_with_identical_dependencies():
    old = _read()
    new = _edit_first(old, b"%R\t101\t200", b"\tPO-A\t", b"\tREUSED\t")
    report = _cmp(old, new)
    assert report["unresolved_mappings"][0]["reason"] == "source_id_retained_but_activity_code_changed"
    assert report["changes"][0]["fields"] == []
    assert report["changes"][0]["unresolved_predecessor_ids"] == ["101"]


def test_project_mismatch_and_review_calendar_changes_flag_unresolved():
    old = _read()
    new = b"\n".join(b"\t".join(b"300" if field == b"200" else field for field in row.split(b"\t"))
                      for row in old.split(b"\n"))
    mismatch = _cmp(old, new)
    assert mismatch["status"] == "unresolved_project_identity"
    assert mismatch["project_context_changes"]["project_id"] == {"before": "200", "after": "300"}
    assert not mismatch["changes"] and not mismatch["adds"] and not mismatch["deletions"]
    context = _cmp(old, old, shutdowns=["2026-12-08"])
    assert context["status"] == "unresolved_mapping_or_context"
    assert context["project_context_changes"]["shutdowns"] == {"before": [], "after": ["2026-12-08"]}


def test_input_task_row_order_does_not_create_false_revisions_and_cycles_are_rejected():
    old = _read()
    rows = old.split(b"\n")
    first = next(i for i, row in enumerate(rows) if row.startswith(b"%R\t101\t200"))
    rows[first], rows[first + 1] = rows[first + 1], rows[first]
    reordered = _cmp(old, b"\n".join(rows))
    assert not reordered["changes"]
    assert reordered["unchanged_count"] == 3
    cycle = _edit_first(old, b"%R\t501\t200", b"\t101\t", b"\t103\t")
    with pytest.raises(ValueError, match="after schedule contains a dependency cycle"):
        _cmp(old, cycle)
