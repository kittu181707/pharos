from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pharos import api, core
from pharos.checks import ComparableObservation, ProductionRange, WeekFact, estimate_arrival
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

from test_vendors import discovery_request, prequal_request
from pharos.vendors import discover_vendors, prequalify_vendor


@pytest.mark.parametrize("excerpt", [
    "This vendor is not UL listed.",
    "UL listed; Holder: Another Manufacturer LLC",
    "UL listed; Expires 2024-02-02",
    "We applied for UL listed status.",
])
def test_discovery_withholds_unsound_certification(excerpt):
    case = discovery_request()
    case.as_of = date(2026, 12, 3)
    case.registry[0].capabilities[1].quote = excerpt
    assert discover_vendors(case).candidates == []


@pytest.mark.parametrize("change,status", [
    ("wrong_holder", "needs_data"),
    ("negated", "needs_data"),
    ("expiry_mismatch", "needs_data"),
    ("expired", "fail"),
    ("conflicting_records", "needs_data"),
])
def test_certification_evidence_controls_status(change, status):
    case = prequal_request()
    record = case.packet.certifications[0]
    record.certificate_id = "24-1187"
    if change == "wrong_holder":
        record.evidence.quote = record.evidence.quote.replace("Northline Power Systems", "Northline Power Systems East")
    elif change == "negated":
        record.evidence.quote = "Not certified. " + record.evidence.quote
    elif change == "conflicting_records":
        other = record.model_copy(deep=True)
        other.expires_on = date(2028, 5, 30)
        other.evidence.quote = other.evidence.quote.replace("2027-05-30", "2028-05-30")
        case.packet.certifications.append(other)
    else:
        record.expires_on = date(2025, 5, 30)
        if change == "expired":
            record.evidence.quote = record.evidence.quote.replace("2027-05-30", "2025-05-30")
    output = prequalify_vendor(case)
    assert next(row.status for row in output.criteria if row.key == "certification:ISO 9001") == status
    assert output.source_verification == "buyer_excerpts_only"
    assert output.decision_confidence is None


def test_published_capacity_and_safety_values_must_match_the_excerpt():
    case = prequal_request()
    case.packet.capacity[0].evidence.quote = "Gas generators available up to 5 MVA."
    case.packet.safety.emr = 0.4
    result = prequalify_vendor(case)
    outcomes = {row.key: row.status for row in result.criteria}
    assert outcomes["capacity"] == outcomes["safety:emr"] == "needs_data"


def test_unsupported_obligation_is_explicit_and_has_an_exact_quote():
    clause = "The enclosure shall withstand an IP55 witnessed splash test."
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text=f"Transformer rating: 1500 kVA.\n{clause}"),
        DocumentInput(role="alternate", text="Transformer rating: 1500 kVA."),
    ]), Store(":memory:"))
    unresolved = [row for row in result.requirements if row.field.startswith("unassessed:")]
    assert [(row.verdict, row.requirement_evidence[0].quote) for row in unresolved] == [("needs_review", clause)]
    assert unresolved[0].requirement_evidence[0].verified


def test_forecast_refuses_small_samples_and_reconciles_duplicate_observations():
    rows = [ComparableObservation(quoted_weeks=10, actual_weeks=i, source=f"log row {i}", observation_id=str(i))
            for i in range(10, 19)]
    args = dict(quoted_production_weeks=ProductionRange(minimum=10, maximum=10, source="vendor quote"),
                transit_weeks=WeekFact(value=2, source="carrier"),
                approval_week=WeekFact(value=4, source="drawing register"))
    assert estimate_arrival(**args, comparable_observations=[*rows[:-1], rows[0]]).empirical_forecast is None
    result = estimate_arrival(**args, comparable_observations=[*rows, rows[0]])
    forecast = result.empirical_forecast
    assert forecast is not None
    assert (forecast.observations, forecast.order_statistic_rank, forecast.median_arrival_week, forecast.upper_arrival_week) == (9, 9, 20, 24)
    assert len(forecast.sources) == 9
    conflict = rows[0].model_copy(update={"actual_weeks": 99})
    assert estimate_arrival(**args, comparable_observations=[*rows, conflict]).empirical_forecast is None


