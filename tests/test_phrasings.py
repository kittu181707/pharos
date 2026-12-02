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
