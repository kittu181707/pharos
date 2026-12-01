"""Update the judge deck to the seven-job / 14-tool suite and add the vendor slide.

Usage: python scripts/update_judge_deck.py
"""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parent.parent
DECK = ROOT / "docs" / "Pharos-judge-deck.pptx"
INK, MUTED, ACCENT = RGBColor(0x16, 0x20, 0x2C), RGBColor(0x5B, 0x67, 0x76), RGBColor(0x1F, 0x4F, 0xD8)
RED, GREEN, AMBER, BLUE = RGBColor(0xB4, 0x23, 0x18), RGBColor(0x1A, 0x7F, 0x37), RGBColor(0x9A, 0x5B, 0x00), RGBColor(0x1F, 0x4F, 0xD8)
PALE = RGBColor(0xF1, 0xF4, 0xF9)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)

prs = Presentation(DECK)
BLANK = prs.slide_layouts[6]

# This is a one-off migration for the ten-slide deck. Running it again would add a
# duplicate vendor slide and re-delete the seven-job layout, so stop if it is already done.
if len(prs.slides) >= 11 and any(
    sh.has_text_frame and "Seven specialist jobs" in sh.text_frame.text for sh in prs.slides[3].shapes
):
    print("already updated:", DECK)
    raise SystemExit(0)


def text(slide, x, y, w, h, s, size=18, bold=False, color=INK, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    lines = s if isinstance(s, list) else [s]
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        r = p.add_run()
        r.text = line
        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(size), bold, color, "Calibri"
        p.space_after = Pt(4)
    return tb


def bullets(slide, x, y, w, h, items, size=15):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        r = p.add_run()
        r.text = "•  " + item
        r.font.size, r.font.color.rgb, r.font.name = Pt(size), INK, "Calibri"
        p.space_after = Pt(7)
    return tb


def box(slide, x, y, w, h, fill=PALE, line=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill
    if line:
        shape.line.color.rgb = line
    else:
        shape.line.fill.background()
    shape.adjustments[0] = 0.06
    shape.shadow.inherit = False
    return shape


def title(slide, s, sub=None):
    text(slide, 0.6, 0.35, 12.1, 0.9, s, 32, True)
    if sub:
        text(slide, 0.6, 1.1, 12.1, 0.5, sub, 16, False, MUTED)
    bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.6), Inches(0.32), Inches(0.9), Inches(0.06))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT
    bar.line.fill.background()


def footer(slide, n):
    text(slide, 0.6, 7.05, 9, 0.3, "Pharos  |  Kaya AI Grand Challenge, Track 03", 10, False, MUTED)
    text(slide, 12.0, 7.05, 0.8, 0.3, str(n), 10, False, MUTED, PP_ALIGN.RIGHT)


def set_text(shape, value):
    tf = shape.text_frame
    for paragraph in list(tf.paragraphs)[1:]:
        tf._txBody.remove(paragraph._p)
    first = tf.paragraphs[0]
    for run in list(first.runs)[1:]:
        run._r.getparent().remove(run._r)
    if first.runs:
        first.runs[0].text = value
    else:
        first.add_run().text = value


# ---- slide 4: seven jobs, 14 tools
s = prs.slides[3]
for shape in list(s.shapes):
    if shape.shape_id in set(range(5, 22)):
        s.shapes._spTree.remove(shape._element)
for shape in s.shapes:
    if shape.has_text_frame and shape.text_frame.text.strip() == "Six specialists, one server":
        set_text(shape, "Seven specialist jobs, 14 callable tools")
        break
# Locate the subtitle (the 16pt muted line) and keep it.
for shape in s.shapes:
    if shape.has_text_frame and shape.text_frame.text.startswith("Each is callable alone"):
        set_text(shape, "Each is callable alone. Structured JSON in and out; the UI, API and MCP server call the same core.")

