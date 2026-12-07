import base64

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.rc_records import LinkRequest, link_procurement_records


def _row(system, tag=None, serial=None, model=None):
    return {"record_id": "19", "system": system, "source": f"{system} register line 7",
            "equipment_tag": tag, "serial_number": serial, "model_number": model}


def test_transitive_conflict_is_not_a_merge_even_on_two_strong_anchors():
    data = [_row("ERP", "G-42", model="A"), _row("Spec", "G-42", "0016"),
            _row("Site inspection", "G-43", "0016", "B")]
    a = link_procurement_records(LinkRequest.model_validate({"scope": "building E", "records": data}))
    b = link_procurement_records(LinkRequest.model_validate({"scope": "building E", "records": data[::-1]}))
    assert [(g.status, g.conflicts) for g in a.groups] == [(g.status, g.conflicts) for g in b.groups]
    g, = a.groups
    assert g.status == "conflict" and g.evidence_matches_total == 2
    assert {frozenset((e.left_source, e.right_source)) for e in g.evidence} == {
        frozenset(("ERP register line 7", "Spec register line 7")),
        frozenset(("Spec register line 7", "Site inspection register line 7")),
    }
    assert a.needs_human and a.decision_confidence is None and len(g.conflicts) == 2


def test_similar_model_alone_does_not_link_and_duplicate_system_record_is_rejected():
    req = {"scope": "test", "records": [_row("Bid", model="BB-77"), _row("Submittal", model="BB-77")]}
    with TestClient(app) as client:
        r = client.post("/api/tools/link-procurement-records", json=req)
        assert r.status_code == 200
        assert all(g["status"] == "unlinked" and not g["evidence"] for g in r.json()["groups"])
        r = client.post("/api/tools/link-procurement-records", json={**req, "records": [_row("Bid"), _row("Bid")]})
        assert r.status_code == 422


def test_schedule_import_refuses_dangling_logic_but_preserves_uploaded_digest():
    xml = """<Project xmlns='http://schemas.microsoft.com/project'>
<MinutesPerDay>480</MinutesPerDay><StartDate>2026-12-07T08:00:00</StartDate>
<Tasks><Task><UID>1</UID><Duration>PT8H</Duration>
<PredecessorLink><PredecessorUID>8</PredecessorUID><Type>1</Type></PredecessorLink>
</Task></Tasks></Project>"""
    with TestClient(app) as client:
        r = client.post("/api/tools/import-project-schedule", json={
            "filename": "project.xml", "content_base64": base64.b64encode(xml.encode()).decode(),
            "reviewed_calendar": {"weekdays": [0, 1, 2, 3, 4]},
            "calendar_source": "reviewed calendar, sheet 5",
        })
        assert r.status_code == 200
        out = r.json()
        assert out["status"] == "unsupported_or_invalid" and out["network"] is None
        assert len(out["source"]["sha256"]) == 64 and out["needs_human"]
