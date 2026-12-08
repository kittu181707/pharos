"""Tests for document understanding v2: multi-page/merged tables, OCR/drawings, standards, multilingual, revisions, linking, gaps, obligations."""
from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from pharos import compare, core, extract, multilingual, standards, tables
from pharos.ingest import Page, ParsedDocument, RuledTable, european_numbers, load_document, parse_bytes
from pharos.schemas import CaseInput, DocumentInput


# --------------------------------------------------------------------------- 1. tables.py
def test_multipage_models_in_columns_continuation_across_formfeed():
    page1 = (
        "Transformer Catalogue (synthetic)\n"
        "Model TX-1000 TX-1500 TX-2000\n"
        "Rated power (kVA) 1000 1500 2000\n"
        "Impedance (%) 5.50 5.75 6.00"
    )
    page2 = (
        "Table 1 (continued)\n"
        "Total weight (kg) 3200 4100 5200\n"
        "Heat loss (kW) 9.0 12.5 15.5\n"
        "General notes: synthetic test data for multi-page table continuation."
    )
    doc = parse_bytes("cat.txt", f"{page1}\f{page2}".encode("utf-8"), "alternate")
    assert len(doc.pages) == 2
    fields = extract.extract_document(doc, offered_model="TX-1500")
    assert fields["rated_kva"].value == 1500
    assert fields["impedance_pct"].value == 5.75
    assert fields["total_weight_kg"].value == 4100
    assert fields["heat_loss_kw"].value == 12.5
    assert fields["total_weight_kg"].evidence[0].page == 2
    assert fields["total_weight_kg"].evidence[0].verified is True


def test_multipage_unit_column_table_continuation():
    page1 = (
        "Technical Data Schedule\n"
        "Parameter Unit Offered Standard\n"
        "Rated power kVA 1500 1000\n"
        "Impedance % 5.75 5.50"
    )
    page2 = (
        "(continued)\n"
        "Total weight kg 4100 3200\n"
        "Heat loss kW 12.5 9.0\n"
        "Notes: synthetic multi-page unit table."
    )
    doc = parse_bytes("unit_tbl.txt", f"{page1}\f{page2}".encode("utf-8"), "alternate")
    fields = extract.extract_document(doc)
    assert fields["rated_kva"].value == 1500
    assert fields["impedance_pct"].value == 5.75
    assert fields["total_weight_kg"].value == 4100
    assert fields["heat_loss_kw"].value == 12.5
    assert fields["total_weight_kg"].evidence[0].verified is True


def test_merged_cell_propagation_grid_and_whitespace():
    # Grid (RuledTable) with vertically merged BIL and Enclosure cells
    raw_lines = [
        "Model Rated voltage (kV) BIL (kV) Enclosure",
        "SW-15A 15 95 NEMA 3R",
        "SW-15B 15",
    ]
    ruled = RuledTable(
        cells=[
            ["Model", "Rated voltage (kV)", "BIL (kV)", "Enclosure"],
            ["SW-15A", "15", "95", "NEMA 3R"],
            ["SW-15B", "15", "", ""],
        ],
        lines=raw_lines,
    )
    pg = Page(number=1, text="\n".join(raw_lines) + "\nSynthetic switchgear table.", ruled_tables=[ruled])
    doc = ParsedDocument(role="alternate", name="sw.pdf", sha256="abc123", kind="pdf", pages=[pg])
    fields = extract.extract_document(doc, offered_model="SW-15B")
    assert fields["rated_voltage_kv"].value == 15
    assert fields["bil_kv"].value == 95
    assert fields["nema_type"].value == "3R"

    # Whitespace table with ditto markers
    ws_text = (
        "Model TX-100 TX-200 TX-300\n"
        "Rated power (kVA) 100 200 300\n"
        'Impedance (%) 5.50 " 6.00\n'
        "Notes: synthetic ditto table."
    )
    ws_doc = parse_bytes("ws.txt", ws_text.encode("utf-8"), "alternate")
    ws_fields = extract.extract_document(ws_doc, offered_model="TX-200")
    assert ws_fields["impedance_pct"].value == 5.5


