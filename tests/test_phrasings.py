"""Realistic phrasings that are easy to miss: readiness, model prefixes and clause-scoped windings."""
from __future__ import annotations

from pharos import extract, ingest
from pharos.schemas import DocumentInput


def fields(text: str, role: str = "alternate", offered: str | None = None):
    doc = ingest.load_document(DocumentInput(role=role, text=text, name=f"{role}.txt"))
    return extract.extract_document(doc, offered_model=offered)


def test_on_site_readiness_is_a_lead_time_with_an_order_start():
    f = fields("On-site readiness 18 weeks from order release\n")
    assert f["lead_time_weeks"].value == 18
    assert f["lead_time_start"].value == "order"


def test_readiness_from_drawing_approval_sets_the_approval_start():
    f = fields("Production lead time 24 weeks from drawing approval\n")
    assert f["lead_time_weeks"].value == 24
    assert f["lead_time_start"].value == "approval"


def test_offered_model_prefix_is_an_identity_line():
    f = fields("Supplier: Fictional Works\nOffered model: TX-2500-HV\n")
    assert f["model"].value == "TX-2500-HV"
    assert f["model"].status == "documented"


def test_label_first_rating_with_parenthesised_unit():
    f = fields("Rated power (kVA): 2,500 minimum\n", role="spec")
    assert f["rated_kva"].value == 2_500
    assert f["rated_kva"].qualifier == "min"


def test_shall_not_exceed_is_a_maximum_requirement():
    f = fields("Total weight shall not exceed 7,000 kg.\n", role="spec")
    assert f["total_weight_kg"].value == 7_000
    assert f["total_weight_kg"].qualifier == "max"


def test_clause_scoped_winding_is_not_read_backwards():
    f = fields("Connections: delta primary, wye secondary\n", role="spec")
    assert f["winding_config"].value == "delta-wye"


def test_voltage_range_is_a_band_not_an_exact_value():
    from pharos import core
    from pharos.schemas import CaseInput
    from pharos.store import Store

    docs = [DocumentInput(role="spec", text="SYNTHETIC TEST DOCUMENT\nProject: range check\nRated power: 1,500 kVA\nSecondary voltage 480 V to 504 V\nFrequency: 60 Hz\n", name="spec.txt"),
            DocumentInput(role="alternate", text="SYNTHETIC TEST DOCUMENT\nModel: R-1\nSecondary voltage 492 V\nFrequency: 60 Hz\n", name="alternate.txt")]
    res = core.check_submittal(CaseInput(documents=docs), Store(":memory:"))
    row = next(r for r in res.requirements if r.field == "secondary_voltage_v")
    assert row.verdict == "complies"
    assert row.basis == "480–504 V (range)"


def test_a_not_less_than_power_clause_does_not_hide_a_voltage_in_the_same_pdf_line():
    f = fields("Buyer requirements: rated not less than 1,500 kVA. Primary winding 13.8 kV.\n", role="spec")
    assert f["primary_voltage_v"].value == 13_800


def test_a_wrapped_no_more_than_weight_clause_is_joined_with_verified_evidence():
    f = fields("The completed unit shall weigh\nno more than 5,400 kg.\n", role="spec")
    weight = f["total_weight_kg"]
    assert weight.value == 5_400 and weight.qualifier == "max"
    assert weight.evidence[0].verified
    assert "shall weigh" in weight.evidence[0].quote and "5,400 kg" in weight.evidence[0].quote


def test_a_voltage_band_is_not_a_nominal_offer_or_an_override_of_an_exact_requirement():
    assert fields("Alternate product sheet\nSecondary voltage: 480–504 V\n")["secondary_voltage_v"].status != "documented"
    spec = "Project transformer specification\nSecondary voltage: 480–504 V\nSecondary voltage: 504 V\n"
    assert fields(spec, role="spec")["secondary_voltage_v"].status == "conflicting"


def test_submittal_gross_lift_only_fills_a_missing_project_value():
    from pharos.context import build_context

    def doc(role, text):
        return ingest.load_document(DocumentInput(role=role, text=text, name=f"{role}.txt"))

    alternate = doc("alternate", "Supplier statement\nDocumented gross lift 5,200 kg including skid and rigging\n")
    ctx = build_context("case", {"alternate": alternate}, None, None)
    assert ctx.constraints["gross_lift_kg"].value == 5200

    logistics = doc("logistics", "Project logistics limits\nGross lift: 6,200 kg including rigging\n")
    ctx = build_context("case", {"alternate": alternate, "logistics": logistics}, {"gross_lift_kg": 6500}, None)
    assert ctx.constraints["gross_lift_kg"].status == "conflicting"


def test_csv_enclosure_prefix_matches_the_spec():
    from pharos import core
    from pharos.schemas import CaseInput
    from pharos.store import Store

    docs = [DocumentInput(role="spec", text="Rated voltage: 15 kV\nEnclosure: NEMA 3R\n", name="spec.txt"),
            DocumentInput(role="library", text="manufacturer,model,rated_voltage_kv,nema_type\nFictional Works,SG-1,15,NEMA 3R\n", name="library.csv")]
    res = core.find_alternatives(CaseInput(documents=docs), Store(":memory:"))
    assert [(c.model, c.verdict) for c in res.candidates] == [("SG-1", "supported")]
