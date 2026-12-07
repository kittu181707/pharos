"""Ground-truth constructed documents; not blind procurement accuracy claims."""

from __future__ import annotations

import hashlib
import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from pharos import compare, core, extract, multilingual, standards
from pharos.ingest import parse_bytes
from pharos.schemas import CaseInput, DocumentInput


def _doc(role, text, name=None):
    return DocumentInput(role=role, name=name or f"{role}.txt", text=text)


def _requirements(spec, submittal):
    result = core.check_submittal(CaseInput(documents=[_doc("spec", spec), _doc("alternate", submittal)]))
    return {row.field: row for row in result.requirements}


def test_supplier_two_editions_on_different_pages_are_conflicting_not_averaged():
    spec = "Buyer substation specification.\nSwitchgear shall satisfy IEEE C37.20.2-2022."
    candidate = (
        "Machine tolerance data and commissioning package.\nTest report references IEEE C37.20.2-2015."
        "\fSecond page contains only an offered package option.\nOptional configuration references IEEE C37.20.2-2022."
    )
    row = _requirements(spec, candidate)["standard:IEEE C37.20.2"]
    assert row.verdict == "conflicting"
    assert row.confidence == 0.0
    assert row.requirement_evidence[0].verified and row.requirement_evidence[0].quote in spec
    assert [ev.page for ev in row.submittal_evidence] == [1, 2]
    assert all(ev.verified and ev.sha256 == hashlib.sha256(candidate.encode()).hexdigest()
               and ev.quote in candidate.split("\f")[ev.page - 1] for ev in row.submittal_evidence)
    reverse = candidate.split("\f")
    swap_result = _requirements(spec, "\f".join(reversed(reverse)))["standard:IEEE C37.20.2"]
    assert swap_result.verdict == row.verdict
    assert {ev.quote for ev in swap_result.submittal_evidence} == {ev.quote for ev in row.submittal_evidence}


def test_standard_citation_does_not_claim_certification_or_equivalence():
    spec = (
        "Electrical procurement specification.\n"
        "Enclosure shall comply with NEMA 250.\n"
        "Breaker shall meet IEC 62271-100:2021."
    )
    candidate = (
        "Enclosure is described per IEC 60529 and the datasheet cites IEC 62271-100.\n"
        "Certificate pending from manufacturer."
    )
    rows = _requirements(spec, candidate)
    assert rows["standard:NEMA 250"].verdict == "needs_review"
    assert "not an equivalence" in rows["standard:NEMA 250"].basis
    assert rows["standard:IEC 62271-100"].verdict == "needs_review"
    assert rows["standard:IEC 62271-100"].submittal_evidence[0].verified
    assert "not confirmed" in rows["standard:IEC 62271-100"].basis


def test_single_differing_standard_year_is_unapproved_review_and_optional_not_mandated():
    spec = (
        "Electrical procurement specification.\n"
        "Breaker shall meet IEC 62271-100:2021.\n"
        "For background, the estimator can consult IEEE C37.04 when planning tests."
    )
    rows = _requirements(spec, "The enclosed breaker report cites IEC 62271-100:2008; report attached separately.")
    row = rows["standard:IEC 62271-100"]
    assert row.verdict == "needs_review"
    assert "2021" in row.basis and "2008" in row.basis
    assert "standard:IEEE C37.04" not in rows


def test_unselected_or_negated_multilingual_ratings_remain_review_only():
    spec = "Specification for five electrical items.\nRated power: 1600 kVA"
    candidate = (
        "Ficha técnica del proveedor para transformador.\n"
        "Potencia nominal: 1600 kVA, no disponible para esta configuración.\n"
        "Impedancia de cortocircuito: 6.25 % (opcional)."
    )
    rows = _requirements(spec, candidate)
    assert rows["rated_kva"].verdict != "complies"
    assert rows["multilingual:alternate"].verdict == "needs_review"
    assert rows["multilingual:alternate"].confidence == 0
    assert rows["multilingual:alternate"].submittal_evidence[0].verified
    parsed = parse_bytes("supplier.txt", candidate.encode(), "alternate")
    leads = multilingual.extract_multilingual_terms(parsed)
    assert leads and all(lead["review_required"] and not lead["authoritative_use"] for lead in leads)
    assert "no disponible" in leads[0]["original"]
    assert all(lead["sha256"] == parsed.sha256 and lead["original"] in candidate for lead in leads)


def test_drawing_cue_generates_real_manual_check_where_plain_busbar_prose_does_not():
    spec = "Buyer project specification for a load centre.\nRated power: 1600 kVA"
    drawing = "SINGLE LINE DIAGRAM - ELECTRICAL ROOM\nDRAWING NO: LCP-141-B\nSCALE: NTS\nSignal and power routes are separate."
    rows = _requirements(spec, drawing)
    flag = rows["drawing:alternate"]
    assert flag.verdict == "needs_review" and flag.confidence == 0
    assert flag.submittal_evidence[0].verified
    assert flag.submittal_evidence[0].quote == drawing.splitlines()[0]
    doc = parse_bytes("note.txt", b"Scope excludes installation of the feeder breaker and main busbar hardware.", "alternate")
    assert not doc.drawing_detected


