"""Native, synthetic PDF regressions for unbound table-continuation cells."""

import base64
import hashlib
from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

FIRST_PAGE = (
    "Transformer electrical data (synthetic fixture)",
    "Model TX-1000 TX-1500 TX-2000",
    "Rated power (kVA) 1000 1500 2000",
    "Total weight (kg) 3000 4000 5000",
)
TITLE = "Electrical data (continued)"
LOSS_ROW = "Total losses 5 40 10 kW"
BUYER = "Rated power: 1500 kVA\nTotal losses: at most 15 kW"


def _pdf(*pages: tuple[str, ...]) -> bytes:
    out = BytesIO()
    pdf = Canvas(out, invariant=True)
    for lines in pages:
        for i, line in enumerate(lines):
            pdf.drawString(50, 740 - 18 * i, line)
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def _buyer(text=BUYER):
    return DocumentInput(role="spec", name="buyer.txt", text=text)


def _offer(data: bytes, role="alternate"):
    return DocumentInput(role=role, name="transformer.pdf", content_base64=base64.b64encode(data).decode())


def _check(data, spec=BUYER):
    result = core.check_submittal(
        CaseInput(documents=[_buyer(spec), _offer(data)], offered_model="TX-1500"),
        Store(":memory:"),
    )
    return result, {row.field: row for row in result.requirements}


def test_native_pdf_headerless_continuation_does_not_false_clear_heat_cap():
    data = _pdf(FIRST_PAGE, (TITLE, LOSS_ROW, "Impedance 5.0 6.0 7.0 %"))
    result, rows = _check(data, BUYER + "\nImpedance: 5 %")
    assert rows["heat_loss_kw"].verdict == "conflicting" and rows["heat_loss_kw"].submittal_value is None
    assert rows["impedance_pct"].verdict == "conflicting" and rows["impedance_pct"].submittal_value is None
    ev, = rows["heat_loss_kw"].submittal_evidence
    assert ev.verified and ev.page == 2 and ev.sha256 == hashlib.sha256(data).hexdigest()
    assert ev.quote == f"{TITLE} | {LOSS_ROW}" and "same-page model binding" in rows["heat_loss_kw"].notes[0]
    assert any("continued table" in warning for warning in result.table_warnings)
    # A clean prior-page field is not withheld over a different continuation row.
    power = rows["rated_kva"]
    assert power.verdict == "complies" and power.submittal_value == 1500
    assert power.submittal_evidence[0].verified and power.submittal_evidence[0].page == 1


def test_unbound_continuation_never_applies_previous_page_or_default_unit():
    data = _pdf((*FIRST_PAGE, "Impedance (%) 5 6 7"), (TITLE, "Impedance 5 8 7"))
    _, rows = _check(data, BUYER + "\nImpedance: 6 %")
    item = rows["impedance_pct"]
    assert item.verdict == "conflicting" and item.submittal_value is None
    assert {(ev.page, "Impedance 5 8 7" in ev.quote) for ev in item.submittal_evidence} == {(1, False), (2, True)}


def test_disputed_field_keeps_both_unbound_and_previously_bound_citations():
    page_one = (*FIRST_PAGE, "Total losses (kW) 8 10 12")
    _, rows = _check(_pdf(page_one, (TITLE, LOSS_ROW)))
    heat = rows["heat_loss_kw"]
    assert heat.verdict == "conflicting" and heat.submittal_value is None
    assert {ev.page for ev in heat.submittal_evidence} == {1, 2}
    assert all(ev.verified for ev in heat.submittal_evidence)
    assert rows["rated_kva"].verdict == "complies"


def test_reordered_local_model_header_and_local_units_are_authoritative_for_its_cells():
    page_two = (TITLE, "Model TX-2000 TX-1000 TX-1500", "Total losses (W) 5000 40000 10000", "Impedance (%) 7.0 5.0 6.0")
    _, rows = _check(_pdf(FIRST_PAGE, page_two))
    heat = rows["heat_loss_kw"]
    assert heat.verdict == "complies" and heat.submittal_value == 10
    ev, = heat.submittal_evidence
    assert ev.page == 2 and ev.verified
    assert "Model TX-2000 TX-1000 TX-1500" in ev.quote and "(W)" in ev.quote


def test_clean_prior_page_heat_value_is_not_held_for_a_different_unbound_continuation():
    page_one = (*FIRST_PAGE, "Total losses (kW) 8 10 12")
    page_two = (TITLE, "Impedance (%) 5.0 6.0 7.0")
    _, rows = _check(_pdf(page_one, page_two), BUYER + "\nImpedance: 5 %")
    assert rows["impedance_pct"].verdict == "conflicting"
    heat = rows["heat_loss_kw"]
    assert heat.verdict == "complies" and heat.submittal_value == 10
    assert all(ev.page == 1 and ev.verified for ev in heat.submittal_evidence)


def test_later_unrelated_numeric_prose_does_not_join_the_continued_row_block():
    page_two = (TITLE, "Impedance (%) 5.0 6.0 7.0", "Standalone offer guarantee", "Total losses: 10 kW")
    _, rows = _check(_pdf(FIRST_PAGE, page_two), BUYER + "\nImpedance: 5 %")
    assert rows["impedance_pct"].verdict == "conflicting"
    loss = rows["heat_loss_kw"]
    assert loss.verdict == "complies" and loss.submittal_evidence[0].quote == "Total losses: 10 kW"


def test_third_page_orphans_do_not_reuse_first_page_models():
    data = _pdf(FIRST_PAGE, (TITLE, "Impedance (%) 5.0 6.0 7.0"), (TITLE, LOSS_ROW))
    _, rows = _check(data)
    heat = rows["heat_loss_kw"]
    assert heat.verdict == "conflicting" and heat.submittal_value is None
    assert heat.submittal_evidence[0].page == 3


def test_alternatives_never_grant_support_based_on_the_unbound_continuation():
    data = _pdf(FIRST_PAGE, (TITLE, LOSS_ROW, "Impedance (%) 5.0 6.0 7.0"))
    result = core.find_alternatives(CaseInput(documents=[_buyer(), _offer(data, "library")]), Store(":memory:"))
    assert result.none_supported and len(result.candidates) == 3
    target = next(candidate for candidate in result.candidates if candidate.model == "TX-1500")
    row = next(requirement for requirement in target.requirements if requirement.field == "heat_loss_kw")
    assert target.verdict == "needs_confirmation" and row.verdict == "conflicting"
    assert row.submittal_evidence[0].page == 2 and row.submittal_evidence[0].verified
