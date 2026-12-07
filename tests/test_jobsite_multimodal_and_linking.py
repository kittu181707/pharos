"""Tests for pharos.multimodal and pharos.record_linking."""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from pharos.multimodal import (
    ingest_jobsite_audio,
    ingest_jobsite_photo,
    ingest_jobsite_video,
)
from pharos.record_linking import (
    ExternalRecord,
    link_records,
    normalize_tag,
    normalize_vendor,
    record_from_observation,
)


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (320, 240), with_exif: bool = False) -> bytes:
    img = Image.new("RGB", size, color=(20, 40, 60))
    buf = io.BytesIO()
    if with_exif and fmt == "JPEG":
        exif = img.getexif()
        exif[271] = "TestCam"  # Make
        exif[272] = "SiteCam-X1"  # Model
        img.save(buf, format=fmt, exif=exif)
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


def test_photo_zero_fabrication_without_hook(tmp_path: Path) -> None:
    img_path = tmp_path / "nameplate.png"
    img_path.write_bytes(_make_image_bytes("PNG", (640, 480)))

    res = ingest_jobsite_photo(img_path)

    assert res.source_type == "photo"
    assert res.image_metadata is not None
    assert res.image_metadata.format == "PNG"
    assert res.image_metadata.width == 640
    assert res.image_metadata.height == 480
    assert res.needs_human_review is True
    assert len(res.observations) == 1
    obs = res.observations[0]
    assert obs.category == "unreadable"
    assert obs.confidence == 0.0
    assert obs.needs_human is True
    assert obs.verbatim_quote == ""
    assert obs.sha256 == res.sha256


def test_photo_corrupt_bytes_handled_gracefully() -> None:
    res = ingest_jobsite_photo(b"not-an-image-at-all", filename="corrupt.jpg")
    assert res.needs_human_review is True
    assert res.image_metadata is not None
    assert res.image_metadata.readable is False
    assert res.observations[0].category == "unreadable"
    assert res.observations[0].needs_human is True
    assert res.observations[0].confidence == 0.0


def test_photo_with_exif_and_ocr_hook_extracts_nameplate_and_clearance() -> None:
    jpg_bytes = _make_image_bytes("JPEG", (800, 600), with_exif=True)

    def fake_ocr(_raw: bytes, _meta) -> list[dict]:
        return [
            {
                "text": "TAG: TX-MV-01A | 2,500 kVA | 13.8 kV / 480 V | Weight: 11,400 lbs | S/N: SN-998877",
                "region": {"x": 10, "y": 20, "width": 400, "height": 120},
                "confidence": 0.94,
            },
            {
                "text": "Freight elevator doorway clearance 68 in x 82 in",
                "region": {"x": 50, "y": 200, "width": 300, "height": 80},
                "confidence": 0.91,
            },
        ]

    res = ingest_jobsite_photo(jpg_bytes, filename="site_tx.jpg", ocr_hook=fake_ocr)

    assert res.image_metadata is not None
    assert res.image_metadata.format == "JPEG"
    assert res.image_metadata.exif.get("Make") == "TestCam"
    assert res.needs_human_review is False
    assert len(res.observations) == 2

    np_obs = res.observations[0]
    assert np_obs.source_type == "photo"
    assert np_obs.category == "nameplate_rating"
    assert np_obs.equipment_tag == "TX-MV-01A"
    assert np_obs.extracted_data["kva"] == 2500.0
    assert np_obs.extracted_data["primary_voltage_v"] == 13800.0
    assert np_obs.extracted_data["secondary_voltage_v"] == 480.0
    assert np_obs.extracted_data["serial_number"] == "SN-998877"
    assert np_obs.fields["kva"].value == 2500.0
    assert np_obs.fields["kva"].evidence[0].sha256 == res.sha256
    assert np_obs.needs_human is False

    cl_obs = res.observations[1]
    assert cl_obs.category == "clearance"
    assert round(cl_obs.extracted_data["clearance_width_mm"], 1) == round(68 * 25.4, 1)
    assert round(cl_obs.extracted_data["clearance_height_mm"], 1) == round(82 * 25.4, 1)