def test_http_refuses_manifest_document_outside_configured_root(monkeypatch, tmp_path):
    import json

    root = tmp_path / "samples"
    package = root / "package"
    package.mkdir(parents=True)
    (tmp_path / "outside.txt").write_text("Transformer rating: 1500 kVA.", encoding="utf-8")
    (package / "manifest.json").write_text(json.dumps({"documents": [
        {"role": "spec", "path": "../../outside.txt"},
        {"role": "alternate", "text": "Transformer rating: 1500 kVA."},
    ]}), encoding="utf-8")
    monkeypatch.setattr(api, "SAMPLES", root)
    response = TestClient(api.app).post("/api/tools/check-submittal", json={"package_dir": str(package)})
    assert response.status_code == 400
    assert "document root" in response.json()["detail"]


def test_ingestion_rejects_ambiguous_or_malformed_sources():
    from pharos.ingest import load_document

    with pytest.raises(ValueError, match="exactly one"):
        DocumentInput(role="spec", text="spec", path="spec.txt")
    with pytest.raises(ValueError, match="base64"):
        load_document(DocumentInput(role="spec", content_base64="invalid===%%%"))


@pytest.mark.parametrize("qualifier", ["not offered", "not guaranteed", "for reference only"])
def test_supplier_disclaimer_cannot_become_compliance(qualifier):
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text="Transformer rating: 1500 kVA"),
        DocumentInput(role="alternate", text=f"Transformer rating: 1500 kVA ({qualifier})"),
    ]), Store(":memory:"))
    row = next(r for r in result.requirements if r.field == "rated_kva")
    assert row.verdict != "complies"


def test_persisted_locale_transform_preserves_native_page_citations():
    clause = "Rated power 2.600 kVA\nImpedance 5,75 %\nTotal losses 17,8 kW"
    with_native_quotes = CaseInput(case_id="localized", documents=[
        DocumentInput(role="spec", text="Transformer rated power: 2600 kVA"),
        DocumentInput(role="alternate", text=clause),
    ])
    store = Store(":memory:")
    core.check_submittal(with_native_quotes, store)
    result = core.check_submittal(CaseInput(case_id="localized"), store)
    row = next(r for r in result.requirements if r.field == "rated_kva")
    assert row.verdict == "complies"
    evidence = row.submittal_evidence[0]
    assert evidence.quote == "Rated power 2.600 kVA" and evidence.verified
    assert evidence.quote in store.get_page("localized", evidence.sha256, 1)["text"]


def test_labeled_nonmodal_requirements_and_bare_table_rows_hold_the_offer():
    requirements = [
        "Maximum noise level: 65 dBA",
        "Warranty: 60 months",
        "Seismic qualification: IEEE 693",
        "Insulation class H",
        "Enclosure protection: IP55",
        "Coil conductor material: copper",
        "Witness notification    14 business days",
    ]
    specification = "\n".join([
        "Transformer rated power: 1500 kVA",
        *requirements[:-1],
        "Parameter   Required value",
        requirements[-1],
        "Notes",
        "Document reference: commercial appendix",
    ])
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text=specification),
        DocumentInput(role="alternate", text="Transformer rated power: 1500 kVA."),
    ]), Store(":memory:"))
    held = [row for row in result.requirements if row.field.startswith("unassessed:")]
    # Noise, winding material and seismic qualification are typed requirements now: the offer states neither, so each is held as missing.
    typed = {"Maximum noise level: 65 dBA": "sound_level_dba", "Coil conductor material: copper": "winding_material",
             "Seismic qualification: IEEE 693": "seismic_qualification"}
    assert [row.requirement_evidence[0].quote for row in held] == [
        " ".join(line.split()) for line in requirements if line not in typed
    ]
    assert all(row.verdict == "needs_review" and row.requirement_evidence[0].verified for row in held)
    for quote, field in typed.items():
        row = next(r for r in result.requirements if r.field == field)
        assert row.verdict == "missing" and row.requirement_evidence[0].quote == quote


