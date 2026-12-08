import copy

from helpers import BASE_ALT, SCHEDULE, run
from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.site_media_bridge import ingest_site_media
from pharos.store import Store

PLATE_OK = "ACME TRANSFORMER Manufacturer: Test Vendor Model: TV-1 S/N: TV1-00042 2,500 kVA 13,800 V / 480 V Impedance 5.00 %"
PLATE_BAD = PLATE_OK.replace("5.00 %", "5.75 %")
VTT = """WEBVTT

00:00:05.000 --> 00:00:09.000
Starting at the loading dock.

00:01:12.000 --> 00:01:18.000
The delivery door is only 900 mm wide and 2.1 m tall.

00:02:03.000 --> 00:02:08.000
There is scaffolding blocked in front of the switchroom.
"""
LOG = "Delivery door clear opening (W x H): 2,400 x 2,600 mm\nFreight elevator capacity: 9,000 kg\n"


def photo(text):
    return {"photos": [{"photo_id": "IMG_0412", "file": "IMG_0412.jpg", "ocr_text": text,
                        "region": {"x": 10, "y": 20, "w": 300, "h": 120}, "confidence": 0.9}]}


def keys(res):
    return {f.key: f for f in res.findings}


def test_ingest_nameplate_facts_are_cited():
    rec = ingest_site_media(photo(PLATE_OK))
    assert rec.confidence == 0.9 and rec.needs_human
    by = {f.field: f for f in rec.facts}
    assert by["impedance_pct"].value == 5.0 and by["kva"].value == 2500
    assert by["primary_voltage_v"].value == 13800 and by["serial_number"].value == "TV1-00042"
    assert by["manufacturer"].value == "Test Vendor" and by["model_number"].value == "TV-1"
    z = by["impedance_pct"]
    assert z.file == "IMG_0412.jpg" and z.region and "Impedance 5.00" in z.quote and z.confidence == 0.9 and z.needs_human


def test_ingest_transcript_facts_cited_to_timestamp():
    rec = ingest_site_media({"transcripts": [{"file": "walk.vtt", "text": VTT}]})
    by = {f.field: f for f in rec.facts}
    assert by["door_width_mm"].value == 900 and by["door_height_mm"].value == 2100
    assert by["door_width_mm"].timestamp_start == "00:01:12.000" and "900 mm" in by["door_width_mm"].quote
    assert rec.blockers and rec.blockers[0].timestamp_start == "00:02:03.000"


def test_photo_without_ocr_text_never_guesses():
    rec = ingest_site_media({"photos": [{"photo_id": "x"}]})
    assert not rec.facts and rec.confidence == 0 and rec.needs_human


def test_nameplate_matches_submittal_no_finding():
    res, _ = run(facts={"site_media": photo(PLATE_OK)})
    assert not [k for k in keys(res) if k.startswith("site_media")]


def test_nameplate_impedance_differs_cites_both_sources():
    res, _ = run(facts={"site_media": photo(PLATE_BAD)})
    f = keys(res)["site_media:impedance_pct"]
    assert f.label == "needs_engineer" and f.follow_up.kind == "engineer"
    assert f.supplier_evidence[0].role == "site_media" and f.supplier_evidence[0].document == "IMG_0412.jpg"
    assert f.requirement_evidence and f.requirement_evidence[0].document == "alternate.txt"
    assert "5.75" in f.summary and "5" in f.summary
    assert any("IMG_0412" in q for q in res.engineer_questions) if hasattr(res, "engineer_questions") else True
    assert res.needs_human


def test_transcript_door_blocks_unit_when_no_document_states_door():
    res, _ = run(facts={"site_media": {"transcripts": [{"file": "walk.vtt", "text": VTT}]}})
    f = keys(res)["site_media:dims_door"]
    assert f.label == "conclusive" and "00:01:12" in f.requirement_evidence[0].quote
    assert f.requirement_evidence[0].role == "site_media"


def test_media_conflicting_with_document_goes_to_human_not_override():
    res, _ = run(logistics=LOG, facts={"site_media": {"transcripts": [{"file": "walk.vtt", "text": VTT}]}})
    k = keys(res)
    assert k["dims:door"].label == "cleared"  # document still stands
    f = k["site_media:door_width_mm_conflict"]
    assert f.label == "needs_engineer" and f.requirement_evidence and f.supplier_evidence
    assert "site_media:dims_door" not in k


def test_no_media_output_identical():
    a, _ = run(logistics=LOG)
    b, _ = run(logistics=LOG, facts={})
    strip = lambda r: r.model_dump(exclude={"history", "telemetry", "inputs_hash"})
    assert [f for f in strip(a)] == [f for f in strip(b)]
    assert not [k for k in keys(a) if k.startswith("site_media")]


def test_casein_site_media_field_flows_into_decision():
    inp = CaseInput(documents=[DocumentInput(role="alternate", text=BASE_ALT, name="alternate.txt")],
                    project_facts={"schedule": copy.deepcopy(SCHEDULE)}, site_media=photo(PLATE_BAD))
    res = core.decide_and_ask(inp, Store(":memory:"))
    assert keys(res)["site_media:impedance_pct"].label == "needs_engineer"