def test_photo_low_confidence_or_illegible_flags_human() -> None:
    webp_bytes = _make_image_bytes("WEBP", (400, 300))

    def blurry_ocr(_raw: bytes, _meta) -> list[dict]:
        return [
            {
                "text": "TX-MV-01A 2500 kVA [illegible] voltage",
                "region": "center",
                "confidence": 0.55,
            }
        ]

    res = ingest_jobsite_photo(webp_bytes, filename="blurry.webp", ocr_hook=blurry_ocr)
    assert res.needs_human_review is True
    assert res.observations[0].needs_human is True
    assert res.observations[0].confidence == 0.55


def test_audio_vtt_transcript_segments_and_classifies() -> None:
    vtt = """WEBVTT

00:00:10.000 --> 00:00:22.000
[Foreman Mike]: Delivery of TX-MV-01A is delayed 3 weeks due to bushing shortage.

00:00:25.000 --> 00:00:38.000
<v Rigging Lead>Need a 120-ton crane and spreader bar for the north yard pick.</v>

00:00:40.000 --> 00:00:50.000
Elena: Action item: verify freight elevator doorway clearance 68 in before Friday.

00:00:52.000 --> 00:01:00.000
Mike: [inaudible] near the east vault.
"""
    res = ingest_jobsite_audio(vtt.encode("utf-8"), filename="walkthrough.vtt")

    assert res.source_type == "recording"
    assert len(res.observations) == 4

    delay_obs, rig_obs, action_obs, unclear_obs = res.observations
    assert delay_obs.category == "delivery_delay"
    assert delay_obs.speaker == "Foreman Mike"
    assert delay_obs.timestamp_start == "00:00:10.000"
    assert delay_obs.timestamp_end == "00:00:22.000"
    assert delay_obs.equipment_tag == "TX-MV-01A"
    assert delay_obs.extracted_data["delay_weeks"] == 3.0
    assert delay_obs.needs_human is False

    assert rig_obs.category == "rigging_issue"
    assert rig_obs.speaker == "Rigging Lead"

    assert action_obs.category == "action_item"
    assert action_obs.speaker == "Elena"

    assert unclear_obs.needs_human is True
    assert res.needs_human_review is True


def test_audio_binary_without_stt_never_fabricates() -> None:
    res = ingest_jobsite_audio(b"\x00\x01\x02\x03RIFF", filename="site_memo.wav")
    assert res.needs_human_review is True
    assert len(res.observations) == 1
    assert res.observations[0].category == "unreadable"
    assert res.observations[0].confidence == 0.0
    assert res.observations[0].needs_human is True


def test_video_deduplicates_frames_and_flags_conflicts() -> None:
    manifest = {
        "file": "walkthrough.mp4",
        "frames": [
            {
                "frame_index": 10,
                "timestamp_sec": 5.0,
                "text": "TX-MV-01A 2500 kVA 13.8 kV / 480 V",
                "confidence": 0.90,
            },
            {
                "frame_index": 12,
                "timestamp_sec": 6.0,
                "text": "TX-MV-01A 2500 kVA 13.8 kV / 480 V",
                "confidence": 0.93,
            },
            {
                "frame_index": 20,
                "timestamp_sec": 10.0,
                "text": "Scaffolding blocking east corridor",
                "confidence": 0.88,
            },
        ],
    }
    res = ingest_jobsite_video(manifest)
    assert res.source_type == "video"
    assert len(res.observations) == 2
    tx_obs = res.observations[0]
    assert tx_obs.equipment_tag == "TX-MV-01A"
    assert tx_obs.related_frames == [10, 12]
    assert tx_obs.frame_index == 12
    assert tx_obs.needs_human is False

    # Conflicting ratings across frames must flag needs_human=True
    conflict_manifest = [
        {"frame_index": 1, "timestamp_sec": 0.5, "text": "TX-MV-01A 2500 kVA", "confidence": 0.9},
        {"frame_index": 2, "timestamp_sec": 1.0, "text": "TX-MV-01A 1500 kVA", "confidence": 0.9},
    ]
    c_res = ingest_jobsite_video(conflict_manifest)
    assert c_res.needs_human_review is True
    assert c_res.observations[0].needs_human is True
    assert "conflicts" in c_res.observations[0].extracted_data


