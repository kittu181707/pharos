from datetime import date
import hashlib
import json
from pathlib import Path

import pytest

from pharos.procurement_planning import main
from pharos.schedule_network import assess_network
from pharos.schedule_primavera_xer import XERCalendarReview, import_primavera_xer, review_reference

FIXTURE = Path(__file__).with_name("fixtures") / "procurement_synthetic_unstarted.xer"


def review_for(raw):
    ref = review_reference(raw)
    return XERCalendarReview(calendar_id=ref["calendar_id"], calendar_payload_sha256=ref["calendar_payload_sha256"],
                             workday_start_local="08:00", source="Fixture calendar reviewer",
                             calendar={"weekdays": [0, 1, 2, 3, 4], "shutdowns": ["2026-12-09"]})


def test_full_cli_runs_an_original_synthetic_xer_fixture(tmp_path, capsys):
    raw = FIXTURE.read_bytes()
    imported = import_primavera_xer(raw.replace(b"\n", b"\r\n"), FIXTURE.name, review_for(raw))
    assert imported.request.project_start == date(2026, 12, 7)
    assert [task.duration for task in imported.request.activities] == [2, 1, 0]
    assert assess_network(imported.request)["baseline"]["finish_boundary"] == "2026-12-11"
    review = tmp_path / "review.json"
    review.write_text(review_for(raw).model_dump_json(), encoding="utf-8")
    assert main(["primavera-xer", str(FIXTURE), "--reviewed-calendar", str(review)]) == 0
    result = json.loads(capsys.readouterr().out)
    provenance = result["import_provenance"]
    assert provenance["sha256"] == hashlib.sha256(raw).hexdigest()
    assert provenance["tasks"][-1] == {"id": "103", "activity_code": "QA-GATE", "row": 18}
    row = provenance["relationships"][0]["row"]
    assert raw.splitlines()[row - 1].startswith(b"%R\t501")
    assert "TASK line 18 sha256:" in next(a for a in result["baseline"]["activities"] if a["id"] == "103")["sources"][0]


@pytest.mark.parametrize(("old", "new", "match"), [
    (b"PR_FS\t0.0", b"PR_SS\t0.0", "finish-to-start"),
    (b"PR_FS\t0.0", b"PR_FS\t2.0", "zero lag"),
    (b"PR_FS\t0.0", b"PR_FS\t-2.0", "lag"),
    (b"%R\t501\t200\t200", b"%R\t501\t200\t999", "Cross-project"),
    (b"\t12\tSHIP", b"\t34\tSHIP", "alternate activity calendar"),
    (b"\tCA_Project\t", b"\tCA_Rsrc\t", "resource calendars"),
    (b"\tTK_NotStart\t16", b"\tTK_Active\t16", "Progressed"),
    (b"\tTK_NotStart\t16", b"\tTK_NotStart\t17", "whole working days"),
    (b"08:00\t2026-12-07 08:00", b"10:00\t2026-12-07 08:00", "workday boundary"),
    (b"%E\n", b"%R\t89\t200\t101\t30\n%E\n", "Resource tables"),
    (b"%E\n", b"%T\tUNKNOWN\n%F\tid\n%R\t1\n%E\n", "Cannot ignore"),
    (b"%E\n", b"", "Incomplete"),
])
def test_unsupported_input_fails_closed(old, new, match):
    raw = FIXTURE.read_bytes()
    with pytest.raises(ValueError, match=match):
        import_primavera_xer(raw.replace(old, new, 1), FIXTURE.name, review_for(raw))


def test_calendar_payload_hash_and_explicit_character_encoding():
    raw = FIXTURE.read_bytes()
    with pytest.raises(ValueError, match="calendar hash"):
        import_primavera_xer(raw.replace(b"Exceptions", b"OtherExceptions"), FIXTURE.name, review_for(raw))
    windows = raw.replace(b"Staged shipment", "Stagéd shipment".encode("cp1252"))
    with pytest.raises(ValueError, match="encoding"):
        import_primavera_xer(windows, FIXTURE.name, review_for(raw))
    assert import_primavera_xer(windows, FIXTURE.name, review_for(raw), encoding="cp1252").request.activities
