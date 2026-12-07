#!/usr/bin/env python3
"""Generate the independent-round1 sealed evaluation set.

Every document here is fictional. This script is the only source of the
PDFs, text files, schedules, labels and index in this folder.
"""

from __future__ import annotations

import csv
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parent
MARKER = "SYNTHETIC TEST DOCUMENT"

# ---------------------------------------------------------------------------
# Shared PDF helpers
# ---------------------------------------------------------------------------

_BASE = getSampleStyleSheet()
TITLE = ParagraphStyle(
    "TitleX",
    parent=_BASE["Title"],
    fontName="Helvetica-Bold",
    fontSize=15,
    leading=18,
    spaceAfter=2 * mm,
    textColor=colors.HexColor("#1b2a41"),
)
SUBTITLE = ParagraphStyle(
    "SubtitleX",
    parent=_BASE["Normal"],
    fontName="Helvetica",
    fontSize=8.5,
    leading=11,
    textColor=colors.HexColor("#555555"),
    spaceAfter=4 * mm,
)
BODY = ParagraphStyle(
    "BodyX",
    parent=_BASE["Normal"],
    fontName="Helvetica",
    fontSize=9.5,
    leading=12.5,
    spaceAfter=1.6 * mm,
)
SMALL = ParagraphStyle(
    "SmallX",
    parent=BODY,
    fontSize=8,
    leading=10,
)
KV_LABEL = ParagraphStyle(
    "KVLabel",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=9,
    leading=11,
)
KV_VALUE = ParagraphStyle(
    "KVValue",
    parent=BODY,
    fontSize=9,
    leading=11,
)
TH = ParagraphStyle(
    "TableHead",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=7.5,
    leading=9,
    alignment=1,
)
TD = ParagraphStyle(
    "TableCell",
    parent=BODY,
    fontSize=7.5,
    leading=9,
)


def P(text: str, style: ParagraphStyle | None = None) -> Paragraph:
    return Paragraph(text, style or BODY)


def synth_header(c: canvas.Canvas, doc) -> None:
    c.saveState()
    c.setStrokeColor(colors.HexColor("#888888"))
    c.setLineWidth(0.4)
    c.line(18 * mm, A4[1] - 17 * mm, A4[0] - 18 * mm, A4[1] - 17 * mm)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(18 * mm, A4[1] - 13 * mm, MARKER)
    c.setFont("Helvetica", 7)
    c.drawString(
        18 * mm,
        A4[1] - 16 * mm,
        "Fictional procurement record for evaluation only. Not a real specification or offer.",
    )
    c.setFont("Helvetica", 7)
    c.drawRightString(A4[0] - 18 * mm, 9 * mm, "Page %d" % doc.page)
    c.restoreState()


def build_pdf(path: Path, title: str, blocks: list, subtitle: str | None = None) -> None:
    doc = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=24 * mm,
        bottomMargin=17 * mm,
        title=title,
        author="Independent evaluation author",
        subject=MARKER,
    )
    story = [P(title, TITLE)]
    if subtitle:
        story.append(P(subtitle, SUBTITLE))
    else:
        story.append(P(MARKER, SUBTITLE))
    story.extend(blocks)
    doc.build(story, onFirstPage=synth_header, onLaterPages=synth_header)