def test_record_linking_cross_system_and_multimodal_integration() -> None:
    photo_res = ingest_jobsite_photo(
        _make_image_bytes("PNG", (500, 400)),
        filename="tx_plate.png",
        ocr_hook=lambda _b, _m: "TX-MV-01A 2500 kVA 13.8 kV / 480 V 5200 kg",
    )
    photo_rec = record_from_observation(photo_res.observations[0])

    records = [
        ExternalRecord(
            record_id="SPEC-01",
            system="spec",
            equipment_tag="TX-MV-01A",
            kva=2500.0,
            primary_voltage_v=13800.0,
            secondary_voltage_v=480.0,
        ),
        ExternalRecord(
            record_id="SUB-01",
            system="submittal",
            equipment_tag="tx_mv_01a",
            vendor="Eaton Corp.",
            model_number="VFI-2500",
            kva=2500.0,
        ),
        ExternalRecord(
            record_id="PO-100-1",
            system="erp_po",
            vendor="Cutler-Hammer",
            kva=2500.0,
            primary_voltage_v=13800.0,
            secondary_voltage_v=480.0,
            po_number="PO-2026-100",
            po_line="1",
        ),
        ExternalRecord(
            record_id="SCH-ACT-42",
            system="schedule",
            equipment_tag="TX-MV-01A",
            title="Set and energize TX-MV-01A",
        ),
        photo_rec,
    ]

    result = link_records(records)
    assert len(result.groups) == 1
    grp = result.groups[0]
    assert normalize_tag(grp.canonical_tag) == "TXMV01A"
    assert grp.canonical_vendor == "eaton"
    assert set(grp.systems_covered) == {"spec", "submittal", "erp_po", "schedule", "photo"}
    assert grp.needs_human is False
    assert grp.confidence > 0.80
    assert any(ev.match_type == "vendor_technical" for ev in grp.link_evidence)


def test_record_linking_ambiguous_tie_never_guesses() -> None:
    records = [
        ExternalRecord(
            record_id="SPEC-A",
            system="spec",
            equipment_tag="TX-MV-01A",
            vendor="Eaton",
            kva=2500.0,
            primary_voltage_v=13800.0,
        ),
        ExternalRecord(
            record_id="SPEC-B",
            system="spec",
            equipment_tag="TX-MV-01B",
            vendor="Eaton Electrical",
            kva=2500.0,
            primary_voltage_v=13800.0,
        ),
        ExternalRecord(
            record_id="PO-UNTAGGED",
            system="erp_po",
            vendor="Eaton Corp.",
            kva=2500.0,
            primary_voltage_v=13800.0,
        ),
    ]

    result = link_records(records)
    assert len(result.ambiguous_groups) == 1
    amb = result.ambiguous_groups[0]
    assert amb.needs_human is True
    assert len(amb.ambiguous_candidates) == 2
    assert {c.record_id for c in amb.ambiguous_candidates} == {"SPEC-A", "SPEC-B"}
    assert any(r.record_id == "PO-UNTAGGED" for r in result.unlinked_records)


def test_record_linking_technical_conflict_on_shared_tag_flags_human() -> None:
    records = [
        ExternalRecord(
            record_id="SPEC-01",
            system="spec",
            equipment_tag="TX-MV-01A",
            kva=2500.0,
        ),
        ExternalRecord(
            record_id="PO-01",
            system="erp_po",
            equipment_tag="TX-MV-01A",
            kva=1500.0,
        ),
    ]
    result = link_records(records)
    assert len(result.groups) == 1
    grp = result.groups[0]
    assert grp.needs_human is True
    assert any("kVA mismatch" in r for r in grp.human_reasons)
    assert normalize_vendor("Square D") == "schneider_electric"
