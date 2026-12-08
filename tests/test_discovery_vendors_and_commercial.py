"""Comprehensive tests for expanded equipment catalog, vendor intelligence, and commercial bid leveling v2."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from pharos.bids import (
    BidCashFlowInput,
    BidEvidence,
    BidLevelRequest,
    BidRequirement,
    BidTCOInput,
    PaymentMilestone,
    TCOParameters,
    WarrantyBenchmarkBasis,
    WarrantyTerms,
    build_bid_from_extracted_terms,
    compare_bid_cashflows,
    compare_warranties,
    compute_bid_tco,
    compute_cashflow_npv,
    level_bids,
    rank_bids_by_tco,
)
from pharos.equipment_catalog import (
    EQUIPMENT_CATEGORIES,
    DiscoveryBenchmarkCase,
    benchmark_category_detection,
    cooling_to_kw,
    cooling_to_tons,
    cop_from_kw_per_ton,
    current_to_a,
    detect_equipment_category,
    eer_to_cop,
    efficiency_to_pct,
    evaluate_discovery_benchmark,
    flow_to_gpm,
    flow_to_lps,
    get_applicable_fields,
    kw_per_ton_from_cop,
    normalize_field_value,
    temp_to_c,
    time_to_ms,
)
from pharos.scope import extract_commercial_terms
from pharos.vendors import (
    COUNTRY_RULEBOOKS,
    CallableVerifier,
    CorporateEntityGraph,
    CountryQualificationInput,
    DocumentSignatureInfo,
    EntityNode,
    SourcingEvaluationRequest,
    StaticTableVerifier,
    VendorSourcingRecord,
    VerificationQuery,
    VerificationResult,
    VerifierRegistry,
    _same_entity,
    are_related_entities,
    assess_concentration_risk,
    classify_document_verification,
    evaluate_country_qualification,
    evaluate_international_sourcing,
    normalize_country,
    resolve_entity_name,
    run_public_record_checks,
)


# =============================================================================
# 1. Equipment Catalog (T1.3, T1.8)
# =============================================================================

@pytest.mark.parametrize(
    ("expected", "text"),
    [
        ("transformer", "2500 kVA Oil-Filled Pad-Mounted Power Transformer, Dyn11, ONAF"),
        ("generator", "2000 kW Standby Diesel Generator Set with Xd' subtransient reactance 14%"),
        ("switchgear", "15 kV Metal-Clad Switchgear with 2000A main bus and control-power transformers"),
        ("ups", "500 kVA Double-Conversion Modular UPS with static bypass and Li-ion battery cabinet"),
        ("chiller", "800 TR Water-Cooled Centrifugal Chiller, 0.56 kW/ton IPLV, R-134a"),
        ("pdu", "300 kVA Floor-Mounted Power Distribution Unit (PDU) with 42-pole branch circuits and K-factor"),
        ("busway", "4000A Copper Sandwich Busway with plug-in tap-off boxes, IP54"),
        ("breaker", "3200A Drawout Air Circuit Breaker (ACB), 65 kA interrupting rating, electronic trip unit"),
        ("ats", "1600A Closed-Transition Automatic Transfer Switch (ATS) with bypass-isolation"),
    ],
)
def test_equipment_category_detection_all_nine_categories(expected: str, text: str):
    res = detect_equipment_category(text)
    assert res.category == expected
    assert res.confidence > 0.5
    assert res.applicable_fields == get_applicable_fields(expected)
    assert len(res.applicable_fields) >= 8


def test_equipment_catalog_metadata_and_unit_normalization():
    assert set(EQUIPMENT_CATEGORIES.keys()) == {
        "transformer", "generator", "switchgear", "ups", "chiller", "pdu", "busway", "breaker", "ats"
    }
    assert cooling_to_kw(100.0, "TR") == pytest.approx(351.685, rel=1e-3)
    assert cooling_to_tons(351.68528421, "kW") == pytest.approx(100.0, rel=1e-4)
    assert flow_to_gpm(10.0, "L/s") == pytest.approx(158.503, rel=1e-3)
    assert flow_to_lps(158.5032314, "gpm") == pytest.approx(10.0, rel=1e-4)
    assert temp_to_c(44.0, "°F") == pytest.approx(6.6667, rel=1e-3)
    assert temp_to_c(300.0, "K") == pytest.approx(26.85, rel=1e-3)
    assert efficiency_to_pct(0.965, "ratio") == pytest.approx(96.5)
    assert cop_from_kw_per_ton(0.586) == pytest.approx(6.001, rel=1e-3)
    assert kw_per_ton_from_cop(6.0) == pytest.approx(0.5861, rel=1e-3)
    assert eer_to_cop(12.0) == pytest.approx(3.51685, rel=1e-3)
    assert current_to_a(65.0, "kA") == pytest.approx(65000.0)
    assert time_to_ms(0.5, "cycles_60hz") == pytest.approx(8.3333, rel=1e-3)

    val, unit = normalize_field_value("cooling_capacity_tons", 703.37, "kW")
    assert unit == "TR"
    assert val == pytest.approx(200.0, rel=1e-3)


def test_discovery_recall_precision_benchmark_helper():
    samples = [
        ("c1", "ups", "750 kVA Double-Conversion UPS with VRLA battery runtime 15 min"),
        ("c2", "chiller", "500 ton air-cooled screw chiller, R-513A, chilled water 44F"),
        ("c3", "pdu", "225 kVA Remote Power Panel / PDU with subfeed breakers"),
        ("c4", "busway", "3200A aluminum feeder busduct / busway"),
        ("c5", "breaker", "1200A Molded Case Circuit Breaker (MCCB), 50 kA"),
        ("c6", "ats", "800A Static Transfer Switch (STS) with 4 ms transfer time"),
    ]
    report = benchmark_category_detection(samples)
    assert report.total_cases == 6
    assert report.exact_match_rate == 1.0
    assert report.micro_precision == 1.0
    assert report.micro_recall == 1.0
    assert report.macro_f1 == 1.0

    # Multi-item candidate discovery precision/recall test
    multi = [
        DiscoveryBenchmarkCase(
            case_id="m1", category="ups",
            expected_items=["Vertiv EXL S1", "Eaton 93PM", "Schneider Galaxy VX"],
            predicted_items=["Vertiv EXL S1", "Eaton 93PM", "WrongModel X"],
        ),
    ]
    m_report = evaluate_discovery_benchmark(multi)
    assert m_report.micro_precision == pytest.approx(2 / 3, rel=1e-3)
    assert m_report.micro_recall == pytest.approx(2 / 3, rel=1e-3)


# =============================================================================
# 2. Vendors: Entity Resolution, Sourcing/Incoterms, Concentration, Rulebooks,
#    Document Classification, and Pluggable Verifiers
# =============================================================================

def test_international_legal_suffixes_dba_and_corporate_graph():
    assert _same_entity("Siemens Energy GmbH", "Siemens Energy")
    assert _same_entity("Schneider Electric S.A.", "Schneider Electric")
    assert _same_entity("Philips B.V.", "Philips")
    assert _same_entity("Nidec K.K.", "Nidec")
    assert _same_entity("Apex Power Pty. Ltd.", "Apex Power")

    graph = CorporateEntityGraph(nodes=[
        EntityNode(canonical_name="GlobalGrid Holdings AG", subsidiaries=["GridPower GmbH", "GridPower US Inc."]),
        EntityNode(
            canonical_name="GridPower GmbH",
            aliases=["GridPower Europe"],
            dba_names=["GridTech Solutions"],
            parent_entity="GlobalGrid Holdings AG",
            affiliates=["GridPower US Inc."],
        ),
        EntityNode(
            canonical_name="GridPower US Inc.",
            parent_entity="GlobalGrid Holdings AG",
            affiliates=["GridPower GmbH"],
        ),
    ])

    res = resolve_entity_name("GridPower GmbH dba GridTech Solutions", graph)
    assert res.canonical_name == "GridPower GmbH"
    assert res.ultimate_parent == "GlobalGrid Holdings AG"

    related, how = are_related_entities("GridPower Europe", "GridPower US Inc.", graph)
    assert related is True
    assert how in {"shared_parent", "affiliate_or_subsidiary"}

    unrelated, _ = are_related_entities("GridPower GmbH", "Independent Power LLC", graph)
    assert unrelated is False


def test_iso3166_normalization_and_international_sourcing_incoterms():
    assert normalize_country("Munich, Germany").alpha2 == "DE"
    assert normalize_country("Deutschland").eu_member is True
    assert normalize_country("UAE").alpha2 == "AE"
    assert normalize_country("KSA").alpha2 == "SA"
    assert normalize_country("U.K.").alpha2 == "GB"

    fob_eval = evaluate_international_sourcing(SourcingEvaluationRequest(
        vendor="EuroSwitch GmbH",
        origin_country="Germany",
        destination_country="United States",
        quoted_price=Decimal("100000.00"),
        currency="USD",
        incoterm="FOB",
        tariff_pct=7.5,
        estimated_freight=Decimal("4500.00"),
        estimated_insurance=Decimal("600.00"),
        customs_clearance_fee=Decimal("400.00"),
        customs_lead_time_weeks=3.0,
    ))
    assert fob_eval.cross_border is True
    assert fob_eval.tariff_amount == Decimal("7500.00")
    assert fob_eval.buyer_freight_adder == Decimal("4500.00")
    assert fob_eval.landed_cost == Decimal("113000.00")

    ddp_eval = evaluate_international_sourcing(SourcingEvaluationRequest(
        vendor="EuroSwitch GmbH",
        origin_country="DE",
        destination_country="US",
        quoted_price=Decimal("110000.00"),
        currency="USD",
        incoterm="DDP",
        tariff_pct=7.5,
        estimated_freight=Decimal("4500.00"),
    ))
    assert ddp_eval.tariff_amount == Decimal("0")
    assert ddp_eval.buyer_freight_adder == Decimal("0")
    assert ddp_eval.landed_cost == Decimal("110000.00")


def test_concentration_risk_catches_shared_parent_and_geo_risk():
    graph = CorporateEntityGraph(nodes=[
        EntityNode(canonical_name="ParentCo AG", subsidiaries=["SubA GmbH", "SubB Inc."]),
        EntityNode(canonical_name="SubA GmbH", parent_entity="ParentCo AG"),
        EntityNode(canonical_name="SubB Inc.", parent_entity="ParentCo AG"),
    ])
    # Two ostensibly separate vendors that share the same corporate parent and country
    report = assess_concentration_risk(
        [
            VendorSourcingRecord(vendor="SubA GmbH", country="Germany", award_share=0.6),
            VendorSourcingRecord(vendor="SubB Inc.", country="DE", award_share=0.4),
        ],
        graph=graph,
    )
    assert report.unique_corporate_groups == 1
    assert report.single_source_risk is True
    assert report.high_geographic_concentration is True
    assert report.risk_level == "critical"

    diversified = assess_concentration_risk([
        VendorSourcingRecord(vendor="Vendor One Inc.", country="US", award_share=0.34),
        VendorSourcingRecord(vendor="Vendor Two GmbH", country="DE", award_share=0.33),
        VendorSourcingRecord(vendor="Vendor Three K.K.", country="JP", award_share=0.33),
    ])
    assert diversified.single_source_risk is False
    assert diversified.risk_level == "low"


def test_country_rulebooks_all_seven_jurisdictions():
    assert set(COUNTRY_RULEBOOKS.keys()) == {"US", "EU", "UK", "AE", "SA", "IN", "SG"}
    res_sa = evaluate_country_qualification(CountryQualificationInput(
        vendor="Gulf Power Co.",
        country="KSA",
        registrations=["Commercial Registration (CR)", "Chamber of Commerce"],
        tax_ids=["ZATCA VAT Certificate"],
        product_standards=["SASO / SABER", "SEC vendor approval"],
    ))
    assert res_sa.rulebook_code == "SA"
    assert res_sa.status == "pass"
    assert res_sa.completeness == 1.0

    res_in = evaluate_country_qualification(CountryQualificationInput(
        vendor="Bharat Switchgear Pvt Ltd",
        country="IN",
        registrations=["MCA / CIN Incorporation"],
        tax_ids=["PAN"],  # missing GSTIN
        product_standards=["BIS / ISI"],  # missing CEA / IS
    ))
    assert res_in.status == "needs_data"
    assert len(res_in.missing_tax_ids) == 1


def test_document_signature_classification_and_pluggable_verifiers():
    crypto_doc = classify_document_verification(DocumentSignatureInfo(
        document_name="bid_bond.pdf", has_signature=True, signature_type="x509",
        signer_name="Jane Doe", signature_verified=True,
    ))
    assert crypto_doc.tier == "cryptographically_verified"
    assert crypto_doc.trust_weight == 1.0

    wet_doc = classify_document_verification(DocumentSignatureInfo(
        document_name="coi.pdf", has_signature=True, signature_type="wet_ink",
        signer_name="John Smith",
    ))
    assert wet_doc.tier == "signed"
    assert wet_doc.trust_weight == 0.75

    unsigned_doc = classify_document_verification(DocumentSignatureInfo(document_name="draft.pdf"))
    assert unsigned_doc.tier == "unsigned"
    assert unsigned_doc.binding_eligible is False

    tampered = classify_document_verification(DocumentSignatureInfo(
        document_name="bad.pdf", has_signature=True, signature_type="pkcs7",
        signer_name="X", signature_verified=False, tamper_detected=True,
    ))
    assert tampered.tier == "invalid_signature"

    # Pluggable verifiers
    reg = VerifierRegistry()
    reg.register(StaticTableVerifier(
        name="corp_snapshot",
        record_types=("corporate_registry", "contractor_license"),
        records=[
            {"record_type": "corporate_registry", "entity_name": "Acme Power Inc.", "identifier": "DE-12345", "expires_on": "2028-01-01"},
            {"record_type": "contractor_license", "entity_name": "Acme Power Inc.", "identifier": "LIC-999", "expires_on": "2025-01-01"},
        ],
    ))
    reg.register(CallableVerifier(
        name="sanctions_api",
        record_types=("sanctions_debarment",),
        fn=lambda q: VerificationResult(
            query=q, verifier_name="sanctions_api", status="verified", details="Clear on OFAC/SAM."
        ),
    ))

    report = run_public_record_checks(
        [
            VerificationQuery(record_type="corporate_registry", entity_name="Acme Power Inc.", identifier="DE-12345", as_of=date(2026, 6, 1)),
            VerificationQuery(record_type="contractor_license", entity_name="Acme Power Inc.", identifier="LIC-999", as_of=date(2026, 6, 1)),
            VerificationQuery(record_type="sanctions_debarment", entity_name="Acme Power Inc.", as_of=date(2026, 6, 1)),
            VerificationQuery(record_type="tax_compliance", entity_name="Acme Power Inc.", as_of=date(2026, 6, 1)),
        ],
        registry=reg,
    )
    assert report.overall_status == "flagged"  # expired contractor license
    statuses = {r.query.record_type: r.status for r in report.results}
    assert statuses["corporate_registry"] == "verified"
    assert statuses["contractor_license"] == "expired"
    assert statuses["sanctions_debarment"] == "verified"
    assert statuses["tax_compliance"] == "unverified_offline"


# =============================================================================
# 3. Commercial Bid Leveling: NPV, TCO, Warranty, Quote Adapter, 30+ Bids
# =============================================================================

def test_cashflow_npv_comparison():
    front_loaded = BidCashFlowInput(
        vendor="FrontLoaded Co",
        total_price=Decimal("1000000.00"),
        currency="USD",
        milestones=[
            PaymentMilestone(label="PO Signing", percentage=80.0, month_offset=0),
            PaymentMilestone(label="Delivery", percentage=20.0, month_offset=6),
        ],
    )
    back_loaded = BidCashFlowInput(
        vendor="BackLoaded Co",
        total_price=Decimal("1020000.00"),
        currency="USD",
        milestones=[
            PaymentMilestone(label="PO Signing", percentage=10.0, month_offset=0),
            PaymentMilestone(label="Delivery", percentage=40.0, month_offset=6),
            PaymentMilestone(label="Commissioning", percentage=50.0, month_offset=18),
        ],
    )
    cmp_res = compare_bid_cashflows([front_loaded, back_loaded], annual_wacc=0.10)
    npv_by_vendor = {r.vendor: r.npv_total for r in cmp_res.results}
    assert npv_by_vendor["BackLoaded Co"] < npv_by_vendor["FrontLoaded Co"]
    assert cmp_res.ranked_vendors_by_npv[0] == "BackLoaded Co"


def test_tco_with_loss_capitalization_maintenance_energy_spares():
    params = TCOParameters(
        evaluation_years=15,
        annual_wacc=0.08,
        no_load_loss_capitalization_per_kw=5000.0,
        load_loss_capitalization_per_kw=1800.0,
        electricity_rate_per_kwh=0.10,
        annual_operating_hours=8760.0,
        load_factor=0.70,
    )
    cheap_capex_high_loss = BidTCOInput(
        vendor="CheapCapex",
        capex_price=Decimal("400000.00"),
        currency="USD",
        no_load_loss_kw=8.0,
        load_loss_kw=28.0,
        annual_maintenance_cost=Decimal("12000.00"),
        spares_package_cost=Decimal("25000.00"),
    )
    high_eff = BidTCOInput(
        vendor="HighEfficiency",
        capex_price=Decimal("440000.00"),
        currency="USD",
        no_load_loss_kw=3.0,
        load_loss_kw=14.0,
        annual_maintenance_cost=Decimal("8000.00"),
        spares_package_cost=Decimal("15000.00"),
    )
    tco_cmp = rank_bids_by_tco([cheap_capex_high_loss, high_eff], params)
    assert tco_cmp.lowest_tco_vendor == "HighEfficiency"
    r_cheap = compute_bid_tco(cheap_capex_high_loss, params)
    assert r_cheap.loss_capitalization_cost == Decimal("90400.00")


def test_warranty_duration_start_trigger_and_exclusions():
    basis = WarrantyBenchmarkBasis(
        required_duration_months=24,
        preferred_start_trigger="commissioning",
        project_storage_delay_months=6,
        require_labor=True,
        require_parts=True,
        disallowed_exclusions=["travel", "consumables"],
    )
    w_comm = WarrantyTerms(
        vendor="Vendor A", duration_months=24, start_trigger="commissioning",
        includes_labor=True, includes_parts=True, exclusions=[],
    )
    w_ship = WarrantyTerms(
        vendor="Vendor B", duration_months=24, start_trigger="shipment",
        includes_labor=True, includes_parts=True, exclusions=["Travel expenses excluded"],
    )
    w_cap = WarrantyTerms(
        vendor="Vendor C", duration_months=24, start_trigger="commissioning",
        max_shelf_life_months=27, includes_labor=True, includes_parts=True,
    )
    res = compare_warranties([w_comm, w_ship, w_cap], basis)
    by_v = {r.vendor: r for r in res.reviews}
    assert by_v["Vendor A"].compliant is True
    assert by_v["Vendor A"].effective_operating_months == 24
    assert by_v["Vendor B"].compliant is False
    assert by_v["Vendor B"].effective_operating_months == 18
    assert by_v["Vendor B"].gap_months == 6
    assert len(by_v["Vendor B"].flagged_exclusions) == 1
    assert by_v["Vendor C"].effective_operating_months == 21  # capped by 27 - 6


def test_arbitrary_quotation_adapter_and_30_plus_competing_bids_benchmark():
    sample_quote = """
    Vendor: Alpha Switchgear Corp.
    Currency: USD
    Valid Through: 2026-12-31
    Incoterm: DDP
    Payment Terms: 20% PO Signing, 50% FAT, 30% Commissioning
    Warranty: 24 months from commissioning

    | Item | Description | Qty | Unit | Unit Price | Extended | Status |
    | --- | --- | --- | --- | --- | --- | --- |
    | eq-1 | 15kV Metal-Clad Switchgear | 2 | each | $180,000.00 | $360,000.00 | Included |
    | svc-1 | Field Commissioning | 1 | lot | $15,000.00 | $15,000.00 | Included |
    """
    extracted = extract_commercial_terms(sample_quote, document="alpha_quote.txt")
    assert extracted.vendor == "Alpha Switchgear Corp."
    assert extracted.currency == "USD"
    assert extracted.quoted_subtotal == Decimal("375000.00")
    assert extracted.incoterm == "DDP"
    assert len(extracted.payment_milestones) == 3
    assert extracted.warranty_months == 24
    assert extracted.warranty_trigger == "commissioning"

    bid_from_quote = build_bid_from_extracted_terms(extracted)
    assert bid_from_quote.vendor == "Alpha Switchgear Corp."
    assert len(bid_from_quote.lines) == 2

    # 30+ competing complex bids benchmark (T7.14)
    reqs = [
        BidRequirement(
            id="eq-1", item="15kV Switchgear Lineup", quantity=Decimal("2"), unit="each",
            evidence=BidEvidence(document="rfq.pdf", page=1, quote="2 each 15kV Switchgear Lineup"),
        ),
        BidRequirement(
            id="svc-1", item="Field Commissioning", quantity=Decimal("1"), unit="lot",
            evidence=BidEvidence(document="rfq.pdf", page=1, quote="1 lot Field Commissioning"),
        ),
    ]
    bids = [bid_from_quote]
    for i in range(1, 35):  # total = 35 competing bids
        v_name = f"Bidder-{i:02d}"
        eq_price = Decimal(str(350000 + i * 2500))
        svc_price = Decimal(str(20000 + (i % 5) * 1000))
        # Inject realistic commercial exceptions on some bids
        svc_status = "excluded" if i in {5, 12, 27} else "included"
        subtotal = eq_price if svc_status == "excluded" else (eq_price + svc_price)
        currency = "EUR" if i == 30 else "USD"
        valid_dt = date(2026, 1, 1) if i == 31 else date(2026, 12, 31)
        lines = [
            {
                "id": "eq-1", "status": "included", "quantity": Decimal("2"), "unit": "each",
                "extended_price": eq_price,
                "evidence": BidEvidence(document=f"{v_name}.pdf", page=1, quote=f"eq-1 {eq_price}"),
            },
            {
                "id": "svc-1", "status": svc_status, "quantity": Decimal("1"), "unit": "lot",
                "extended_price": None if svc_status == "excluded" else svc_price,
                "evidence": BidEvidence(document=f"{v_name}.pdf", page=1, quote=f"svc-1 {svc_status}"),
            },
        ]
        from pharos.bids import BidLine, CommercialBid
        bids.append(CommercialBid(
            vendor=v_name,
            currency=currency,
            quoted_subtotal=subtotal,
            subtotal_evidence=BidEvidence(document=f"{v_name}.pdf", page=1, quote=f"Subtotal {subtotal}"),
            valid_through=valid_dt,
            validity_evidence=BidEvidence(document=f"{v_name}.pdf", page=1, quote=f"Valid {valid_dt}"),
            lines=[BidLine(**ln) for ln in lines],
        ))

    leveled = level_bids(BidLevelRequest(
        requirements=reqs,
        bids=bids,
        decision_as_of=date(2026, 6, 1),
        currency="USD",
    ))
    assert len(leveled.reviews) == 35
    assert len(leveled.comparable_vendors_by_price) == 30  # 35 - 3 excluded - 1 EUR - 1 expired
    assert leveled.comparable_vendors_by_price[0] == "Bidder-01"
    # Excluded-scope bids get median planning plugs from the 30 clean peers
    by_v = {r.bid.vendor: r for r in leveled.reviews}
    assert by_v["Bidder-05"].planning_total is not None
    assert by_v["Bidder-05"].rows["svc-1"].planning_plug is not None