# --------------------------------------------------------------------------- 2. ingest.py
def test_space_separated_thousands_and_mixed_locale_numbers():
    text = (
        "Transformer Datasheet (synthetic)\n"
        "Rated power: 1 500 kVA\n"
        "Total weight: 4\u00a0250,50 kg\n"
        "Impedance: 5.75 %\n"
        "Total losses: 1.500,25 W\n"
    )
    doc = load_document(DocumentInput(role="alternate", text=text, name="mixed.txt"))
    fields = extract.extract_document(doc)
    assert fields["rated_kva"].value == 1500
    assert fields["total_weight_kg"].value == 4250.5
    assert fields["impedance_pct"].value == 5.75
    assert fields["heat_loss_kw"].value == pytest.approx(1.50025)
    # Original quote is preserved in evidence
    assert "4\u00a0250,50" in fields["total_weight_kg"].evidence[0].quote


def test_standalone_image_ocr_hook_and_preprocessing_metadata(monkeypatch):
    img = Image.new("RGB", (800, 400), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "Rated power: 1500 kVA", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    monkeypatch.setenv("PHAROS_OCR_EXECUTABLE", "fixture")
    monkeypatch.setattr(
        "pharos.ingest._run_tesseract_on_image",
        lambda image, exe: ("Rated power: 1500 kVA\nLead time: 24 weeks ARO", {"preprocessing": ["grayscale", "autocontrast"], "ocr_accepted": True}),
    )
    doc = parse_bytes("nameplate.png", buf.getvalue(), "alternate")
    assert doc.kind == "image"
    assert doc.pages[0].status == "unreadable"
    assert doc.pages[0].ocr_text == "Rated power: 1500 kVA\nLead time: 24 weeks ARO"
    assert doc.pages[0].ocr_metadata["page_type"] == "standalone_image"
    assert doc.pages[0].ocr_metadata["ocr_hook_invoked"] is True
    assert "grayscale" in doc.pages[0].ocr_metadata["preprocessing"]
    assert doc.ref().ocr_review_pages == [1]


def test_hybrid_pdf_page_ocr_hook(monkeypatch):
    pytest.importorskip("reportlab")
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    img = Image.new("RGB", (300, 150), "white")
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_buf.seek(0)

    pdf_buf = io.BytesIO()
    c = canvas.Canvas(pdf_buf, pagesize=letter)
    c.drawString(72, 720, "Supplier Submittal Header Page One")
    c.drawImage(ImageReader(img_buf), 72, 500, width=200, height=100)
    c.showPage()
    c.save()

    monkeypatch.setenv("PHAROS_OCR_EXECUTABLE", "fixture")
    monkeypatch.setattr("pharos.ingest._ocr_review_text", lambda *_: "Impedance: 5.75 %")
    doc = parse_bytes("hybrid.pdf", pdf_buf.getvalue(), "alternate")
    assert doc.pages[0].status == "ok"
    assert doc.pages[0].ocr_metadata.get("page_type") == "hybrid"
    assert doc.pages[0].ocr_text == "Impedance: 5.75 %"


def test_engineering_drawing_and_sld_detection():
    sld_text = (
        "SINGLE LINE DIAGRAM - SUBSTATION A\n"
        "DWG NO: E-SLD-101\n"
        "SCALE: NTS   SHEET 1 OF 3\n"
        "DRAWN BY: J. DOE   CHECKED BY: M. SMITH\n"
        "15 kV Main Busbar, Feeder Breaker 52-1, CT Ratio 1200:5"
    )
    doc = parse_bytes("sld.txt", sld_text.encode("utf-8"), "alternate")
    assert doc.drawing_detected is True
    assert doc.needs_engineering_drawing_review is True
    assert doc.drawing_metadata["drawing_types"] if "drawing_types" in doc.drawing_metadata else "sld" in doc.drawing_metadata["types"]
    assert doc.pages[0].drawing_metadata["drawing_number"] == "E-SLD-101"
    assert doc.ref().drawing_detected is True
    assert doc.ref().needs_engineering_drawing_review is True


# --------------------------------------------------------------------------- 3. standards.py
def test_standards_extraction_version_mismatch_and_ieee_iec_cross_reference():
    spec_text = (
        "Section 26 12 19 - Medium-Voltage Transformers\n"
        "Equipment shall comply with IEEE Std C57.12.00-2021 and NEMA 250.\n"
        "Installation shall meet NFPA 70 (2023) and UL 1561.\n"
        "Rated power: 1500 kVA\n"
    )
    alt_text = (
        "Submittal Compliance Statement\n"
        "Designed and tested per IEEE C57.12.00-2015.\n"
        "Enclosure protection per IEC 60529 IP54.\n"
        "Rated power: 1500 kVA\n"
    )
    spec_doc = parse_bytes("spec.txt", spec_text.encode("utf-8"), "spec")
    alt_doc = parse_bytes("alt.txt", alt_text.encode("utf-8"), "alternate")

    spec_stds = standards.extract_standards(spec_doc)
    alt_stds = standards.extract_standards(alt_doc)
    secs = standards.extract_spec_sections(spec_doc)
    assert any(s.section_id == "26 12 19" for s in secs)
    assert any(s.canonical_id == "IEEE C57.12.00" and s.year == "2021" for s in spec_stds)

    findings = standards.compare_standards(spec_stds, alt_stds)
    kinds = {f.kind for f in findings}
    assert "version_mismatch" in kinds
    assert "cross_reference_family" in kinds
    assert "missing_standard" in kinds

    # Wired into check_submittal
    res = core.check_submittal(
        CaseInput(
            documents=[
                DocumentInput(role="spec", text=spec_text, name="spec.txt"),
                DocumentInput(role="alternate", text=alt_text, name="alt.txt"),
            ]
        )
    )
    by_field = {r.field: r for r in res.requirements}
    # Release line: an edition mismatch is a human-review item, never an automatic deviation (test_rc_document_evidence).
    assert by_field["standard:IEEE C57.12.00"].verdict == "needs_review"
    assert "2021" in by_field["standard:IEEE C57.12.00"].basis and "2015" in by_field["standard:IEEE C57.12.00"].basis
    assert by_field["standard:NEMA 250"].verdict == "needs_review"


# --------------------------------------------------------------------------- 4. multilingual.py
@pytest.mark.parametrize(
    "text,expected_lang",
    [
        ("Potencia nominal: 1500 kVA\nTensión primaria: 13.8 kV\nTensión secundaria: 480 V\nImpedancia: 5.75 %", "es"),
        ("Puissance nominale: 1500 kVA\nTension primaire: 13.8 kV\nTension secondaire: 480 V\nImpédance de court-circuit: 5.75 %", "fr"),
        ("Nennleistung: 1500 kVA\nOberspannung: 13.8 kV\nUnterspannung: 480 V\nKurzschlussspannung: 5.75 %", "de"),
        ("Potência nominal: 1500 kVA\nTensão primária: 13.8 kV\nTensão secundária: 480 V\nImpedância percentual: 5.75 %", "pt"),
        ("القدرة الاسمية: ١٥٠٠ kVA\nالجهد الابتدائي: 13.8 kV\nالجهد الثانوي: 480 V\nالمعاوقة: 5.75 %", "ar"),
        ("al-qudra al-ismiyya: 1500 kVA\njuhd ibtida'i: 13.8 kV\njuhd thanawi: 480 V\nmu'awaqa: 5.75 %", "ar"),
    ],
)
def test_multilingual_normalization_and_extraction(text, expected_lang):
    langs = multilingual.detect_languages(text)
    assert expected_lang in langs
    doc = parse_bytes("multi.txt", text.encode("utf-8"), "alternate")
    fields = extract.extract_document(doc)
    assert fields["rated_kva"].value == 1500
    assert fields["primary_voltage_v"].value == 13800
    assert fields["secondary_voltage_v"].value == 480
    assert fields["impedance_pct"].value == 5.75
    assert fields["rated_kva"].evidence[0].verified is True


def test_locale_aware_number_parsing():
    assert multilingual.parse_locale_number("1 500,50", "fr") == 1500.5
    assert multilingual.parse_locale_number("1.500,50", "de") == 1500.5
    assert multilingual.parse_locale_number("1,500.50", "en") == 1500.5
    assert multilingual.parse_locale_number("١٥٠٠٫٧٥", "ar") == 1500.75


# --------------------------------------------------------------------------- 5. extract.py & compare.py
def test_semantic_revision_comparison():
    rev_a = (
        "Revision: A\n"
        "Rated power: 1500 kVA\n"
        "Impedance: 5.75 %\n"
        "Comply with IEEE C57.12.00-2015.\n"
        "Unit shall have seismic qualification.\n"
    )
    rev_b = (
        "Revision: B\n"
        "Rated power: 2000 kVA\n"
        "Impedance: 5.75 %\n"
        "Comply with IEEE C57.12.00-2021.\n"
        "Unit shall have seismic qualification.\n"
        "Unit shall include acoustic enclosure.\n"
    )
    doc_a = parse_bytes("spec_a.txt", rev_a.encode("utf-8"), "spec")
    doc_b = parse_bytes("spec_b.txt", rev_b.encode("utf-8"), "spec")
    diff = compare.compare_revisions(doc_a, doc_b)
    assert diff["from_revision"] == "A" and diff["to_revision"] == "B"
    assert len(diff["field_changes"]) == 1
    assert diff["field_changes"][0]["field"] == "rated_kva"
    assert diff["field_changes"][0]["from_value"] == 1500
    assert diff["field_changes"][0]["to_value"] == 2000
    assert diff["standard_changes"]["version_changes"] == [
        {"canonical_id": "IEEE C57.12.00", "from_year": "2015", "to_year": "2021"}
    ]
    assert any("acoustic enclosure" in c["quote"] for c in diff["clause_changes"]["added"])


def test_cross_page_linking_coverage_gaps_and_obligations():
    spec_text = (
        "Rated power: 1500 kVA\n"
        "Unit shall have seismic qualification per IEEE 693.\n"
        "If installed outdoors, enclosure shall be NEMA 3R.\n"
        "Supplier may provide optional infrared viewing windows."
    )
    cand_text = (
        "Transformer Submittal Overview\n"
        "Rated power: 1500 kVA\f"
        "Page 2: Seismic Qualification Report\n"
        "Tested and qualified for seismic zone 4 per IEEE 693.\f"
        "   "
    )
    spec_doc = parse_bytes("spec.txt", spec_text.encode("utf-8"), "spec")
    cand_doc = parse_bytes("cand.txt", cand_text.encode("utf-8"), "alternate")

    # Obligation classification
    obligations = extract.classify_obligations(spec_doc)
    levels = {o["obligation_level"] for o in obligations}
    assert {"mandatory", "conditional", "optional"} <= levels

    # Cross-page linking
    res = core.check_submittal(
        CaseInput(
            documents=[
                DocumentInput(role="spec", text=spec_text, name="spec.txt"),
                DocumentInput(role="alternate", text=cand_text, name="cand.txt"),
            ]
        )
    )
    links = compare.link_requirement_evidence(spec_doc, cand_doc, res.requirements)
    seismic_links = [lk for lk in links if "seismic" in " ".join(lk["matched_terms"]).lower() or "IEEE 693" in lk["matched_terms"]]
    assert seismic_links and 2 in seismic_links[0]["candidate_pages"]

    # Coverage gap report
    gap_rep = compare.coverage_gap_report(cand_doc)
    assert gap_rep["unreadable_pages"] == [3]
    assert any(g["kind"] == "unreadable_page" for g in gap_rep["gaps"])