def kv(rows: list[tuple[str, str]], label_w: float = 58 * mm, value_w: float = 110 * mm) -> Table:
    data = [[P(a, KV_LABEL), P(b, KV_VALUE)] for a, b in rows]
    t = Table(data, colWidths=[label_w, value_w], hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#999999")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#eef1f5")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return t


def grid(headers: list[str], rows: list[list[str]], widths: list[float]) -> Table:
    data = [[P(h, TH) for h in headers]]
    data += [[P(str(v), TD) for v in row] for row in rows]
    t = Table(data, colWidths=widths, repeatRows=1, hAlign="LEFT")
    t.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#999999")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dde3ea")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return t


def spec_blocks(project: str, pairs: list[tuple[str, str]], basis: str | None = None, extra: list | None = None) -> list:
    out = [P("Project: " + project), P("Buyer specification - requirements only."), Spacer(1, 2 * mm)]
    if basis:
        out.append(P("Basis of design (original unit): " + basis))
    out.append(kv(pairs))
    if extra:
        out.extend(extra)
    return out


def alt_blocks(
    manufacturer: str,
    model: str,
    pairs: list[tuple[str, str]],
    heading: str = "Supplier submittal",
    extra: list | None = None,
) -> list:
    out = [P("Supplier: " + manufacturer), P("Offered model: " + model), P(heading), Spacer(1, 2 * mm), kv(pairs)]
    if extra:
        out.extend(extra)
    return out


def write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_text(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_csv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header + ["document_note"])
        for row in rows:
            w.writerow(row + [MARKER])


# ---------------------------------------------------------------------------
# Image-only page helper
# ---------------------------------------------------------------------------


def make_scan_image(path: Path, lines: list[str]) -> None:
    width, height = 1240, 1754
    img = Image.new("RGB", (width, height), (248, 247, 242))
    draw = ImageDraw.Draw(img)
    font_path = "C:/Windows/Fonts/arial.ttf"
    try:
        big = ImageFont.truetype(font_path, 38)
        body = ImageFont.truetype(font_path, 30)
        small = ImageFont.truetype(font_path, 24)
    except OSError:
        big = ImageFont.load_default()
        body = ImageFont.load_default()
        small = ImageFont.load_default()
    draw.text((90, 80), MARKER, font=big, fill=(25, 25, 25))
    draw.text((90, 145), "Page 2 - supplementary data (image-only scan)", font=small, fill=(70, 70, 70))
    y = 250
    for line in lines:
        draw.text((95, y), line, font=body, fill=(20, 20, 20))
        y += 70
    draw.rectangle([55, 55, width - 55, height - 55], outline=(150, 150, 145), width=2)
    for _ in range(4500):
        x = random.randint(0, width - 1)
        y2 = random.randint(0, height - 1)
        v = random.randint(185, 245)
        draw.point((x, y2), fill=(v, v, v))
    img = img.filter(ImageFilter.GaussianBlur(0.45))
    img = img.rotate(-0.35, resample=Image.BICUBIC, expand=False, fillcolor=(248, 247, 242))
    img.save(path)


def build_image_pdf(final_path: Path, page1_title: str, page1_blocks: list, image_lines: list[str]) -> None:
    tmp1 = ROOT / "_tmp_page1.pdf"
    tmp2 = ROOT / "_tmp_page2.pdf"
    png = ROOT / "_tmp_scan.png"
    build_pdf(tmp1, page1_title, page1_blocks)
    make_scan_image(png, image_lines)
    c = canvas.Canvas(str(tmp2), pagesize=A4)
    c.drawImage(str(png), 0, 0, width=A4[0], height=A4[1])
    c.showPage()
    c.save()
    writer = PdfWriter()
    for page in PdfReader(str(tmp1)).pages:
        writer.add_page(page)
    for page in PdfReader(str(tmp2)).pages:
        writer.add_page(page)
    with final_path.open("wb") as fh:
        writer.write(fh)
    for p in (tmp1, tmp2, png):
        p.unlink(missing_ok=True)
    assert PdfReader(str(final_path)).pages[1].extract_text().strip() == ""


# ==== SCENARIO FUNCTIONS ====

INDEX: list[dict] = []


def folder_for(pkg: str, num: int) -> Path:
    folder = ROOT / f"{pkg}-{num:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    INDEX.append({"id": f"{pkg}-{num:02d}", "package": pkg, "kind": "check_submittal"})
    return folder


def decide_folder(pkg: str, num: int) -> Path:
    folder = ROOT / f"{pkg}-{num:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    INDEX.append({"id": f"{pkg}-{num:02d}", "package": pkg, "kind": "decide"})
    return folder


def find_folder(pkg: str, num: int) -> Path:
    folder = ROOT / f"{pkg}-{num:02d}"
    folder.mkdir(parents=True, exist_ok=True)
    INDEX.append({"id": f"{pkg}-{num:02d}", "package": pkg, "kind": "find_alternatives"})
    return folder


def check_labels(folder: Path, pkg: str, num: int, verdicts: dict, notes: str, offered_model: str | None = None) -> None:
    obj = {
        "id": f"{pkg}-{num:02d}",
        "package": pkg,
        "kind": "check_submittal",
        "notes": notes,
        "expected": {"verdicts": verdicts},
    }
    if offered_model:
        obj["offered_model"] = offered_model
    write_json(folder / "labels.json", obj)


# ---------------------------------------------------------------------------
# brindle - transformer key-value, European locale, footnotes
# ---------------------------------------------------------------------------


def brindle() -> None:
    f = folder_for("brindle", 1)
    build_pdf(
        f / "spec.pdf",
        "Brindle Water Campus - transformer T-2 specification",
        spec_blocks(
            "Brindle Water Campus",
            [
                ("Rated power", "not less than 2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.00 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 19.5 kW"),
                ("Total weight", "maximum 6,800 kg"),
                ("Heaviest transport piece", "maximum 3,400 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="BR-2500-B (Bramble Power)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Brindle Water Campus - transformer submittal BP-2500-T",
        alt_blocks(
            "Bramble Power",
            "BP-2500-T",
            [
                ("Rated power", "2,500 kVA"),
                ("Primary voltage", "13.8 kV"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.5 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "18.9 kW"),
                ("Total weight", "6,750 kg"),
                ("Heaviest transport piece", "3,350 kg"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    check_labels(
        f,
        "brindle",
        1,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "deviates",
            "winding_config": "complies",
            "heat_loss_kw": "complies",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "complies",
            "frequency_hz": "complies",
        },
        "Key-value sheets. Spec page 1: rated power not less than 2,500 kVA; primary 13,800 V; secondary 480 V; impedance 6.00 % with tolerance +/-7.5 %; delta-wye; total losses max 19.5 kW; total weight max 6,800 kg; heaviest piece max 3,400 kg; 60 Hz. Alternate page 1: 2,500 kVA; 13.8 kV = 13,800 V; 480 V; 6.5 %; Dyn11 = delta-wye; 18.9 kW; 6,750 kg; 3,350 kg; 60 Hz. The impedance band is 6.00 x 0.925 = 5.55 to 6.00 x 1.075 = 6.45; 6.5 is above 6.45, so impedance deviates. All other supplied values meet the stated limits.",
    )

    f = folder_for("brindle", 2)
    build_pdf(
        f / "spec.pdf",
        "Brindle North substation - transformer specification",
        spec_blocks(
            "Brindle North substation",
            [
                ("Rated power", "not less than 2.600 kVA"),
                ("Primary voltage", "20.000 V"),
                ("Secondary voltage", "400 V"),
                ("Impedance", "5,75 % (tolerance +/-7,5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 17,5 kW"),
                ("Total weight", "maximum 6.200 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="BR-2600-EU (Bramble Power)",
            extra=[P("Number format: decimal comma; a full stop is the thousands separator.", SMALL)],
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Brindle North substation - transformer submittal BP-2600-EU",
        alt_blocks(
            "Bramble Power",
            "BP-2600-EU",
            [
                ("Rated power", "2.600 kVA"),
                ("Primary voltage", "20.000 V"),
                ("Secondary voltage", "420 V"),
                ("Impedance", "5,75 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "17,8 kW"),
                ("Total weight", "6.350 kg"),
                ("Frequency", "50 Hz"),
            ],
            extra=[P("Number format: decimal comma; a full stop is the thousands separator.", SMALL)],
        ),
    )
    check_labels(
        f,
        "brindle",
        2,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "deviates",
            "impedance_pct": "complies",
            "winding_config": "complies",
            "heat_loss_kw": "deviates",
            "total_weight_kg": "deviates",
            "frequency_hz": "deviates",
        },
        "Both pages declare the European number format: decimal comma, full stop thousands. Spec: 2.600 kVA = 2,600 kVA minimum; 20.000 V = 20,000 V; 400 V; 5,75 % with +/-7,5 %; delta-wye; losses max 17,5 kW; weight max 6.200 kg; 60 Hz. Alternate: 2,600 kVA; 20,000 V; 420 V (deviates from 400 V); 5.75 % (band 5.31875 to 6.18125, complies); Dyn11; 17.8 kW > 17.5 kW deviates; 6,350 kg > 6,200 kg deviates; 50 Hz deviates from 60 Hz.",
    )

    f = folder_for("brindle", 3)
    build_pdf(
        f / "spec.pdf",
        "Brindle South pump station - transformer specification",
        spec_blocks(
            "Brindle South pump station",
            [
                ("Rated power", "not less than 1,500 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (see Note 2)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 18 kW (see Note 3)"),
                ("Total weight", "maximum 4,800 kg"),
                ("Heaviest transport piece", "maximum 2,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="BR-1500-S (Bramble Power)",
            extra=[
                P("Note 2: The impedance tolerance is plus or minus 7.5 percent of the 5.75 percent base value.", SMALL),
                P("Note 3: Total losses at rated load shall not exceed 18 kW.", SMALL),
            ],
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Brindle South pump station - transformer submittal BP-1500-S",
        alt_blocks(
            "Bramble Power",
            "BP-1500-S",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "480 V"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "17.4 kW*"),
                ("Total weight", "4,760 kg"),
                ("Frequency", "60 Hz"),
            ],
            extra=[
                P("* Total losses measured at 85 C; the value includes no-load and load losses.", SMALL),
            ],
        ),
    )
    check_labels(
        f,
        "brindle",
        3,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "missing",
            "winding_config": "complies",
            "heat_loss_kw": "complies",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "missing",
            "frequency_hz": "complies",
        },
        "Spec page 1: 1,500 kVA minimum; 12,470 V; 480 V; impedance 5.75 % with the tolerance in Note 2 (+/-7.5 %); delta-wye; losses max 18 kW from Note 3; total weight max 4,800 kg; heaviest piece max 2,500 kg; 60 Hz. Alternate page 1: 1,500 kVA; 12,470 V; 480 V; no impedance anywhere on the page -> missing; Dyn11; 17.4 kW stated only in the footnote (*) and below 18 kW -> complies; 4,760 kg below 4,800 kg; no heaviest transport piece -> missing; 60 Hz.",
    )


# ---------------------------------------------------------------------------
# cobalt - switchgear key-value, Unit-column table, catalogue
# ---------------------------------------------------------------------------


def cobalt() -> None:
    f = folder_for("cobalt", 1)
    build_pdf(
        f / "spec.pdf",
        "Cobalt Transit substation - switchgear specification",
        spec_blocks(
            "Cobalt Transit substation",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "not less than 1,200 A"),
                ("Main bus", "not less than 2,000 A"),
                ("Short-circuit withstand", "not less than 40 kA"),
                ("BIL", "not less than 95 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Frequency", "60 Hz"),
                ("Total weight", "maximum 4,500 kg"),
                ("Heaviest transport piece", "maximum 2,000 kg"),
            ],
            basis="CB-15-1200 (Foxglove Switchgear)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Cobalt Transit substation - switchgear submittal FX-15-1250",
        alt_blocks(
            "Foxglove Switchgear",
            "FX-15-1250",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "1,250 A"),
                ("Main bus", "2,000 A"),
                ("Short-circuit withstand", "40 kA"),
                ("BIL", "95 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Frequency", "60 Hz"),
                ("Total weight", "4,620 kg"),
                ("Heaviest transport piece", "1,980 kg"),
            ],
        ),
    )
    check_labels(
        f,
        "cobalt",
        1,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "complies",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "frequency_hz": "complies",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "complies",
        },
        "Key-value sheets. Spec page 1: 15 kV; continuous current not less than 1,200 A; main bus not less than 2,000 A; short-circuit not less than 40 kA; BIL not less than 95 kV; NEMA 3R; 60 Hz; total weight max 4,500 kg; heaviest piece max 2,000 kg. Alternate page 1: 15 kV; 1,250 A; 2,000 A; 40 kA; 95 kV; NEMA 3R; 60 Hz; 4,620 kg > 4,500 kg deviates; 1,980 kg <= 2,000 kg complies.",
    )

    f = folder_for("cobalt", 2)
    build_pdf(
        f / "spec.pdf",
        "Cobalt East intake - switchgear specification",
        spec_blocks(
            "Cobalt East intake",
            [
                ("Rated voltage", "27 kV"),
                ("Continuous current", "not less than 1,200 A"),
                ("Main bus", "not less than 2,000 A"),
                ("Short-circuit withstand", "not less than 25 kA"),
                ("BIL", "not less than 125 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Frequency", "60 Hz"),
                ("Total weight", "maximum 5,000 kg"),
                ("Heaviest transport piece", "maximum 2,400 kg"),
            ],
            basis="CB-27-1200 (Foxglove Switchgear)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Cobalt East intake - switchgear submittal FX-27-1250",
        [
            P("Supplier: Foxglove Switchgear"),
            P("Offered model: FX-27-1250"),
            P("Supplier submittal - offered values"),
            Spacer(1, 2 * mm),
            grid(
                ["Parameter", "Unit", "Offered"],
                [
                    ["Rated voltage", "kV", "27"],
                    ["Continuous current", "A", "1,250"],
                    ["Main bus", "A", "2,000"],
                    ["Short-circuit withstand", "kA", "31.5"],
                    ["BIL", "kV", "125"],
                    ["Enclosure", "-", "NEMA 3R"],
                    ["Frequency", "Hz", "60"],
                    ["Total weight", "kg", "5,120"],
                    ["Heaviest transport piece", "kg", "2,350"],
                    ["Peak making current (reference)", "kA", "130"],
                ],
                [55 * mm, 18 * mm, 50 * mm],
            ),
            P("The peak making current row is reference data and is not a buyer requirement.", SMALL),
        ],
    )
    check_labels(
        f,
        "cobalt",
        2,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "complies",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "frequency_hz": "complies",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "complies",
        },
        "Alternate is a table with an explicit Unit column. Spec: 27 kV; continuous current min 1,200 A; main bus min 2,000 A; short-circuit min 25 kA; BIL min 125 kV; NEMA 3R; 60 Hz; total weight max 5,000 kg; heaviest piece max 2,400 kg. Offered row: 27 kV; 1,250 A; 2,000 A; 31.5 kA; 125 kV; NEMA 3R; 60 Hz; 5,120 kg > 5,000 kg deviates; 2,350 kg <= 2,400 kg complies. The 130 kA peak making current row is not a specification requirement and is not labelled.",
    )

    f = folder_for("cobalt", 3)
    build_pdf(
        f / "spec.pdf",
        "Cobalt West lineup - switchgear specification",
        spec_blocks(
            "Cobalt West lineup",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "not less than 1,200 A"),
                ("Main bus", "not less than 2,000 A"),
                ("Short-circuit withstand", "not less than 40 kA"),
                ("BIL", "not less than 95 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Frequency", "60 Hz"),
                ("Total weight", "maximum 4,500 kg"),
                ("Heaviest transport piece", "maximum 2,400 kg"),
            ],
            basis="CB-15-1200 (Foxglove Switchgear)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Foxglove Switchgear - medium-voltage lineup catalogue",
        [
            P("Supplier: Foxglove Switchgear"),
            P("Offered model: SGX-15-2000H"),
            P("Catalogue extract - one model per row. Values are for the row shown; neighbouring rows are different models."),
            Spacer(1, 2 * mm),
            grid(
                [
                    "Model",
                    "Rated<br/>voltage<br/>(kV)",
                    "Continuous<br/>current<br/>(A)",
                    "Main bus<br/>(A)",
                    "Short<br/>circuit<br/>(kA)",
                    "BIL<br/>(kV)",
                    "NEMA<br/>type",
                    "Total<br/>weight<br/>(kg)",
                    "Heaviest<br/>piece<br/>(kg)",
                ],
                [
                    ["SGX-15-1200", "15", "1,200", "2,000", "40", "95", "NEMA 3R", "3,900", "1,900"],
                    ["SGX-15-2000", "15", "2,000", "2,500", "40", "95", "NEMA 3R", "4,300", "2,100"],
                    ["SGX-15-2000H", "15", "2,000", "3,000", "50", "110", "NEMA 3R", "4,900", "2,300"],
                    ["SGX-27-1600", "27", "1,600", "2,500", "31.5", "125", "NEMA 3R", "5,200", "2,500"],
                    ["SGX-15-3000", "15", "3,000", "4,000", "50", "110", "NEMA 1", "6,100", "2,900"],
                ],
                [30 * mm, 15 * mm, 19 * mm, 18 * mm, 16 * mm, 14 * mm, 18 * mm, 22 * mm, 22 * mm],
            ),
            P("The catalogue has no frequency column.", SMALL),
        ],
    )
    check_labels(
        f,
        "cobalt",
        3,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "complies",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "frequency_hz": "missing",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "complies",
        },
        "One-model-per-row catalogue; the offered model is SGX-15-2000H. Spec: 15 kV; continuous current min 1,200 A; main bus min 2,000 A; short-circuit min 40 kA; BIL min 95 kV; NEMA 3R; 60 Hz; total weight max 4,500 kg; heaviest piece max 2,400 kg. Offered row SGX-15-2000H: 15 kV; 2,000 A; 3,000 A; 50 kA; 110 kV; NEMA 3R; 4,900 kg > 4,500 kg deviates; 2,300 kg <= 2,400 kg complies. The catalogue has no frequency column anywhere -> missing. SGX-15-2000 has 4,300 kg but is a different model and is not used.",
        offered_model="SGX-15-2000H",
    )


# ---------------------------------------------------------------------------
# driftwood - transformer catalogue, image-only page, conflicting values
# ---------------------------------------------------------------------------


def driftwood() -> None:
    f = folder_for("driftwood", 1)
    build_pdf(
        f / "spec.pdf",
        "Driftwood airfield - transformer T-1 specification",
        spec_blocks(
            "Driftwood airfield",
            [
                ("Rated power", "not less than 2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 21 kW"),
                ("Total weight", "maximum 7,200 kg"),
                ("Heaviest transport piece", "maximum 3,600 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="DW-2500-B (Tamarack Apparatus)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Tamarack Apparatus - distribution transformer catalogue",
        [
            P("Supplier: Tamarack Apparatus"),
            P("Offered model: TX-2500-HV"),
            P("Catalogue extract - one model per row. The offered model is TX-2500-HV only."),
            Spacer(1, 2 * mm),
            grid(
                [
                    "Model",
                    "Rated<br/>power<br/>(kVA)",
                    "Primary<br/>voltage<br/>(V)",
                    "Secondary<br/>voltage<br/>(V)",
                    "Impedance<br/>(%)",
                    "Winding",
                    "Losses<br/>(kW)",
                    "Total<br/>weight<br/>(kg)",
                    "Heaviest<br/>(kg)",
                    "Frequency<br/>(Hz)",
                ],
                [
                    ["TX-2000-LV", "2,000", "13,800", "480", "5.75", "delta-wye", "17.2", "6,100", "3,100", "60"],
                    ["TX-2500-HV", "2,500", "13,800", "480", "6.1", "Dyn11", "21.4", "7,150", "3,500", "60"],
                    ["TX-2500-STD", "2,500", "13,800", "480", "6.5", "delta-wye", "20.8", "7,000", "3,400", "60"],
                    ["TX-3000-HV", "3,000", "13,800", "480", "6.0", "delta-wye", "23.0", "7,600", "3,700", "60"],
                ],
                [24 * mm, 13 * mm, 18 * mm, 18 * mm, 16 * mm, 17 * mm, 15 * mm, 17 * mm, 17 * mm, 15 * mm],
            ),
        ],
    )
    check_labels(
        f,
        "driftwood",
        1,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "complies",
            "winding_config": "complies",
            "heat_loss_kw": "deviates",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "complies",
            "frequency_hz": "complies",
        },
        "Catalogue with one model per row; offered model TX-2500-HV. Spec: 2,500 kVA min; 13,800 V; 480 V; 5.75 % with +/-7.5 % (5.31875 to 6.18125); delta-wye; losses max 21 kW; total weight max 7,200 kg; heaviest piece max 3,600 kg; 60 Hz. Offered row TX-2500-HV: 2,500 kVA; 13,800 V; 480 V; 6.1 % in band; Dyn11; 21.4 kW > 21 kW deviates; 7,150 kg <= 7,200 kg; 3,500 kg <= 3,600 kg; 60 Hz. Distractor TX-2500-STD has 6.5 % and 20.8 kW but is a different model.",
        offered_model="TX-2500-HV",
    )

    f = folder_for("driftwood", 2)
    build_pdf(
        f / "spec.pdf",
        "Driftwood terminal - transformer T-4 specification",
        spec_blocks(
            "Driftwood terminal",
            [
                ("Rated power", "not less than 1,500 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 16.5 kW"),
                ("Total weight", "maximum 5,000 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="DW-1500-B (Tamarack Apparatus)",
        ),
    )
    build_image_pdf(
        f / "alternate.pdf",
        "Driftwood terminal - transformer submittal TA-1500-S (page 1)",
        alt_blocks(
            "Tamarack Apparatus",
            "TA-1500-S",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "400 V"),
                ("Total weight", "4,950 kg"),
                ("Frequency", "60 Hz"),
            ],
            extra=[P("Page 2 is a scanned supplementary data sheet.", SMALL)],
        ),
        [
            "Impedance: 5.9 %",
            "Winding connection: Dyn11",
            "Total losses: 15.8 kW",
            "Production lead time: 28 weeks from order release",
        ],
    )
    check_labels(
        f,
        "driftwood",
        2,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "deviates",
            "impedance_pct": "unreadable",
            "winding_config": "unreadable",
            "heat_loss_kw": "unreadable",
            "total_weight_kg": "complies",
            "frequency_hz": "complies",
        },
        "Spec page 1: 1,500 kVA min; 12,470 V; 480 V; 5.75 % +/-7.5 %; delta-wye; losses max 16.5 kW; total weight max 5,000 kg; 60 Hz. Alternate page 1: 1,500 kVA; 12,470 V; 400 V (deviates from 480 V); 4,950 kg <= 5,000 kg; 60 Hz. Page 2 is an image-only scan with no text layer. Impedance, winding connection and total losses appear only in that image, so those three are unreadable rather than missing. The image also shows a lead time, but this scenario labels only the submittal fields.",
    )

    f = folder_for("driftwood", 3)
    build_pdf(
        f / "spec.pdf",
        "Driftwood yard - transformer T-7 specification",
        spec_blocks(
            "Driftwood yard",
            [
                ("Rated power", "not less than 2,000 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 18 kW"),
                ("Total weight", "maximum 6,000 kg"),
                ("Heaviest transport piece", "maximum 3,000 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="DW-2000-B (Tamarack Apparatus)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Driftwood yard - transformer submittal TA-2000-C",
        alt_blocks(
            "Tamarack Apparatus",
            "TA-2000-C",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "12,470 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "17.6 kW"),
                ("Total weight", "5,950 kg"),
                ("Frequency", "60 Hz"),
            ],
            extra=[
                PageBreak(),
                P("Supplementary nameplate data", TITLE),
                P("Nameplate rating: 2,500 kVA."),
                P("Impedance at 85 C: 6.0 %."),
                P("These supplementary values repeat the same fields as page 1.", SMALL),
            ],
        ),
    )
    check_labels(
        f,
        "driftwood",
        3,
        {
            "rated_kva": "conflicting",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "conflicting",
            "winding_config": "complies",
            "heat_loss_kw": "complies",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "missing",
            "frequency_hz": "complies",
        },
        "Spec page 1: 2,000 kVA min; 12,470 V; 480 V; 5.75 % +/-7.5 %; delta-wye; losses max 18 kW; total weight max 6,000 kg; heaviest piece max 3,000 kg; 60 Hz. Alternate page 1: 2,000 kVA; 12,470 V; 480 V; 5.75 %; Dyn11; 17.6 kW; 5,950 kg; 60 Hz. Alternate page 2 says nameplate rating 2,500 kVA and impedance 6.0 %. Rated power is therefore stated two ways (2,000 and 2,500) -> conflicting. Impedance is stated two ways (5.75 and 6.0) -> conflicting even though both are inside the tolerance band. No heaviest transport piece anywhere -> missing.",
    )


# ---------------------------------------------------------------------------
# evercrest - short tons and lb, wrapped headers, MVA and range
# ---------------------------------------------------------------------------


def evercrest() -> None:
    f = folder_for("evercrest", 1)
    build_pdf(
        f / "spec.pdf",
        "Evercrest campus - transformer T-3 specification",
        spec_blocks(
            "Evercrest campus",
            [
                ("Rated power", "not less than 2,200 kVA"),
                ("Primary voltage", "13,200 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.25 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 18.5 kW"),
                ("Total weight", "maximum 3.0 short tons"),
                ("Heaviest transport piece", "maximum 3,200 lb"),
                ("Frequency", "60 Hz"),
            ],
            basis="EC-2200-B (Elmwood Electric)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Evercrest campus - transformer submittal EE-2200-A",
        alt_blocks(
            "Elmwood Electric",
            "EE-2200-A",
            [
                ("Rated power", "2,200 kVA"),
                ("Primary voltage", "13,200 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.5 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "18.2 kW"),
                ("Total weight", "6,100 lb"),
                ("Heaviest transport piece", "1,480 kg"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    check_labels(
        f,
        "evercrest",
        1,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "complies",
            "winding_config": "complies",
            "heat_loss_kw": "complies",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "deviates",
            "frequency_hz": "complies",
        },
        "Spec page 1: 2,200 kVA min; 13,200 V; 480 V; 6.25 % +/-7.5 % (band 5.78125 to 6.71875); delta-wye; losses max 18.5 kW; total weight max 3.0 short tons; heaviest piece max 3,200 lb; 60 Hz. Alternate: 2,200 kVA; 13,200 V; 480 V; 6.5 % in band; Dyn11; 18.2 kW; 6,100 lb / 2,000 = 3.05 short tons > 3.0 deviates; 1,480 kg x 2.2046226 = 3,262.8 lb > 3,200 lb deviates; 60 Hz.",
    )

    f = folder_for("evercrest", 2)
    build_pdf(
        f / "spec.pdf",
        "Evercrest annex - transformer specification",
        [
            P("Project: Evercrest annex"),
            P("Buyer specification - prose requirements"),
            Spacer(1, 2 * mm),
            P("The transformer shall be rated not less than 1,500 kVA. The primary winding shall be rated 13.8 kV and the secondary 480 V. Impedance shall be 6.0 percent with a tolerance of plus or minus 7.5 percent. The winding connection shall be delta-wye. Total losses at rated load shall not exceed 16.5 kW. The completed unit shall weigh no more than 5,400 kg. Frequency shall be 60 Hz."),
            P("Basis of design (original unit): EC-1500-B (Elmwood Electric).", SMALL),
        ],
    )
    build_pdf(
        f / "alternate.pdf",
        "Evercrest annex - transformer submittal EE-1500-C",
        [
            P("Supplier: Elmwood Electric"),
            P("Offered model: EE-1500-C"),
            P("Supplier submittal - wrapped table headers"),
            Spacer(1, 2 * mm),
            grid(
                [
                    "Rated<br/>power<br/>(kVA)",
                    "Primary<br/>voltage<br/>(V)",
                    "Secondary<br/>voltage<br/>(V)",
                    "Impedance<br/>(%)",
                    "Winding<br/>connection",
                    "Total<br/>losses<br/>(kW)",
                    "Total<br/>weight<br/>(kg)",
                    "Frequency<br/>(Hz)",
                ],
                [["1,500", "13,800", "480", "6.3", "Dyn11", "16.8", "5,450", "60"]],
                [20 * mm, 20 * mm, 22 * mm, 18 * mm, 24 * mm, 18 * mm, 20 * mm, 18 * mm],
            ),
        ],
    )
    check_labels(
        f,
        "evercrest",
        2,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "complies",
            "winding_config": "complies",
            "heat_loss_kw": "deviates",
            "total_weight_kg": "deviates",
            "frequency_hz": "complies",
        },
        "Spec page 1 is prose: 1,500 kVA min; 13.8 kV = 13,800 V; 480 V; 6.0 % +/-7.5 % (5.55 to 6.45); delta-wye; losses max 16.5 kW; weight max 5,400 kg; 60 Hz. Alternate has wrapped headers and one data row: 1,500; 13,800; 480; 6.3 in band; Dyn11; 16.8 kW > 16.5 kW deviates; 5,450 kg > 5,400 kg deviates; 60 Hz.",
    )

    f = folder_for("evercrest", 3)
    build_pdf(
        f / "spec.pdf",
        "Evercrest logistics hub - transformer T-9 specification",
        spec_blocks(
            "Evercrest logistics hub",
            [
                ("Rated power", "not less than 2.5 MVA"),
                ("Primary voltage", "13.8 kV"),
                ("Secondary voltage", "480 V to 504 V"),
                ("Impedance", "6.0 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 20 kW"),
                ("Total weight", "maximum 7,000 kg"),
                ("Heaviest transport piece", "maximum 3,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="EC-2500-B (Elmwood Electric)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Evercrest logistics hub - transformer submittal EE-2500-D",
        alt_blocks(
            "Elmwood Electric",
            "EE-2500-D",
            [
                ("Rated power", "2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "492 V"),
                ("Impedance", "6.4 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "19.8 kW"),
                ("Total weight", "6,850 kg"),
                ("Heaviest transport piece", "3,550 kg"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    check_labels(
        f,
        "evercrest",
        3,
        {
            "rated_kva": "complies",
            "primary_voltage_v": "complies",
            "secondary_voltage_v": "complies",
            "impedance_pct": "complies",
            "winding_config": "complies",
            "heat_loss_kw": "complies",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "deviates",
            "frequency_hz": "complies",
        },
        "Spec: 2.5 MVA = 2,500 kVA min; 13.8 kV = 13,800 V; secondary range 480 V to 504 V; 6.0 % +/-7.5 % (5.55 to 6.45); delta-wye; losses max 20 kW; total weight max 7,000 kg; heaviest piece max 3,500 kg; 60 Hz. Alternate: 2,500 kVA; 13,800 V; 492 V inside 480-504 V; 6.4 in band; Dyn11; 19.8 kW; 6,850 kg; 3,550 kg > 3,500 kg deviates; 60 Hz.",
    )


# ---------------------------------------------------------------------------
# flint - switchgear lb/kg, Standard-versus-Offered table, footnote
# ---------------------------------------------------------------------------


def flint() -> None:
    f = folder_for("flint", 1)
    build_pdf(
        f / "spec.pdf",
        "Flint Ridge substation - switchgear specification",
        spec_blocks(
            "Flint Ridge substation",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "not less than 1,200 A"),
                ("Main bus", "not less than 3,000 A"),
                ("Short-circuit withstand", "not less than 40 kA"),
                ("BIL", "not less than 95 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Total weight", "maximum 9,000 lb"),
                ("Heaviest transport piece", "maximum 4,500 lb"),
                ("Frequency", "60 Hz"),
            ],
            basis="FL-15-1200 (Gale Force Switch)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Flint Ridge substation - switchgear submittal GF-15-1250",
        alt_blocks(
            "Gale Force Switch",
            "GF-15-1250",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "1,250 A"),
                ("Main bus", "2,500 A"),
                ("Short-circuit withstand", "50 kA"),
                ("BIL", "110 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Total weight", "4,300 kg"),
                ("Heaviest transport piece", "1,950 kg"),
            ],
        ),
    )
    check_labels(
        f,
        "flint",
        1,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "deviates",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "complies",
            "frequency_hz": "missing",
        },
        "Spec: 15 kV; continuous current min 1,200 A; main bus min 3,000 A; short-circuit min 40 kA; BIL min 95 kV; NEMA 3R; total weight max 9,000 lb; heaviest piece max 4,500 lb; 60 Hz. Alternate: 15 kV; 1,250 A; 2,500 A < 3,000 A deviates; 50 kA; 110 kV; NEMA 3R; 4,300 kg x 2.2046226 = 9,479.9 lb > 9,000 lb deviates; 1,950 kg x 2.2046226 = 4,299.0 lb <= 4,500 lb complies; frequency is not stated anywhere -> missing.",
    )

    f = folder_for("flint", 2)
    build_pdf(
        f / "spec.pdf",
        "Flint Ridge east lineup - switchgear specification",
        spec_blocks(
            "Flint Ridge east lineup",
            [
                ("Rated voltage", "27 kV"),
                ("Continuous current", "not less than 1,200 A"),
                ("Main bus", "not less than 2,000 A"),
                ("Short-circuit withstand", "not less than 31.5 kA"),
                ("BIL", "not less than 125 kV"),
                ("Enclosure", "NEMA 3R"),
                ("Frequency", "60 Hz"),
                ("Total weight", "maximum 5,500 kg"),
                ("Heaviest transport piece", "maximum 2,500 kg"),
            ],
            basis="FL-27-1200 (Gale Force Switch)",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Flint Ridge east lineup - switchgear submittal GF-27-1600",
        [
            P("Supplier: Gale Force Switch"),
            P("Offered model: GF-27-1600"),
            P("Supplier submittal - standard design and offered unit"),
            Spacer(1, 2 * mm),
            grid(
                ["Parameter", "Unit", "Standard design", "Offered unit"],
                [
                    ["Rated voltage", "kV", "27", "27"],
                    ["Continuous current", "A", "1,200", "1,600"],
                    ["Main bus", "A", "2,000", "2,500"],
                    ["Short-circuit withstand", "kA", "25", "31.5"],
                    ["BIL", "kV", "125", "125"],
                    ["Enclosure", "-", "NEMA 3R", "NEMA 3R"],
                    ["Frequency", "Hz", "60", "60"],
                    ["Total weight", "kg", "4,800", "5,650"],
                    ["Heaviest transport piece", "kg", "2,200", "2,450"],
                ],
                [55 * mm, 15 * mm, 45 * mm, 50 * mm],
            ),
            P("Judge only the Offered unit column. The Standard design column is reference data.", SMALL),
        ],
    )
    check_labels(
        f,
        "flint",
        2,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "complies",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "frequency_hz": "complies",
            "total_weight_kg": "deviates",
            "heaviest_transport_weight_kg": "complies",
        },
        "Spec: 27 kV; continuous current min 1,200 A; main bus min 2,000 A; short-circuit min 31.5 kA; BIL min 125 kV; NEMA 3R; 60 Hz; total weight max 5,500 kg; heaviest piece max 2,500 kg. Alternate table has a Unit column and a Standard design column beside the Offered unit column. Offered: 27 kV; 1,600 A; 2,500 A; 31.5 kA; 125 kV; NEMA 3R; 60 Hz; 5,650 kg > 5,500 kg deviates; 2,450 kg <= 2,500 kg complies. The Standard design 25 kA value is a distractor.",
    )

    f = folder_for("flint", 3)
    build_pdf(
        f / "spec.pdf",
        "Flint Ridge west lineup - switchgear specification",
        spec_blocks(
            "Flint Ridge west lineup",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "not less than 2,000 A (see Note 1)"),
                ("Main bus", "not less than 3,000 A"),
                ("Short-circuit withstand", "not less than 50 kA"),
                ("BIL", "not less than 110 kV"),
                ("Enclosure", "NEMA 1"),
                ("Frequency", "60 Hz"),
                ("Total weight", "maximum 6,000 kg"),
                ("Heaviest transport piece", "maximum 2,800 kg"),
            ],
            basis="FL-15-2000 (Gale Force Switch)",
            extra=[P("Note 1: Continuous current rating shall be at least 2,000 A at 40 C ambient.", SMALL)],
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Flint Ridge west lineup - switchgear submittal GF-15-2000",
        alt_blocks(
            "Gale Force Switch",
            "GF-15-2000",
            [
                ("Rated voltage", "15 kV"),
                ("Continuous current", "2,000 A"),
                ("Main bus", "3,000 A"),
                ("Short-circuit withstand", "50 kA"),
                ("BIL", "110 kV"),
                ("Enclosure", "NEMA 1"),
                ("Frequency", "60 Hz"),
                ("Total weight", "5,950 kg*"),
                ("Heaviest transport piece", "2,850 kg*"),
            ],
            extra=[P("* Shipping values from the packing schedule; total weight 5,950 kg and heaviest piece 2,850 kg.", SMALL)],
        ),
    )
    check_labels(
        f,
        "flint",
        3,
        {
            "rated_voltage_kv": "complies",
            "continuous_current_a": "complies",
            "main_bus_a": "complies",
            "short_circuit_ka": "complies",
            "bil_kv": "complies",
            "nema_type": "complies",
            "frequency_hz": "complies",
            "total_weight_kg": "complies",
            "heaviest_transport_weight_kg": "deviates",
        },
        "Spec: 15 kV; continuous current min 2,000 A (Note 1); main bus min 3,000 A; short-circuit min 50 kA; BIL min 110 kV; NEMA 1; 60 Hz; total weight max 6,000 kg; heaviest piece max 2,800 kg. Alternate: 15 kV; 2,000 A; 3,000 A; 50 kA; 110 kV; NEMA 1; 60 Hz. Total weight 5,950 kg and heaviest piece 2,850 kg appear only in the footnote (*). 5,950 <= 6,000 complies; 2,850 > 2,800 deviates.",
    )


# ---------------------------------------------------------------------------
# decide helpers
# ---------------------------------------------------------------------------


def decide_manifest(folder: Path, pkg: str, num: int, title: str, target: int, documents: list[dict]) -> None:
    write_json(
        folder / "manifest.json",
        {
            "id": f"{pkg}-{num:02d}",
            "set": "independent-round1",
            "title": MARKER + " - " + title,
            "documents": documents,
            "recovery_target_weeks": target,
        },
    )


def logistics_blocks(project: str, elevator: int, slab: int, door_w: int, door_h: int, ceiling: int, cooling: int) -> list:
    return [
        P("Project: " + project),
        P("Site logistics and physical limits"),
        Spacer(1, 2 * mm),
        kv(
            [
                ("Freight elevator capacity", f"{elevator:,} kg"),
                ("Slab limit", f"{slab:,} kg/m2"),
                ("Door width", f"{door_w:,} mm"),
                ("Door height", f"{door_h:,} mm"),
                ("Ceiling clearance", f"{ceiling:,} mm"),
                ("Cooling capacity", f"{cooling:,} kW"),
            ]
        ),
    ]


def schedule_doc(folder: Path, obj: dict) -> None:
    write_json(folder / "schedule.json", obj)


# ---------------------------------------------------------------------------
# granite - keep with slack, binding constraint elsewhere
# ---------------------------------------------------------------------------


def granite() -> None:
    f = decide_folder("granite", 1)
    build_pdf(
        f / "spec.pdf",
        "Granite Wells - transformer T-1 specification",
        spec_blocks(
            "Granite Wells",
            [
                ("Rated power", "not less than 1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 16 kW"),
                ("Total weight", "maximum 5,000 kg"),
                ("Heaviest transport piece", "maximum 2,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="NW-1500-B (Northwind Transformer Works)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Granite Wells - approved original transformer NW-1500-B",
        alt_blocks(
            "Northwind Transformer Works",
            "NW-1500-B",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "15.2 kW"),
                ("Total weight", "4,850 kg"),
                ("Heaviest transport piece", "2,350 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Granite Wells - substitute transformer submittal NW-1500-D",
        alt_blocks(
            "Northwind Transformer Works",
            "NW-1500-D",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "15.6 kW"),
                ("Total weight", "4,900 kg"),
                ("Heaviest transport piece", "2,400 kg"),
                ("Documented gross lift", "5,200 kg including skid and rigging"),
                ("On-site readiness", "18 weeks from order release"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Granite Wells - site logistics",
        logistics_blocks("Granite Wells", 8000, 3000, 2400, 3000, 3000, 30),
    )
    schedule_doc(
        f,
        {
            "milestone": {
                "name": "Energization",
                "install_test_weeks": 6,
                "required_handoff_week": {"value": 84, "source": "Master schedule, milestone E-04"},
            },
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 70, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 62, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 4,
        },
    )
    decide_manifest(
        f,
        "granite",
        1,
        "Granite Wells: transformer recovery with baseline slack",
        4,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "granite-01",
            "package": "granite",
            "kind": "decide",
            "notes": "Baseline handoff = max(70, 62) = week 70; completion = 70 + 6 = 76. The milestone carries required_handoff_week 84, so the baseline handoff has 14 weeks of slack (and completion 76 is 8 weeks before 84) with no baseline conditions. Alternate lead 18 weeks gives handoff max(18, 62) = 62 and completion 68, so 76 - 68 = 8 weeks recoverable, which meets the 4-week target. Because the baseline already has handoff slack against the required date, the documented action is keep rather than switch. Gross lift 5,200 kg is below the 8,000 kg elevator limit, so the lift is not the reason for the keep.",
            "expected": {
                "answer": "yes",
                "max_recoverable_weeks": 8,
                "reason": "Baseline handoff max(70,62) = 70, completion 76; required handoff 84 leaves 14 weeks of handoff slack. Alternate handoff max(18,62) = 62, completion 68; recovery 8 >= target 4. Baseline has slack and no open conditions, so keep the existing orders.",
                "buyer_action": "keep",
                "recommended_option_id": None,
                "next_call_party": None,
                "line_actions": {"T1": "keep_order", "SG": "keep_order"},
            },
        },
    )

    f = decide_folder("granite", 2)
    build_pdf(
        f / "spec.pdf",
        "Granite Ridge - transformer T-1 specification",
        spec_blocks(
            "Granite Ridge",
            [
                ("Rated power", "not less than 2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 19 kW"),
                ("Total weight", "maximum 6,500 kg"),
                ("Heaviest transport piece", "maximum 3,200 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="NW-2000-B (Northwind Transformer Works)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Granite Ridge - approved original transformer NW-2000-B",
        alt_blocks(
            "Northwind Transformer Works",
            "NW-2000-B",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "18.5 kW"),
                ("Total weight", "6,200 kg"),
                ("Heaviest transport piece", "3,000 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Granite Ridge - substitute transformer submittal NW-2000-C",
        alt_blocks(
            "Northwind Transformer Works",
            "NW-2000-C",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "18.2 kW"),
                ("Total weight", "5,900 kg"),
                ("Heaviest transport piece", "2,900 kg"),
                ("Documented gross lift", "3,200 kg including skid and rigging"),
                ("On-site readiness", "30 weeks from order release"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Granite Ridge - site logistics",
        logistics_blocks("Granite Ridge", 6000, 3000, 2400, 3000, 3000, 28),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 10},
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 96, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 74, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 30,
        },
    )
    decide_manifest(
        f,
        "granite",
        2,
        "Granite Ridge: substitute capped by switchgear",
        30,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "granite-02",
            "package": "granite",
            "kind": "decide",
            "notes": "Baseline completion = max(96, 74) + 10 = week 106. Alternate lead 30 weeks gives proposed handoff max(30, 74) = 74 and completion 84. Recovery = 106 - 84 = 22 weeks. The alternate itself is ready at week 30, so the substitute is not the limit; switchgear at week 74 is. With a 30-week target the handoff would need to be week 66, and switchgear must move earlier. Answer no_not_alone, ask the switchgear vendor; T1 can stay, SG needs an earlier date.",
            "expected": {
                "answer": "no_not_alone",
                "max_recoverable_weeks": 22,
                "reason": "Baseline max(96,74)+10 = 106; alternate max(30,74)+10 = 84; recovery 22 < target 30. Switchgear at week 74 binds the proposed milestone, so the substitute alone cannot reach the target.",
                "buyer_action": "ask",
                "recommended_option_id": None,
                "next_call_party": "Foxglove Switchgear",
                "line_actions": {"T1": "keep_order", "SG": "seek_earlier_date"},
            },
        },
    )


# ---------------------------------------------------------------------------
# hollowbrook - valid switch, unknown approval
# ---------------------------------------------------------------------------


def hollowbrook() -> None:
    f = decide_folder("hollowbrook", 1)
    build_pdf(
        f / "spec.pdf",
        "Hollowbrook Data Hall - transformer T-1 specification",
        spec_blocks(
            "Hollowbrook Data Hall",
            [
                ("Rated power", "not less than 1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 16 kW"),
                ("Total weight", "maximum 5,200 kg"),
                ("Heaviest transport piece", "maximum 2,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="AP-1500-OEM (Alder Peak Electric)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Hollowbrook Data Hall - approved original transformer AP-1500-OEM",
        alt_blocks(
            "Alder Peak Electric",
            "AP-1500-OEM",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "15.8 kW"),
                ("Total weight", "4,900 kg"),
                ("Heaviest transport piece", "2,400 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Hollowbrook Data Hall - substitute transformer submittal AP-1500-DS",
        alt_blocks(
            "Alder Peak Electric",
            "AP-1500-DS",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "15.7 kW"),
                ("Total weight", "4,850 kg"),
                ("Heaviest transport piece", "2,350 kg"),
                ("Documented gross lift", "5,400 kg including skid and rigging"),
                ("On-site readiness", "36 weeks from order release"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Hollowbrook Data Hall - site logistics",
        logistics_blocks("Hollowbrook Data Hall", 6000, 3500, 2500, 3200, 3200, 30),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 12},
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 88, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 40, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 24,
        },
    )
    decide_manifest(
        f,
        "hollowbrook",
        1,
        "Hollowbrook: compliant substitute meets the target",
        24,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "hollowbrook-01",
            "package": "hollowbrook",
            "kind": "decide",
            "notes": "Baseline completion = max(88, 40) + 12 = week 100. Alternate lead 36 weeks, switchgear 40: proposed completion max(36, 40) + 12 = 52. Recovery = 48 weeks, above the 24-week target. The alternate matches every spec field and states a documented gross lift of 5,400 kg against the 6,000 kg elevator, so the lift is cleared and there are no open conditions. This is a valid switch; the next call is the alternate supplier to confirm the order and exact configuration.",
            "expected": {
                "answer": "yes",
                "max_recoverable_weeks": 48,
                "reason": "Baseline max(88,40)+12 = 100; alternate max(36,40)+12 = 52; recovery 48 >= target 24. Compliance and lift evidence are complete with no open conditions, so switch.",
                "buyer_action": "switch",
                "recommended_option_id": None,
                "next_call_party": "Alder Peak Electric",
            },
        },
    )

    f = decide_folder("hollowbrook", 2)
    build_pdf(
        f / "spec.pdf",
        "Hollowbrook Annex - transformer T-2 specification",
        spec_blocks(
            "Hollowbrook Annex",
            [
                ("Rated power", "not less than 1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 16 kW"),
                ("Total weight", "maximum 5,200 kg"),
                ("Heaviest transport piece", "maximum 2,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="AP-1500-OEM (Alder Peak Electric)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Hollowbrook Annex - approved original transformer AP-1500-OEM",
        alt_blocks(
            "Alder Peak Electric",
            "AP-1500-OEM",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "15.8 kW"),
                ("Total weight", "4,900 kg"),
                ("Heaviest transport piece", "2,400 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Hollowbrook Annex - substitute transformer submittal AP-1500-DS",
        alt_blocks(
            "Alder Peak Electric",
            "AP-1500-DS",
            [
                ("Rated power", "1,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "15.7 kW"),
                ("Total weight", "4,850 kg"),
                ("Heaviest transport piece", "2,350 kg"),
                ("Documented gross lift", "5,300 kg including skid and rigging"),
                ("Production lead time", "24 weeks from drawing approval"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Hollowbrook Annex - site logistics",
        logistics_blocks("Hollowbrook Annex", 6000, 3000, 2400, 3000, 3000, 28),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 12},
            "order_release_week": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 90, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 70, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 26,
        },
    )
    decide_manifest(
        f,
        "hollowbrook",
        2,
        "Hollowbrook Annex: missing drawing approval anchor",
        26,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "hollowbrook-02",
            "package": "hollowbrook",
            "kind": "decide",
            "notes": "Baseline completion = max(90, 70) + 12 = week 102. The alternate states a 24-week production lead time starting at drawing approval, but the schedule omits submittal_approval_weeks. The relative 24-week interval is valid, but without the approval week there is no calendar handoff and no recoverable-week count. Answer needs_data; ask for the drawing-approval week. No switch or expedite is supported yet.",
            "expected": {
                "answer": "needs_data",
                "max_recoverable_weeks": None,
                "reason": "Baseline max(90,70)+12 = 102. Alternate lead time starts at drawing approval, and submittal_approval_weeks is omitted, so the approval anchor is unknown and the calendar milestone cannot be computed.",
                "buyer_action": "ask",
                "recommended_option_id": None,
                "next_call_party": "Alder Peak Electric",
                "line_actions": {"T1": "resolve_condition"},
            },
        },
    )


# ---------------------------------------------------------------------------
# ironwood - unreadable evidence, cost above contractual benefit
# ---------------------------------------------------------------------------


def ironwood() -> None:
    f = decide_folder("ironwood", 1)
    build_pdf(
        f / "spec.pdf",
        "Ironwood Works - transformer T-5 specification",
        spec_blocks(
            "Ironwood Works",
            [
                ("Rated power", "not less than 2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 18 kW"),
                ("Total weight", "maximum 6,000 kg"),
                ("Heaviest transport piece", "maximum 3,000 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="CR-2000-OEM (Cinder Ridge Magnetics)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Ironwood Works - approved original transformer CR-2000-OEM",
        alt_blocks(
            "Cinder Ridge Magnetics",
            "CR-2000-OEM",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "18.0 kW"),
                ("Total weight", "6,000 kg"),
                ("Heaviest transport piece", "2,900 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_image_pdf(
        f / "alternate.pdf",
        "Ironwood Works - substitute transformer submittal CR-2000-U (page 1)",
        alt_blocks(
            "Cinder Ridge Magnetics",
            "CR-2000-U",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Total weight", "5,850 kg"),
                ("Heaviest transport piece", "2,800 kg"),
                ("Documented gross lift", "3,200 kg including skid and rigging"),
                ("Frequency", "60 Hz"),
            ],
            extra=[P("Page 2 is a scanned supplementary data sheet. Impedance, winding and losses are on page 2.", SMALL)],
        ),
        [
            "Impedance: 5.9 %",
            "Winding connection: Dyn11",
            "Total losses: 17.8 kW",
            "Production lead time: 32 weeks from order release",
        ],
    )
    build_pdf(
        f / "logistics.pdf",
        "Ironwood Works - site logistics",
        logistics_blocks("Ironwood Works", 7000, 3500, 2500, 3200, 3200, 30),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 10},
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 84, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 50, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 20,
        },
    )
    decide_manifest(
        f,
        "ironwood",
        1,
        "Ironwood: image-only submittal page",
        20,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "ironwood-01",
            "package": "ironwood",
            "kind": "decide",
            "notes": "Baseline completion = max(84, 50) + 10 = week 94. Alternate page 1 is readable on rated power, voltages, total weight, heaviest piece, gross lift and frequency. Page 2 is an image-only scan with no text layer; impedance, winding, losses and the production lead time are only in that image. With no readable lead time there is no calendar alternate, and with impedance and winding unreadable the compliance gate cannot be cleared. Answer needs_data; request a readable copy. max_recoverable_weeks is null because the alternate arrival cannot be dated.",
            "expected": {
                "answer": "needs_data",
                "max_recoverable_weeks": None,
                "reason": "Baseline max(84,50)+10 = 94. The alternate's page 2 has no text layer and contains the lead time, impedance and winding data, so the alternate arrival is undated and the compliance gate is open.",
                "buyer_action": "ask",
                "recommended_option_id": None,
                "next_call_party": "Cinder Ridge Magnetics",
                "line_actions": {"T1": "resolve_condition"},
            },
        },
    )

    f = decide_folder("ironwood", 2)
    build_pdf(
        f / "spec.pdf",
        "Ironwood Depot - transformer T-1 specification",
        spec_blocks(
            "Ironwood Depot",
            [
                ("Rated power", "not less than 2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 18 kW"),
                ("Total weight", "maximum 6,000 kg"),
                ("Heaviest transport piece", "maximum 3,000 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="CR-2000-OEM (Cinder Ridge Magnetics)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Ironwood Depot - approved original transformer CR-2000-OEM",
        alt_blocks(
            "Cinder Ridge Magnetics",
            "CR-2000-OEM",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "18.0 kW"),
                ("Total weight", "6,000 kg"),
                ("Heaviest transport piece", "2,900 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Ironwood Depot - substitute transformer submittal CR-2000-U",
        alt_blocks(
            "Cinder Ridge Magnetics",
            "CR-2000-U",
            [
                ("Rated power", "2,000 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "5.75 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "17.9 kW"),
                ("Total weight", "5,900 kg"),
                ("Heaviest transport piece", "2,850 kg"),
                ("Documented gross lift", "3,300 kg including skid and rigging"),
                ("On-site readiness", "110 weeks from order release"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Ironwood Depot - site logistics",
        logistics_blocks("Ironwood Depot", 7000, 3500, 2500, 3200, 3200, 30),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 10},
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 90, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 72, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [],
            "remediation": [],
            "recovery_target_weeks": 12,
            "delay_cost_per_week": {
                "basis": "flat_uncapped_per_late_week",
                "milestone": "Energization",
                "due_week": 96,
                "amount": 12000,
                "currency": "USD",
                "source": "Synthetic supply agreement clause 9.2: USD 12,000 per late project week after week 96; no cap or grace period.",
            },
            "options": [
                {
                    "id": "t1-rush",
                    "type": "expedite",
                    "line": "T1",
                    "new_week": 78,
                    "source": "Quote RX-77, page 1",
                    "premium": {"amount": 60000, "currency": "USD", "source": "Quote RX-77, page 2"},
                }
            ],
        },
    )
    decide_manifest(
        f,
        "ironwood",
        2,
        "Ironwood Depot: firm expedite costs more than the exposure it avoids",
        12,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "ironwood-02",
            "package": "ironwood",
            "kind": "decide",
            "notes": "Baseline completion = max(90, 72) + 10 = week 100. Due week 96 with USD 12,000 per late week: baseline late weeks = 4, exposure = 48,000. Firm expedite t1-rush moves T1 to week 78; completion = max(78, 72) + 10 = 88; late weeks = 0; avoided exposure = 48,000. Premium = 60,000; net benefit = 48,000 - 60,000 = -12,000; ROI = -12,000 / 60,000 x 100 = -20%. The 12-week target is met on dates (100 - 88 = 12), but the firm cost is 12,000 above the contractual benefit, so the correct procurement action is keep, not expedite. The alternate lead time is 110 weeks, slower than baseline, so it is not a switch route.",
            "expected": {
                "answer": "yes",
                "max_recoverable_weeks": 12,
                "reason": "Baseline max(90,72)+10 = 100; t1-rush max(78,72)+10 = 88; recovery 12 >= target 12. Baseline exposure is 4 late weeks x USD 12,000 = USD 48,000; the premium is USD 60,000, so net benefit is -USD 12,000. Keep the existing orders rather than buy a negative-benefit expedite.",
                "buyer_action": "keep",
                "recommended_option_id": None,
                "next_call_party": None,
                "line_actions": {"T1": "keep_order", "SG": "keep_order"},
            },
        },
    )


# ---------------------------------------------------------------------------
# juniper - elevator route and remediation weeks
# ---------------------------------------------------------------------------


def juniper() -> None:
    f = decide_folder("juniper", 1)
    build_pdf(
        f / "spec.pdf",
        "Juniper Heights - transformer T-1 specification",
        spec_blocks(
            "Juniper Heights",
            [
                ("Rated power", "not less than 2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 % (tolerance +/-7.5 %)"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "maximum 21 kW"),
                ("Total weight", "maximum 10,000 kg"),
                ("Heaviest transport piece", "maximum 5,500 kg"),
                ("Frequency", "60 Hz"),
            ],
            basis="DM-2500-OEM (Dovetail Magnetics)",
        ),
    )
    build_pdf(
        f / "original.pdf",
        "Juniper Heights - approved original transformer DM-2500-OEM",
        alt_blocks(
            "Dovetail Magnetics",
            "DM-2500-OEM",
            [
                ("Rated power", "2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "delta-wye"),
                ("Total losses", "21.0 kW"),
                ("Total weight", "7,500 kg"),
                ("Heaviest transport piece", "3,400 kg"),
                ("Frequency", "60 Hz"),
            ],
            heading="Approved original unit",
        ),
    )
    build_pdf(
        f / "alternate.pdf",
        "Juniper Heights - substitute transformer submittal DM-2500-R",
        alt_blocks(
            "Dovetail Magnetics",
            "DM-2500-R",
            [
                ("Rated power", "2,500 kVA"),
                ("Primary voltage", "13,800 V"),
                ("Secondary voltage", "480 V"),
                ("Impedance", "6.0 %"),
                ("Winding connection", "Dyn11"),
                ("Total losses", "20.5 kW"),
                ("Total weight", "9,800 kg"),
                ("Heaviest transport piece", "3,800 kg"),
                ("Documented gross lift", "5,200 kg including skid and rigging"),
                ("On-site readiness", "30 weeks from order release"),
                ("Frequency", "60 Hz"),
            ],
        ),
    )
    build_pdf(
        f / "logistics.pdf",
        "Juniper Heights - site logistics",
        logistics_blocks("Juniper Heights", 4000, 3000, 2200, 2800, 2800, 26),
    )
    schedule_doc(
        f,
        {
            "milestone": {"name": "Energization", "install_test_weeks": 12},
            "order_release_week": 0,
            "submittal_approval_weeks": 0,
            "substituted_item": "T1",
            "substituted_item_label": "transformer",
            "items": [
                {"id": "T1", "name": "Main transformer T1", "baseline_arrival_week": 92, "requires": True},
                {"id": "SG", "name": "Main switchgear SWGR-1", "arrival_week": 32, "vendor": "Foxglove Switchgear", "requires": True},
            ],
            "alternate_routes": [
                {
                    "description": "mobile crane through the roof hatch",
                    "ready_week": 34,
                    "source": "Quote CR-88, Summit Rigging",
                }
            ],
            "remediation": [
                {
                    "description": "roof hatch removal and reinstatement",
                    "weeks": 4,
                    "cost": {"amount": 19000, "currency": "USD", "source": "Quote CR-88, Summit Rigging"},
                }
            ],
            "recovery_target_weeks": 52,
        },
    )
    decide_manifest(
        f,
        "juniper",
        1,
        "Juniper Heights: crane route with documented remediation",
        52,
        [
            {"role": "spec", "path": "spec.pdf"},
            {"role": "original", "path": "original.pdf"},
            {"role": "alternate", "path": "alternate.pdf"},
            {"role": "logistics", "path": "logistics.pdf"},
            {"role": "schedule", "path": "schedule.json"},
        ],
    )
    write_json(
        f / "labels.json",
        {
            "id": "juniper-01",
            "package": "juniper",
            "kind": "decide",
            "notes": "Baseline completion = max(92, 32) + 12 = week 104. The alternate's heaviest transport piece is 3,800 kg, below the 4,000 kg freight elevator, but its documented gross lift is 5,200 kg, above the elevator. A section weight alone never clears the lift, so the crane route is required. The route is ready at week 34 and the schedule documents 4 weeks of hatch remediation, added after the route's ready week: effective route readiness = 34 + 4 = 38. Alternate lead is 30, so the alternate is ready at max(30, 38) = 38. Switchgear at 32 does not bind. Proposed completion = max(38, 32) + 12 = 50; recovery = 104 - 50 = 54 weeks, above the 52-week target. This is only_if: the route and its remediation must be confirmed.",
            "expected": {
                "answer": "only_if",
                "max_recoverable_weeks": 54,
                "reason": "Baseline max(92,32)+12 = 104. Alternate lead 30, but the 3,800 kg section has a documented gross lift of 5,200 kg, above the 4,000 kg elevator; a section weight alone does not clear it, so route ready 34 + documented remediation 4 = 38; proposed max(38,32)+12 = 50; recovery 54 >= target 52. Only if the crane route and hatch remediation are confirmed.",
                "buyer_action": "ask",
                "recommended_option_id": None,
                "next_call_party": "Summit Rigging",
                "line_actions": {"T1": "resolve_condition", "SG": "keep_order"},
            },
        },
    )


# ---------------------------------------------------------------------------
# find_alternatives helpers and scenarios
# ---------------------------------------------------------------------------


def find_labels(
    folder: Path,
    pkg: str,
    num: int,
    supported: list[str],
    falls_short: list[str],
    needs_confirmation: list[str],
    none_supported: bool,
    notes: str,
) -> None:
    write_json(
        folder / "labels.json",
        {
            "id": f"{pkg}-{num:02d}",
            "package": pkg,
            "kind": "find_alternatives",
            "notes": notes,
            "expected": {
                "supported": supported,
                "falls_short": falls_short,
                "needs_confirmation": needs_confirmation,
                "none_supported": none_supported,
            },
        },
    )


def transformer_spec_text(
    folder: Path,
    project: str,
    original: str,
    kva: str,
    primary: str,
    secondary: str,
    impedance: str,
    losses: str,
    extra: list[str] | None = None,
) -> None:
    lines = [
        MARKER,
        "SECTION 26 12 13 - SYNTHETIC TRANSFORMER SPECIFICATION",
        "Project: " + project,
        "Basis of design (original model): " + original,
        "",
        "Rated power: " + kva,
        "Primary voltage: " + primary,
        "Secondary voltage: " + secondary,
        "Impedance: " + impedance,
        "Winding connection: delta-wye",
        "Total losses: " + losses,
        "Frequency: 60 Hz",
    ]
    if extra:
        lines.extend(extra)
    write_text(folder / "spec.txt", lines)


def switchgear_spec_text(
    folder: Path,
    project: str,
    original: str,
    voltage: str,
    current: str,
    bus: str,
    sc: str,
    bil: str,
    nema: str,
) -> None:
    write_text(
        folder / "spec.txt",
        [
            MARKER,
            "SECTION 26 13 00 - SYNTHETIC SWITCHGEAR SPECIFICATION",
            "Project: " + project,
            "Basis of design (original model): " + original,
            "",
            "Rated voltage: " + voltage,
            "Continuous current: " + current,
            "Main bus: " + bus,
            "Short-circuit withstand: " + sc,
            "BIL: " + bil,
            "Enclosure: " + nema,
            "Frequency: 60 Hz",
        ],
    )


def transformer_csv(
    folder: Path,
    rows: list[list[str]],
) -> None:
    write_csv(
        folder / "library.csv",
        [
            "manufacturer",
            "model",
            "rated_kva",
            "primary_voltage_v",
            "secondary_voltage_v",
            "impedance_pct",
            "winding_config",
            "heat_loss_kw",
            "frequency_hz",
            "lead_time_weeks",
        ],
        rows,
    )


def switchgear_csv(folder: Path, rows: list[list[str]]) -> None:
    write_csv(
        folder / "library.csv",
        [
            "manufacturer",
            "model",
            "rated_voltage_kv",
            "continuous_current_a",
            "main_bus_a",
            "short_circuit_ka",
            "bil_kv",
            "nema_type",
            "frequency_hz",
            "lead_time_weeks",
        ],
        rows,
    )


def datasheet_txt(folder: Path, filename: str, manufacturer: str, model: str, pairs: list[tuple[str, str]]) -> None:
    lines = [MARKER, "SYNTHETIC DATASHEET", "Manufacturer: " + manufacturer, "Model: " + model, ""]
    lines += [f"{a}: {b}" for a, b in pairs]
    write_text(folder / filename, lines)


# ---------------------------------------------------------------------------
# larkspur - transformer CSV, datasheets, switchgear CSV
# ---------------------------------------------------------------------------


def larkspur() -> None:
    f = find_folder("larkspur", 1)
    transformer_spec_text(
        f,
        "Larkspur Pump Station",
        "LP-2000-BASE, Larkspur Power",
        "not less than 2,000 kVA",
        "13,800 V",
        "480 V",
        "5.75 % (tolerance +/-7.5 %)",
        "maximum 20 kW",
    )
    transformer_csv(
        f,
        [
            ["Larkspur Power", "LP-2000-BASE", "2000", "13800", "480", "5.75", "delta-wye", "18.0", "60", "70"],
            ["Larkspur Power", "LP-2000-A", "2000", "13800", "480", "5.9", "delta-wye", "19.2", "60", "40"],
            ["Larkspur Power", "LP-2500-A", "2500", "13800", "480", "5.8", "delta-wye", "20.5", "60", "45"],
            ["Larkspur Power", "LP-1600", "1600", "13800", "480", "5.75", "delta-wye", "15.0", "60", "30"],
            ["Larkspur Power", "LP-2000-W", "2000", "13800", "480", "5.75", "wye-wye", "18.0", "60", "32"],
            ["Larkspur Power", "LP-2250-Z", "2250", "13800", "480", "6.5", "delta-wye", "19.0", "60", "44"],
            ["Larkspur Power", "LP-2000-D", "2000", "13800", "480", "5.5", "delta-wye", "", "60", "36"],
            ["Larkspur Power", "LP-2000-M", "2000", "13800", "480", "", "delta-wye", "17.8", "60", "38"],
            ["Larkspur Power", "LP-2500-S", "2500", "13800", "480", "6.0", "delta-wye", "19.9", "60", "50"],
            ["Larkspur Power", "LP-2000-B", "2000", "13200", "480", "5.75", "delta-wye", "18.0", "60", "28"],
        ],
    )
    find_labels(
        f,
        "larkspur",
        1,
        ["LP-2000-A", "LP-2500-S"],
        ["LP-2500-A", "LP-1600", "LP-2000-W", "LP-2250-Z", "LP-2000-B"],
        ["LP-2000-D", "LP-2000-M"],
        False,
        "Original LP-2000-BASE excluded. Spec: 2,000 kVA min; 13,800 V; 480 V; 5.75 % +/-7.5 % (band 5.31875 to 6.18125); delta-wye; losses max 20 kW; 60 Hz. LP-2000-A: 2,000, 5.9, 19.2 -> supported. LP-2500-A: 2,500 but 20.5 > 20 -> falls short. LP-1600: 1,600 < 2,000 -> falls short. LP-2000-W: wye-wye -> falls short. LP-2250-Z: 6.5 > 6.18125 -> falls short. LP-2000-D: blank losses -> needs confirmation. LP-2000-M: blank impedance -> needs confirmation. LP-2500-S: 2,500, 6.0, 19.9 -> supported. LP-2000-B: 13,200 V primary -> falls short.",
    )

    f = find_folder("larkspur", 2)
    transformer_spec_text(
        f,
        "Larkspur Terminal",
        "RV-1500-OEM, Riverstone Volt",
        "1,500 kVA (exact; larger units are not acceptable)",
        "12,470 V",
        "480 V",
        "5.75 % (tolerance +/-7.5 %)",
        "maximum 13.0 kW",
    )
    build_pdf(
        f / "datasheet-1.pdf",
        "Riverstone Volt - datasheet RV-1500-A",
        [
            P("Manufacturer: Riverstone Volt"),
            P("Model: RV-1500-A"),
            P("Synthetic datasheet"),
            Spacer(1, 2 * mm),
            kv(
                [
                    ("Rated power", "1,500 kVA"),
                    ("Primary voltage", "12,470 V"),
                    ("Secondary voltage", "480 V"),
                    ("Impedance", "5.75 %"),
                    ("Winding connection", "delta-wye"),
                    ("Total losses", "12.8 kW"),
                    ("Frequency", "60 Hz"),
                ]
            ),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-2.txt",
        "Riverstone Volt",
        "RV-1500-B",
        [
            ("Rated power", "1,500 kVA"),
            ("Primary voltage", "12,470 V"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.8 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "12.0 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-3.txt",
        "Riverstone Volt",
        "RV-2000",
        [
            ("Rated power", "2,000 kVA"),
            ("Primary voltage", "12,470 V"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "12.5 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-4.txt",
        "Riverstone Volt",
        "RV-1500-C",
        [
            ("Rated power", "1,500 kVA"),
            ("Primary voltage", "12,470 V"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.2 %"),
            ("Winding connection", "delta-wye"),
            ("Lead time", "29 weeks"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-5.txt",
        "Riverstone Volt",
        "RV-1500-D",
        [
            ("Rated power", "1,500 kVA"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "12.5 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-6.txt",
        "Riverstone Volt",
        "RV-1500-OEM",
        [
            ("Rated power", "1,500 kVA"),
            ("Primary voltage", "12,470 V"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "5.75 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "12.5 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    find_labels(
        f,
        "larkspur",
        2,
        ["RV-1500-A"],
        ["RV-1500-B", "RV-2000"],
        ["RV-1500-C", "RV-1500-D"],
        False,
        "Rated power is exact 1,500 kVA. Spec: 12,470 V; 480 V; 5.75 % +/-7.5 % (5.31875 to 6.18125); delta-wye; losses max 13.0 kW; 60 Hz. RV-1500-A: 1,500, 5.75, 12.8 -> supported. RV-1500-B: 6.8 out of band -> falls short. RV-2000: 2,000 kVA, not the exact 1,500 required -> falls short. RV-1500-C: no total losses -> needs confirmation. RV-1500-D: no primary voltage -> needs confirmation. RV-1500-OEM is the original and is excluded.",
    )

    f = find_folder("larkspur", 3)
    switchgear_spec_text(
        f,
        "Larkspur Service Center",
        "SG-15-BASE, Larkspur Power",
        "15 kV",
        "not less than 2,000 A",
        "not less than 3,000 A",
        "not less than 40 kA",
        "not less than 95 kV",
        "NEMA 3R",
    )
    switchgear_csv(
        f,
        [
            ["Larkspur Power", "SG-15-BASE", "15", "2000", "3000", "40", "95", "NEMA 3R", "60", "65"],
            ["Larkspur Power", "SG-15-A", "15", "2000", "3000", "40", "95", "NEMA 3R", "60", "34"],
            ["Larkspur Power", "SG-15-B", "15", "2000", "3000", "31.5", "95", "NEMA 3R", "60", "34"],
            ["Larkspur Power", "SG-15-C", "15", "1600", "3000", "40", "95", "NEMA 3R", "60", "31"],
            ["Larkspur Power", "SG-15-D", "15", "2000", "2500", "50", "110", "NEMA 3R", "60", "36"],
            ["Larkspur Power", "SG-15-E", "15", "2000", "3000", "50", "110", "NEMA 1", "60", "36"],
            ["Larkspur Power", "SG-15-F", "15", "2000", "3000", "50", "110", "NEMA 3R", "", "36"],
            ["Larkspur Power", "SG-27-G", "27", "2000", "3000", "50", "125", "NEMA 3R", "60", "40"],
            ["Larkspur Power", "SG-15-H", "15", "2000", "3000", "50", "", "NEMA 3R", "60", "40"],
        ],
    )
    find_labels(
        f,
        "larkspur",
        3,
        ["SG-15-A"],
        ["SG-15-B", "SG-15-C", "SG-15-D", "SG-15-E", "SG-27-G"],
        ["SG-15-F", "SG-15-H"],
        False,
        "Switchgear library. Original SG-15-BASE excluded. Spec: 15 kV; continuous current min 2,000 A; main bus min 3,000 A; short-circuit min 40 kA; BIL min 95 kV; NEMA 3R; 60 Hz. SG-15-A: 15, 2,000, 3,000, 40, 95, NEMA 3R, 60 -> supported. SG-15-B: 31.5 kA < 40 -> falls short. SG-15-C: 1,600 A < 2,000 -> falls short. SG-15-D: 2,500 A bus < 3,000 -> falls short. SG-15-E: NEMA 1 -> falls short. SG-15-F: blank frequency -> needs confirmation. SG-27-G: 27 kV -> falls short. SG-15-H: blank BIL -> needs confirmation.",
    )


# ---------------------------------------------------------------------------
# mossbank - MVA/kV datasheets, exact impedance, footnote datasheet
# ---------------------------------------------------------------------------


def mossbank() -> None:
    f = find_folder("mossbank", 1)
    transformer_spec_text(
        f,
        "Mossbank Water Works",
        "MB-1000-OEM, Mossbank Magnetics",
        "not less than 1,000 kVA",
        "20 kV",
        "400 V",
        "6.0 % (tolerance +/-7.5 %)",
        "maximum 11 kW",
    )
    sheets = [
        ("MB-1000-A", "1.0 MVA", "20 kV", "400 V", "6.0 %", "delta-wye", "10.6 kW", "60 Hz"),
        ("MB-1250-A", "1.25 MVA", "20 kV", "400 V", "6.2 %", "delta-wye", "10.9 kW", "60 Hz"),
        ("MB-800", "0.8 MVA", "20 kV", "400 V", "6.0 %", "delta-wye", "8.5 kW", "60 Hz"),
        ("MB-1000-B", "1.0 MVA", "20 kV", "420 V", "6.0 %", "delta-wye", "10.2 kW", "60 Hz"),
        ("MB-1000-C", "1.0 MVA", "20 kV", "400 V", "6.8 %", "delta-wye", "10.4 kW", "60 Hz"),
        ("MB-1000-D", "1.0 MVA", "20 kV", "400 V", "not stated", "delta-wye", "10.5 kW", "60 Hz"),
        ("MB-1000-E", "1.0 MVA", "20 kV", "400 V", "6.0 %", "delta-wye", "not stated", "60 Hz"),
        ("MB-1000-OEM", "1.0 MVA", "20 kV", "400 V", "6.0 %", "delta-wye", "10.8 kW", "60 Hz"),
    ]
    for i, (model, mva, primary, secondary, z, winding, loss, freq) in enumerate(sheets, start=1):
        kva = f"{int(round(float(mva.split()[0]) * 1000)):,}"
        datasheet_txt(
            f,
            f"datasheet-{i}.txt",
            "Mossbank Magnetics",
            model,
            [
                ("Rated power", mva + f" ({kva} kVA)"),
                ("Primary voltage", primary),
                ("Secondary voltage", secondary),
                ("Impedance", z),
                ("Winding connection", winding),
                ("Total losses", loss),
                ("Frequency", freq),
            ],
        )
    find_labels(
        f,
        "mossbank",
        1,
        ["MB-1000-A", "MB-1250-A"],
        ["MB-800", "MB-1000-B", "MB-1000-C"],
        ["MB-1000-D", "MB-1000-E"],
        False,
        "Datasheets use MVA and kV. 1.0 MVA = 1,000 kVA; 1.25 MVA = 1,250 kVA. Spec: 1,000 kVA min; 20 kV = 20,000 V; 400 V; 6.0 % +/-7.5 % (5.55 to 6.45); delta-wye; losses max 11 kW; 60 Hz. MB-1000-A: 1,000 kVA, 6.0, 10.6 -> supported. MB-1250-A: 1,250 kVA, 6.2, 10.9 -> supported. MB-800: 0.8 MVA = 800 kVA -> falls short. MB-1000-B: 420 V -> falls short. MB-1000-C: 6.8 out of band -> falls short. MB-1000-D: impedance not stated -> needs confirmation. MB-1000-E: losses not stated -> needs confirmation. MB-1000-OEM is the original and is excluded.",
    )

    f = find_folder("mossbank", 2)
    transformer_spec_text(
        f,
        "Mossbank Substation",
        "MB-3000-OEM, Mossbank Magnetics",
        "not less than 3,000 kVA",
        "34.5 kV",
        "4,160 V",
        "7.5 % (exact; no tolerance)",
        "maximum 30 kW",
    )
    transformer_csv(
        f,
        [
            ["Mossbank Magnetics", "MB-3000-OEM", "3000", "34500", "4160", "7.5", "delta-wye", "29.5", "60", "70"],
            ["Mossbank Magnetics", "MB-3000-A", "3000", "34500", "4160", "7.5", "delta-wye", "28.5", "60", "42"],
            ["Mossbank Magnetics", "MB-3000-B", "3000", "34500", "4160", "7.2", "delta-wye", "29.0", "60", "42"],
            ["Mossbank Magnetics", "MB-3750", "3750", "34500", "4160", "7.5", "delta-wye", "31.0", "60", "48"],
            ["Mossbank Magnetics", "MB-3000-C", "3000", "34500", "4160", "", "delta-wye", "27.0", "60", "40"],
            ["Mossbank Magnetics", "MB-3000-D", "3000", "34500", "4160", "7.5", "wye-wye", "28.0", "60", "44"],
            ["Mossbank Magnetics", "MB-3000-E", "3000", "33000", "4160", "7.5", "delta-wye", "28.0", "60", "38"],
            ["Mossbank Magnetics", "MB-5000", "5000", "34500", "4160", "7.5", "delta-wye", "33.0", "60", "55"],
        ],
    )
    find_labels(
        f,
        "mossbank",
        2,
        ["MB-3000-A"],
        ["MB-3000-B", "MB-3750", "MB-3000-D", "MB-3000-E", "MB-5000"],
        ["MB-3000-C"],
        False,
        "Impedance is exact 7.5 %, not a tolerance band. Spec: 3,000 kVA min; 34.5 kV = 34,500 V; 4,160 V; delta-wye; losses max 30 kW; 60 Hz. MB-3000-A: 3,000, 7.5, 28.5 -> supported. MB-3000-B: 7.2 != 7.5 -> falls short. MB-3750: 3,750 but 31.0 > 30 -> falls short. MB-3000-C: blank impedance -> needs confirmation. MB-3000-D: wye-wye -> falls short. MB-3000-E: 33,000 V primary -> falls short. MB-5000: 5,000 and 33.0 > 30 -> falls short. MB-3000-OEM is the original and is excluded.",
    )

    f = find_folder("mossbank", 3)
    transformer_spec_text(
        f,
        "Mossbank Terminal",
        "MB-2500-OEM, Mossbank Magnetics",
        "2,500 kVA (exact)",
        "13.8 kV",
        "480 V",
        "6.0 % (tolerance +/-7.5 %)",
        "maximum 22 kW",
    )
    datasheet_txt(
        f,
        "datasheet-1.txt",
        "Mossbank Magnetics",
        "MB-2500-A",
        [
            ("Rated power", "2,500 kVA"),
            ("Primary voltage", "13.8 kV"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.2 % (see note)"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "21.5 kW"),
            ("Frequency", "60 Hz"),
            ("Note", "Impedance measured at 85 C; 6.2 % is the guaranteed value."),
        ],
    )
    build_pdf(
        f / "datasheet-2.pdf",
        "Mossbank Magnetics - datasheet MB-2500-B",
        [
            P("Manufacturer: Mossbank Magnetics"),
            P("Model: MB-2500-B"),
            P("Synthetic datasheet"),
            Spacer(1, 2 * mm),
            kv(
                [
                    ("Rated power", "2,500 kVA"),
                    ("Primary voltage", "13.8 kV"),
                    ("Secondary voltage", "480 V"),
                    ("Impedance", "6.0 %"),
                    ("Winding connection", "delta-wye"),
                    ("Total losses", "22.5 kW"),
                    ("Frequency", "60 Hz"),
                ]
            ),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-3.txt",
        "Mossbank Magnetics",
        "MB-3000",
        [
            ("Rated power", "3,000 kVA"),
            ("Primary voltage", "13.8 kV"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "21.0 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-4.txt",
        "Mossbank Magnetics",
        "MB-2500-C",
        [
            ("Rated power", "2,500 kVA"),
            ("Primary voltage", "13.8 kV"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Frequency", "60 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-5.txt",
        "Mossbank Magnetics",
        "MB-2500-D",
        [
            ("Rated power", "2,500 kVA"),
            ("Primary voltage", "13.8 kV"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "21.8 kW"),
            ("Frequency", "50 Hz"),
        ],
    )
    datasheet_txt(
        f,
        "datasheet-6.txt",
        "Mossbank Magnetics",
        "MB-2500-OEM",
        [
            ("Rated power", "2,500 kVA"),
            ("Primary voltage", "13.8 kV"),
            ("Secondary voltage", "480 V"),
            ("Impedance", "6.0 %"),
            ("Winding connection", "delta-wye"),
            ("Total losses", "21.2 kW"),
            ("Frequency", "60 Hz"),
        ],
    )
    find_labels(
        f,
        "mossbank",
        3,
        ["MB-2500-A"],
        ["MB-2500-B", "MB-3000", "MB-2500-D"],
        ["MB-2500-C"],
        False,
        "Rated power is exact 2,500 kVA. Spec: 13.8 kV; 480 V; 6.0 % +/-7.5 % (5.55 to 6.45); delta-wye; losses max 22 kW; 60 Hz. MB-2500-A: 2,500, impedance 6.2 stated in the note, 21.5 -> supported. MB-2500-B: 22.5 > 22 -> falls short. MB-3000: 3,000 kVA, not exact 2,500 -> falls short. MB-2500-C: no losses -> needs confirmation. MB-2500-D: 50 Hz -> falls short. MB-2500-OEM is the original and is excluded.",
    )


# ---------------------------------------------------------------------------
# nightjar - no supported candidate
# ---------------------------------------------------------------------------


def nightjar() -> None:
    f = find_folder("nightjar", 1)
    transformer_spec_text(
        f,
        "Nightjar Research Park",
        "NJ-1000-OEM, Nightjar Electric",
        "not less than 1,000 kVA",
        "13,800 V",
        "480 V",
        "5.75 % (tolerance +/-7.5 %)",
        "maximum 10.5 kW",
    )
    transformer_csv(
        f,
        [
            ["Nightjar Electric", "NJ-1000-OEM", "1000", "13800", "480", "5.75", "delta-wye", "9.5", "60", "60"],
            ["Nightjar Electric", "NJ-1000-A", "1000", "13800", "480", "5.75", "wye-wye", "9.8", "60", "32"],
            ["Nightjar Electric", "NJ-1000-B", "1000", "13800", "480", "6.5", "delta-wye", "9.5", "60", "32"],
            ["Nightjar Electric", "NJ-1000-C", "1000", "13800", "480", "5.75", "delta-wye", "10.8", "60", "32"],
            ["Nightjar Electric", "NJ-750", "750", "13800", "480", "5.75", "delta-wye", "8.0", "60", "28"],
            ["Nightjar Electric", "NJ-1000-D", "1000", "13200", "480", "5.75", "delta-wye", "9.0", "60", "30"],
            ["Nightjar Electric", "NJ-1000-E", "1000", "13800", "400", "5.75", "delta-wye", "9.0", "60", "30"],
        ],
    )
    find_labels(
        f,
        "nightjar",
        1,
        [],
        ["NJ-1000-A", "NJ-1000-B", "NJ-1000-C", "NJ-750", "NJ-1000-D", "NJ-1000-E"],
        [],
        True,
        "Spec: 1,000 kVA min; 13,800 V; 480 V; 5.75 % +/-7.5 % (5.31875 to 6.18125); delta-wye; losses max 10.5 kW; 60 Hz. NJ-1000-A: wye-wye -> falls short. NJ-1000-B: 6.5 out of band -> falls short. NJ-1000-C: 10.8 > 10.5 -> falls short. NJ-750: 750 kVA < 1,000 -> falls short. NJ-1000-D: 13,200 V primary -> falls short. NJ-1000-E: 400 V secondary -> falls short. NJ-1000-OEM is the original and is excluded. No supported candidate, so none_supported is true.",
    )


# ---------------------------------------------------------------------------
# Index, author note and verification
# ---------------------------------------------------------------------------


def write_author() -> None:
    text = f"""# Author note

**Author.** An independent AI agent (DeepSeek V4.1 Flash Free), working only from the public documentation listed below. The agent had no access to the Pharos source tree, tests, prior result files, or the tool itself while authoring this set.

**Date.** 2026-12-02.

**Files read.** `README.md`, `docs/INPUTS.md`, `docs/SPECIALISTS.md`, `docs/BLIND_EVAL.md`, the public example scenarios in `blind/` (used only for file naming, `labels.json` shapes, field names and verdict vocabulary), plus the public API schemas `schemas/case_input.schema.json` and `schemas/decision_result.schema.json` for documented output vocabulary. No file under `pharos/`, `tests/` or `eval/results/` was opened, and the tool was not run.

**Contents.** 12 packages, 29 scenarios:

- 15 `check_submittal`: brindle 3 (transformer key-value, European decimal comma, footnote/missing), cobalt 3 (switchgear key-value, Unit-column table, one-model-per-row catalogue), driftwood 3 (transformer catalogue, image-only page, conflicting values), evercrest 3 (short tons/lb, wrapped headers and prose, MVA and voltage range), flint 3 (switchgear lb/kg, Standard-versus-Offered table, footnote).
- 7 `decide`: granite 2 (keep-with-slack, binding constraint elsewhere), hollowbrook 2 (valid switch, unknown approval), ironwood 2 (unreadable evidence, cost above contractual benefit), juniper 1 (elevator route and remediation weeks).
- 7 `find_alternatives`: larkspur 3 (transformer CSV, datasheets, switchgear CSV), mossbank 3 (MVA/kV datasheets, exact impedance, footnote datasheet), nightjar 1 (no supported candidate).

**Difficulty categories covered.** Key-value sheets; multi-column tables with an explicit Unit column; one-model-per-row catalogues with distractor rows; wrapped headers; prose requirements; values only in footnotes; thousands separators; European decimal commas where the locale is declared; kV versus V; MVA versus kVA; lb, short tons and kg; "not less than", "maximum", "+/-7.5 %" and a voltage range; a field stated two different ways; a missing field; an image-only page with no text layer; keep-with-slack; a binding constraint on another PO line; a valid switch; an unknown approval anchor; unreadable evidence; a firm expedite whose cost exceeds the contractual exposure it avoids; a section weight below the elevator limit that still needs a crane because the documented gross lift is over it; and documented remediation weeks added after a route's ready week.

**Debatable calls.**

- Cost above benefit (`ironwood-02`): the time target is met, so `answer` is `yes`, but the complete premium is USD 12,000 above the avoided exposure and there is no open condition. The label therefore uses `buyer_action: keep`, `recommended_option_id: null` and keeps both lines. A reader who treats any date-meeting expedite as the recommended time-based option would instead use `ask` and `t1-rush`; the notes show the arithmetic so the choice can be reviewed.
- Valid switch (`hollowbrook-01`): `recommended_option_id` is `null` because the substitute is not one of the schedule's `options` entries. The action is `switch` and the next call is the alternate supplier. `line_actions` is omitted rather than inventing a switch vocabulary for a PO line.
- Unknown approval (`hollowbrook-02`) and unreadable evidence (`ironwood-01`): both use `answer: needs_data` and `max_recoverable_weeks: null` because the alternate cannot be placed on the project calendar. The baseline weeks are still shown in `notes`.
- Image-only pages (`driftwood-02`, `ironwood-01`): the pages are rendered as images with no text layer. The labels treat fields that appear only there as `unreadable` (submittal check) or unavailable for a calendar claim (decision), not as `missing` or "not stated".
- `juniper-01`: the crane route is ready at week 34 and the schedule documents 4 remediation weeks. The label adds the remediation after the route's ready week (effective week 38), following the documented conservative rule in `BLIND_EVAL.md`.
- European locale (`brindle-02`): both documents declare decimal comma and dot thousands at the top, so `2.600 kVA` is read as 2,600 kVA and `5,75 %` as 5.75 %.
"""
    (ROOT / "AUTHOR.md").write_text(text, encoding="utf-8")


def verify() -> None:
    missing = []
    for entry in INDEX:
        folder = ROOT / entry["id"]
        if not (folder / "labels.json").exists():
            missing.append(str(folder / "labels.json"))
    if missing:
        raise SystemExit("missing labels: " + ", ".join(missing))
    for path in ROOT.rglob("*.pdf"):
        reader = PdfReader(str(path))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        if MARKER not in text:
            # An image-only page has no text layer; its marker is in the image.
            # Such a document must still have the marker on a readable page.
            raise SystemExit(f"marker missing from readable text: {path}")
    for path in ROOT.rglob("*.txt"):
        if path.name.startswith("_tmp"):
            continue
        if MARKER not in path.read_text(encoding="utf-8"):
            raise SystemExit(f"marker missing: {path}")
    for path in ROOT.rglob("*.csv"):
        if MARKER not in path.read_text(encoding="utf-8"):
            raise SystemExit(f"marker missing: {path}")


def main() -> None:
    brindle()
    cobalt()
    driftwood()
    evercrest()
    flint()
    granite()
    hollowbrook()
    ironwood()
    juniper()
    larkspur()
    mossbank()
    nightjar()
    write_json(ROOT / "INDEX.json", INDEX)
    write_author()
    verify()
    print(f"wrote {len(INDEX)} scenarios in {ROOT}")


if __name__ == "__main__":
    main()
