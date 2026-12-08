"""Offline tests for widened public_equivalents index and cross-class isolation."""
from __future__ import annotations

from fastapi.testclient import TestClient

from pharos.api import app
from pharos.context import build_context
from pharos.discovery import find_alternatives
from pharos.ingest import Page, ParsedDocument
from pharos.schemas import PublicCatalogueSearch


def _spec_doc(text: str, name: str = "spec.txt") -> ParsedDocument:
    return ParsedDocument(role="spec", name=name, sha256="a" * 64, kind="txt", pages=[Page(number=1, text=text)])


def test_exact_match_and_unpublished_rating_to_person():
    spec = _spec_doc(
        "Dry-type three-phase transformer.\n"
        "Rated capacity: 30 kVA\n"
        "Primary voltage: 480 V delta\n"
        "Secondary voltage: 208Y/120 V\n"
        "Frequency: 60 Hz\n"
    )
    ctx = build_context("prod-wide-1", {"spec": spec}, {}, None)
    res = find_alternatives(ctx, max_candidates=20, public_catalogue=PublicCatalogueSearch())
    by_model = {c.model: c for c in res.candidates}
    assert by_model["EXN30T3H"].verdict == "supported"
    assert by_model["EL1A0030MB"].verdict == "supported"
    assert by_model["EXN30T3H"].matches
    # Acme T3030K0013B does not publish frequency_hz in its spec sheet -> needs_confirmation / unknown
    assert by_model["T3030K0013B"].verdict == "needs_confirmation"
    assert any("frequency" in u.lower() for u in by_model["T3030K0013B"].unknown)


def test_one_rating_shortfall_and_ranking():
    spec = _spec_doc(
        "Dry-type three-phase transformer.\n"
        "Rated capacity: 75 kVA\n"
        "Primary voltage: 480 V delta\n"
        "Secondary voltage: 208Y/120 V\n"
        "Frequency: 60 Hz\n"
    )
    ctx = build_context("prod-wide-1", {"spec": spec}, {}, None)
    res = find_alternatives(ctx, max_candidates=20, public_catalogue=PublicCatalogueSearch())
    by_model = {c.model: c for c in res.candidates}
    assert by_model["EL1A0075MB"].verdict == "supported"
    assert by_model["423-9234-000"].verdict == "needs_confirmation"
    assert by_model["T3030K0013B"].verdict == "falls_short"
    assert any("30" in s for s in by_model["T3030K0013B"].shortfalls)
    assert res.candidates[0].model == "EL1A0075MB"


def test_cross_class_rejection_ups_generator_and_padmount():
    ups_spec = _spec_doc(
        "Uninterruptible power supply (UPS).\n"
        "Rated capacity: 30 kVA\n"
        "Primary voltage: 208 V\n"
        "Secondary voltage: 208 V\n"
    )
    ups_res = find_alternatives(build_context("prod-wide-ups", {"spec": ups_spec}, {}, None), max_candidates=20, public_catalogue=PublicCatalogueSearch())
    assert ups_res.equipment_type == "ups"
    assert all(c.product_class == "ups" for c in ups_res.candidates)
    assert "Galaxy 3500 30kVA 208V" in {c.model for c in ups_res.candidates}

    pm_spec = _spec_doc(
        "Liquid-filled three-phase pad-mounted distribution transformer.\n"
        "Rated capacity: 1500 kVA\n"
        "Frequency: 60 Hz\n"
    )
    pm_res = find_alternatives(build_context("prod-wide-pm", {"spec": pm_spec}, {}, None), max_candidates=20, public_catalogue=PublicCatalogueSearch())
    assert pm_res.equipment_type == "transformer"
    assert all(c.product_class == "liquid_pad_mount_transformer" for c in pm_res.candidates)
    assert "Three-Phase Pad-Mounted 1500 kVA ONAN" in {c.model for c in pm_res.candidates}


def test_voltage_basis_mismatch_on_generator_and_http_route():
    gen_spec = _spec_doc(
        "Standby diesel generator set.\n"
        "Rated capacity: 625 kVA\n"
        "Primary voltage: 480 V\n"
        "Frequency: 60 Hz\n"
    )
    res = find_alternatives(build_context("prod-wide-gen", {"spec": gen_spec}, {}, None), max_candidates=20, public_catalogue=PublicCatalogueSearch())
    by_model = {c.model: c for c in res.candidates}
    assert by_model["D500 GC"].verdict == "supported"
    assert by_model["500REOZJB"].verdict == "supported"
    assert by_model["C500D6"].verdict == "falls_short"

    client = TestClient(app)
    http_res = client.post("/api/tools/find-alternatives", json={
        "documents": [{"role": "spec", "name": "spec.txt", "text": gen_spec.pages[0].text}],
        "public_catalogue": {},
    })
    assert http_res.status_code == 200
    assert http_res.json()["equipment_type"] == "generator"