jobs = [
    ("Compliance", "check_submittal\ncompare_substitution", "Does it meet the spec? What changed, and what did the supplier never give?"),
    ("Discovery", "find_alternatives\ndiscover_vendors", "Searches a library or registry you supply. Never an open-market guess, never an invented company."),
    ("Change impact", "screen_consequences\ncheck_elevator_load", "Elevator, floor, door, overhead, cooling, one lift. Impedance change goes to the engineer."),
    ("Delivery risk", "assess_delivery_risk\nestimate_arrival\nassess_stage_path", "Weeks recovered at the milestone, a sourced arrival range, the post-handoff critical path."),
    ("Commercial", "level_bids\nlevel_recovery_quote\npreview_expedite", "Scope, arithmetic, delivered cost and the exact expedite quote, with every hold named."),
    ("Vendor PQ", "prequalify_vendor", "Legal, license, insurance, safety, financial and capacity criteria. Missing evidence is a request, not a pass."),
    ("Decision", "recovery_brief", "Options at one milestone, PO lines ranked, a target-aware recommendation and the next calls."),
]
for i, (name, tools, desc) in enumerate(jobs):
    x = 0.6 + i * 1.71
    box(s, x, 1.85, 1.62, 3.3, PALE)
    text(s, x + 0.09, 1.94, 1.44, 0.35, name, 12, True, ACCENT)
    text(s, x + 0.09, 2.31, 1.44, 0.6, tools.split("\n"), 7.5)
    text(s, x + 0.09, 2.95, 1.44, 2.1, desc, 8.5)
box(s, 0.6, 5.35, 12.1, 1.25, INK)
text(s, 0.9, 5.45, 11.5, 1.05, [
    "Every result carries confidence and its basis, named human-review items, and limitations. Missing or unsourced evidence becomes needs_data, never a pass.",
    "Deterministic default path: no model, no network, $0 model API fees. Each call reports latency, model calls, tokens and reported fees.",
], 13, False, WHITE, anchor=MSO_ANCHOR.MIDDLE)

# ---- slide 7: add the vendor evidence rule
s = prs.slides[6]
for shape in s.shapes:
    if shape.has_text_frame and "Requirement beside supplier support" in shape.text_frame.text:
        p = shape.text_frame.add_paragraph()
        r = p.add_run()
        r.text = "•  Vendor discovery needs a source URL and retrieval date; pre-qualification turns missing evidence into needs_data."
        r.font.size, r.font.color.rgb, r.font.name = Pt(14), INK, "Calibri"
        p.space_after = Pt(9)
        break

# ---- slide 10: counters and test count
s = prs.slides[9]
for shape in s.shapes:
    if not shape.has_text_frame:
        continue
    value = shape.text_frame.text.strip()
    if value == "6 + 1":
        set_text(shape, "7 / 14")
    elif value == "specialists plus the recovery brief":
        set_text(shape, "specialist jobs / callable tools")
    elif value.startswith("•  Run locally with uv"):
        for paragraph in shape.text_frame.paragraphs:
            if paragraph.text.startswith("•  Run locally with uv"):
                for run in paragraph.runs[1:]:
                    run._r.getparent().remove(run._r)
                paragraph.runs[0].text = "•  Run locally with uv. 266 passing tests, 4 skipped by design; the workbench and MCP use the same decision code."

# ---- slide 11: vendor discovery and pre-qualification
s = prs.slides.add_slide(BLANK)
title(s, "Discovery and pre-qualification stay source-backed", "Two vendor jobs. Neither invents a company, and a missing certificate is never a pass.")

box(s, 0.6, 1.75, 5.9, 4.35, PALE)
text(s, 0.85, 1.9, 5.4, 0.45, "Discovery  ·  discover_vendors", 17, True, ACCENT)
bullets(s, 0.85, 2.4, 5.4, 3.5, [
    "Input: the buyer's registry, category, capabilities, certifications and location.",
    "Gate: every candidate needs a source URL, retrieval date and a quoted claim for every requirement.",
    "Output: shortlist with matched claims; excluded entries with the reason; none_found says no open-market search.",
    "Sample: Northline shortlisted; four excluded for missing source, missing UL, location or insufficient MVA.",
], 13)

box(s, 6.85, 1.75, 5.85, 4.35, PALE)
text(s, 7.1, 1.9, 5.35, 0.45, "Pre-qualification  ·  prequalify_vendor", 17, True, ACCENT)
bullets(s, 7.1, 2.4, 5.35, 3.5, [
    "Input: an evidence packet plus buyer criteria.",
    "Criteria: legal, license, insurance, safety, financial, litigation, certification and capacity.",
    "Status: pass / flag / fail / needs_data. Missing evidence never becomes a pass.",
    "Sample: 10 pass, 1 flag (2024 litigation), pass_with_flags, confidence 1.0 = 11/11 criteria evidenced.",
], 13)

box(s, 0.6, 6.25, 12.1, 0.65, INK)
text(s, 0.85, 6.3, 11.6, 0.55, "Both return confidence, confidence_basis, needs_human and limitations. A named buyer still decides.", 13, False, WHITE, anchor=MSO_ANCHOR.MIDDLE)
footer(s, 11)

prs.save(DECK)
print("updated", DECK, "slides:", len(prs.slides))