@pytest.mark.parametrize("tail,clause", [
    (" and an auxiliary winding shall be supplied.", "an auxiliary winding shall be supplied."),
    (", and the supplier must provide an auxiliary winding.", "the supplier must provide an auxiliary winding."),
    (" and provide an auxiliary winding.", "provide an auxiliary winding."),
    (" and have a 1500 kVA auxiliary winding.", "have a 1500 kVA auxiliary winding."),
])
def test_cited_rating_does_not_clear_another_obligation_in_the_same_sentence(tail, clause):
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text="Transformer rating: 1500 kVA" + tail),
        DocumentInput(role="alternate", text="Transformer rating: 1500 kVA"),
    ]), Store(":memory:"))
    rating, hold = result.requirements
    assert rating.verdict == "complies"
    assert rating.requirement_evidence[0].quote == "Transformer rating: 1500 kVA"
    assert hold.verdict == "needs_review"
    assert (hold.requirement_evidence[0].quote, hold.requirement_evidence[0].verified) == (clause, True)


def test_two_assessed_obligations_on_one_line_keep_their_own_qualifiers_and_quotes():
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text="Transformer rating shall be 1500 kVA and total losses must be at most 14 kW."),
        DocumentInput(role="alternate", text="Transformer rating: 1400 kVA\nTotal losses: 12 kW"),
    ]), Store(":memory:"))
    assert {row.field: row.verdict for row in result.requirements} == {
        "rated_kva": "deviates", "heat_loss_kw": "complies",
    }


def test_combined_spec_clause_preserves_native_decimal_citations():
    clause = "Die auxiliary winding shall be supplied at 5,5 A."
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", text=f"Transformer rated power: 1.500 kVA and {clause}\nImpedance 5,75 %"),
        DocumentInput(role="alternate", text="Transformer rated power: 1500 kVA\nImpedance 5.75 %"),
    ]), Store(":memory:"))
    checks = {row.field: row for row in result.requirements}
    assert checks["rated_kva"].verdict == "complies"
    assert checks["rated_kva"].requirement_evidence[0].quote == "Transformer rated power: 1.500 kVA"
    hold = next(row for row in result.requirements if row.field.startswith("unassessed:"))
    assert hold.requirement_evidence[0].quote == clause and hold.requirement_evidence[0].verified


def test_unassessed_compound_clause_blocks_purchase_and_library_support():
    package = Path(__file__).resolve().parents[1] / "samples" / "buyer" / "target-tradeoff"
    clause = "an auxiliary winding shall be supplied."
    spec = (package / "spec.txt").read_text(encoding="utf-8").replace("2,500 kVA", f"2,500 kVA and {clause}")
    buyer = DocumentInput(role="spec", name="spec.txt", text=spec)
    documents = [buyer] + [
        DocumentInput(role=role, path=str(package / f"{role}.{extension}"))
        for role, extension in [("alternate", "txt"), ("original", "txt"), ("logistics", "txt"), ("schedule", "json")]
    ]
    result = core.decide_and_ask(CaseInput(recovery_target_weeks=2, documents=documents), Store(":memory:"))
    assert result.buyer_action == "ask" and result.buyer_plan_id is None
    assert clause in result.next_call["why"] and "spec.txt, page 1" in result.next_call["why"]
    assert not next(option for option in result.options if option["id"] == "substitute")["eligible_for_recommendation"]

    library = DocumentInput(role="library", name="offer.csv", text="model,rated_kva,impedance_pct\nA-2500,2500,5.00\n")
    alternatives = core.find_alternatives(CaseInput(documents=[buyer, library]), Store(":memory:"))
    assert alternatives.none_supported and alternatives.candidates[0].verdict == "needs_confirmation"


@pytest.mark.parametrize("excerpt", [
    "Our subcontractor holds ISO 9001 certification.",
    "ISO 9001 certification was withdrawn in 2025.",
    "We intend to obtain ISO 9001 certification.",
    "ISO 9001 consulting services available.",
    "Our customers require ISO 9001 certification.",
])
def test_registry_subject_metadata_cannot_make_nonassertions_current(excerpt):
    case = discovery_request()
    entry = case.registry[0]
    entry.certifications[0].subject = entry.legal_name
    entry.certifications[0].quote = excerpt + f" Holder: {entry.legal_name}"
    assert discover_vendors(case).candidates == []