def test_same_page_table_binding_remains_required_across_page_break():
    raw = (
        "Collection of transformer families and selectable options.\n"
        "Model QTX-1000 QTX-1200 QTX-1600\n"
        "Rated power (kVA) 1000 1200 1600\n"
        "Impedance (%) 5.50 5.75 6.00"
        "\fUnlabeled continued table.\n"
        "Total weight (kg) 3200 4100 5200\n"
        "Heat loss (kW) 9.0 12.5 15.5"
    )
    fields = extract.extract_document(parse_bytes("table.txt", raw.encode(), "alternate"), offered_model="QTX-1200")
    assert fields["rated_kva"].value == 1200
    assert fields["total_weight_kg"].status != "documented"
    assert fields["heat_loss_kw"].status != "documented"


def test_revisions_do_not_confuse_missing_evidence_and_conflict_with_removal():
    a = parse_bytes("a.txt", b"Rev A source.\nRated power: 1300 kVA\nProtection specification", "spec")
    b = parse_bytes("b.txt", b"Rev B source.\nRated power: 1350 kVA\nRated power: 1400 kVA", "spec")
    diff = compare.compare_revisions(a, b)
    row = next(x for x in diff["field_changes"] if x["field"] == "rated_kva")
    assert row["kind"] == "unresolved"
    assert row["from_status"] == "documented"
    assert row["to_status"] == "conflicting"
    assert row["from_evidence"][0]["verified"] and len(row["to_evidence"]) == 2


def test_real_ocr_raster_is_separate_from_native_claim_and_supports_readback(monkeypatch):
    tesseract = shutil.which("tesseract")
    if not tesseract:
        pytest.skip("Real OCR proof needs English Tesseract")
    monkeypatch.setenv("PHAROS_OCR_EXECUTABLE", tesseract)
    image = Image.new("RGB", (1100, 650), "white")
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 45)
    except OSError:
        pytest.skip("Real OCR proof requires DejaVu Sans")
    ImageDraw.Draw(image).multiline_text(
        (50, 80), "SUPPLIER DATA SHEET\nRated power: 1600 kVA\nCooling equipment summary", fill="black",
        font=font, spacing=30,
    )
    data = io.BytesIO()
    image.save(data, format="PNG")
    doc = parse_bytes("raster-source.png", data.getvalue(), "alternate")
    assert doc.ref().ocr_review_pages == [1]
    assert doc.pages[0].status == "unreadable" and doc.pages[0].text == ""
    assert "1600" in doc.pages[0].ocr_text
    assert extract.extract_document(doc)["rated_kva"].status != "documented"


def test_exact_code_year_citation_keeps_original_and_edition_precision():
    blob = b"Contract reference: ISO 9001:2015, Edition 4.1.\nThis is a supplied specification."
    parsed = parse_bytes("contract.txt", blob, "spec")
    ref, = standards.extract_standards(parsed)
    assert (ref.canonical_id, ref.year, ref.edition) == ("ISO 9001", "2015", "Edition 4.1")
    assert ref.quote in blob.decode()


def test_mixed_inline_thousands_do_not_turn_adjacent_model_cells_into_values():
    source = (
        "Verified label test for single engineering quantities.\n"
        "Rated power: 1 600 kVA\n"
        "Total weight: 4\u00a0250,50 kg\n"
        "Impedance: 5.75 %\n"
        "Total losses: 1.500,25 W"
    )
    from pharos.ingest import load_document

    fields = extract.extract_document(load_document(_doc("alternate", source)))
    assert [fields[k].value for k in ("rated_kva", "total_weight_kg", "impedance_pct", "heat_loss_kw")] == pytest.approx(
        [1600, 4250.5, 5.75, 1.50025]
    )
    for name in ("rated_kva", "total_weight_kg", "impedance_pct", "heat_loss_kw"):
        assert all(ev.verified and ev.quote in source for ev in fields[name].evidence)
    assert "4\u00a0250,50 kg" in fields["total_weight_kg"].evidence[0].quote
    raw_table = (
        "Technical model columns containing two independent offered quantities.\n"
        "Model RC-1 RC-250\n"
        "Rated power (kVA) 1 250\nImpedance (%) 5 6"
    )
    selected = extract.extract_document(load_document(_doc("alternate", raw_table)), offered_model="RC-250")
    assert selected["rated_kva"].value == 250
    assert selected["rated_kva"].evidence[0].verified


def test_mcp_returns_review_for_multilingual_negation_with_verified_native_source(tmp_path):
    import asyncio
    import os
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    spec = "Data-centre supplier acceptance specification.\nRated power: 1900 kVA"
    candidate = "Ficha del fabricante.\nPotencia nominal: 1900 kVA, no disponible para esta configuración."

    async def call():
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "pharos.server"],
            env={**os.environ, "PHAROS_DB": str(tmp_path / "cases.sqlite"), "PHAROS_LLM_PROVIDER": "none"},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("check_submittal", {"documents": [
                _doc("spec", spec).model_dump(exclude_none=True),
                _doc("alternate", candidate).model_dump(exclude_none=True),
            ]})
            assert not result.isError
            return result.structuredContent

    response = asyncio.run(call())
    assert response and response["meta"]["cost_usd"] == 0
    assert response["meta"]["latency_ms"] >= 0
    rows = {row["field"]: row for row in response["requirements"]}
    assert rows["rated_kva"]["verdict"] == "conflicting"
    assert rows["multilingual:alternate"]["verdict"] == "needs_review"
    assert rows["multilingual:alternate"]["submittal_evidence"][0]["sha256"] == hashlib.sha256(candidate.encode()).hexdigest()
    assert rows["multilingual:alternate"]["submittal_evidence"][0]["verified"]
