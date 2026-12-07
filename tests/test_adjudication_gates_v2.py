from __future__ import annotations

from datetime import date

import pytest

from pharos.adjudication import (
    EvidencePolicy,
    EvidenceRecord,
    RoleAuthorizationError,
    TamperedPayloadError,
    audit_specialist_outputs,
    compute_payload_digest,
    create_adjudication_packet,
    evaluate_adjudication_gate,
    evaluate_evidence_freshness,
    record_adjudication_signoff,
    verify_signoff_signature,
)
from pharos.schemas import Evidence, Finding, FollowUp, ScreenResult

SECRET_KEY = "pharos-test-hmac-secret-key-for-local-test"


def _sample_findings() -> list[Finding]:
    return [
        Finding(
            key="impedance_mismatch",
            topic="electrical",
            label="needs_engineer",
            title="Impedance tolerance exceeds spec band",
            summary="Alternate transformer impedance 5.75% requires EOR review.",
            requirement_evidence=[
                Evidence(
                    document="spec.pdf",
                    role="spec",
                    sha256="a" * 64,
                    page=2,
                    quote="Impedance 5.0% +/- 7.5%",
                    verified=True,
                )
            ],
            supplier_evidence=[
                Evidence(
                    document="alt-quote.pdf",
                    role="alternate",
                    sha256="b" * 64,
                    page=1,
                    quote="Impedance 5.75% nominal",
                    verified=False,
                )
            ],
            follow_up=FollowUp(kind="engineer", question="Accept 5.75% impedance?"),
            confidence=0.85,
        )
    ]


def _sample_payload() -> dict:
    return {
        "case_id": "CASE-101",
        "answer": "only_if",
        "headline": "Switch to alternate subject to EOR impedance approval.",
        "needs_human": ["Confirm rigging crane access window with site planner."],
        "unverified_leads": ["Vendor B verbal stock claim (unconfirmed)"],
    }


@pytest.mark.parametrize(
    "role",
    ["engineer_of_record", "planner", "estimator", "procurement_manager"],
)
def test_create_adjudication_packet_supports_all_target_roles_and_extracts_items(role):
    packet = create_adjudication_packet(
        case_id="CASE-101",
        target_role=role,
        decision_payload=_sample_payload(),
        findings=_sample_findings(),
    )
    assert packet.case_id == "CASE-101"
    assert packet.target_role == role
    assert len(packet.payload_digest) == 64
    assert packet.requires_engineer_signoff is True
    assert packet.auto_approval_blocked is True
    assert "impedance_mismatch" in packet.high_risk_items

    categories = {item.category for item in packet.items}
    assert categories == {"needs_engineer", "needs_human", "unverified_lead"}


def test_payload_digest_is_deterministic_across_key_order():
    p1 = {"b": 2, "a": {"y": 10, "x": 20}, "needs_human": ["check"]}
    p2 = {"needs_human": ["check"], "a": {"x": 20, "y": 10}, "b": 2}
    assert compute_payload_digest(p1) == compute_payload_digest(p2)


def test_create_adjudication_packet_rejects_invalid_inputs():
    with pytest.raises(ValueError, match="case_id"):
        create_adjudication_packet("", "planner", {})
    with pytest.raises(ValueError, match="target_role"):
        create_adjudication_packet("CASE-1", "invalid_role", {})  # type: ignore[arg-type]


def test_hmac_signoff_and_verification_round_trip():
    packet = create_adjudication_packet(
        case_id="CASE-101",
        target_role="engineer_of_record",
        decision_payload=_sample_payload(),
        findings=_sample_findings(),
    )
    record = record_adjudication_signoff(
        packet=packet,
        reviewer_id="eng-42",
        reviewer_role="engineer_of_record",
        disposition="approved",
        rationale="5.75% impedance acceptable with relay tap adjustment.",
        secret_key=SECRET_KEY,
    )
    assert packet.status == "approved"
    assert record.payload_digest == packet.payload_digest
    assert verify_signoff_signature(record, packet, SECRET_KEY) is True
    assert verify_signoff_signature(record, packet, "wrong-key") is False

    # Tampering with the SignOffRecord invalidates HMAC verification
    tampered_record = record.model_copy(update={"rationale": "Auto-approved without review."})
    assert verify_signoff_signature(tampered_record, packet, SECRET_KEY) is False

    gate = evaluate_adjudication_gate(packet, signoff=record, secret_key=SECRET_KEY)
    assert gate.allowed is True
    assert gate.reasons == []


def test_tampered_payload_is_rejected_on_signoff_and_gate():
    packet = create_adjudication_packet(
        case_id="CASE-101",
        target_role="engineer_of_record",
        decision_payload=_sample_payload(),
        findings=_sample_findings(),
    )
    # Mutate payload after digest binding
    packet.decision_payload["answer"] = "yes"

    with pytest.raises(TamperedPayloadError, match="tampered"):
        record_adjudication_signoff(
            packet=packet,
            reviewer_id="eng-42",
            reviewer_role="engineer_of_record",
            disposition="approved",
            rationale="Looks good.",
            secret_key=SECRET_KEY,
        )

    gate = evaluate_adjudication_gate(packet)
    assert gate.allowed is False
    assert any("integrity check failed" in reason for reason in gate.reasons)


def test_role_enforcement_and_high_risk_engineer_block():
    packet = create_adjudication_packet(
        case_id="CASE-101",
        target_role="procurement_manager",
        decision_payload=_sample_payload(),
        findings=_sample_findings(),
    )
    assert packet.requires_engineer_signoff is True

    # Mismatched reviewer role is rejected
    with pytest.raises(RoleAuthorizationError, match="not authorized"):
        record_adjudication_signoff(
            packet=packet,
            reviewer_id="plan-7",
            reviewer_role="planner",
            disposition="approved",
            rationale="Schedule works.",
            secret_key=SECRET_KEY,
        )

    # Even matching target_role ('procurement_manager') cannot approve needs_engineer items
    with pytest.raises(RoleAuthorizationError, match="engineer_of_record"):
        record_adjudication_signoff(
            packet=packet,
            reviewer_id="pm-9",
            reviewer_role="procurement_manager",
            disposition="approved",
            rationale="Attempting commercial override of EOR item.",
            secret_key=SECRET_KEY,
        )

    # Gate blocks auto-approval when no sign-off is present
    gate_unsigned = evaluate_adjudication_gate(packet)
    assert gate_unsigned.allowed is False
    assert any("sign-off required" in r.lower() for r in gate_unsigned.reasons)

    # Non-approval dispositions (rejected / clarification_requested) are allowed for target_role
    # and keep the gate blocked
    clarification = record_adjudication_signoff(
        packet=packet,
        reviewer_id="pm-9",
        reviewer_role="procurement_manager",
        disposition="clarification_requested",
        rationale="Routing to EOR for impedance sign-off first.",
        secret_key=SECRET_KEY,
    )
    gate_clarify = evaluate_adjudication_gate(packet, signoff=clarification, secret_key=SECRET_KEY)
    assert gate_clarify.allowed is False
    assert any("clarification_requested" in r for r in gate_clarify.reasons)


def test_evidence_expiration_and_revalidation_policies():
    policy = EvidencePolicy(
        quote_max_age_days=30,
        vendor_cert_max_age_days=365,
        insurance_max_age_days=365,
        test_report_max_age_days=180,
        expiring_soon_window_days=10,
    )
    as_of = date(2026, 6, 1)
    records = [
        EvidenceRecord(
            evidence_id="Q-FRESH",
            kind="quote",
            issued_date=date(2026, 5, 20),  # expires 2026-06-19 -> 18 days left
            vendor="Apex Power",
            document="quote-apex.pdf",
        ),
        EvidenceRecord(
            evidence_id="CERT-SOON",
            kind="vendor_cert",
            issued_date=date(2025, 6, 6),  # expires 2026-06-06 -> 5 days left
            vendor="Apex Power",
            document="iso9001.pdf",
        ),
        EvidenceRecord(
            evidence_id="INS-EXPIRED",
            kind="insurance",
            issued_date=date(2025, 5, 1),  # expired 2026-05-01
            vendor="Apex Power",
            document="coi-2025.pdf",
        ),
        EvidenceRecord(
            evidence_id="TEST-MISSING",
            kind="test_report",
            issued_date=None,
            vendor="Apex Power",
            document="type-test.pdf",
        ),
    ]

    report = evaluate_evidence_freshness(records, as_of_date=as_of, policy=policy)
    statuses = {item.evidence_id: item.status for item in report.items}
    assert statuses == {
        "Q-FRESH": "fresh",
        "CERT-SOON": "expiring_soon",
        "INS-EXPIRED": "expired",
        "TEST-MISSING": "missing_date",
    }
    assert report.counts == {"fresh": 1, "expiring_soon": 1, "expired": 1, "missing_date": 1, "inconsistent_dates": 0}
    assert report.auto_approval_blocked is True

    reqs = {r.evidence_id: r for r in report.revalidation_requests}
    assert set(reqs) == {"CERT-SOON", "INS-EXPIRED", "TEST-MISSING"}
    assert reqs["INS-EXPIRED"].priority == "urgent"
    assert reqs["INS-EXPIRED"].requested_action == "revalidate"
    assert reqs["TEST-MISSING"].priority == "urgent"
    assert reqs["TEST-MISSING"].requested_action == "supply_date"
    assert reqs["CERT-SOON"].priority == "proactive"
    assert reqs["CERT-SOON"].requested_action == "renew_soon"

    # Expired evidence blocks adjudication gate even with a valid EOR sign-off
    clean_packet = create_adjudication_packet(
        case_id="CASE-200",
        target_role="engineer_of_record",
        decision_payload={"needs_human": ["Verify test report"]},
        findings=[],
    )
    signoff = record_adjudication_signoff(
        packet=clean_packet,
        reviewer_id="eng-1",
        reviewer_role="engineer_of_record",
        disposition="approved",
        rationale="Technically acceptable.",
        secret_key=SECRET_KEY,
    )
    gate = evaluate_adjudication_gate(
        clean_packet, signoff=signoff, secret_key=SECRET_KEY, evidence_report=report
    )
    assert gate.allowed is False
    assert any("INS-EXPIRED" in reason for reason in gate.reasons)


def test_evidence_explicit_expiry_overrides_policy_window():
    report = evaluate_evidence_freshness(
        [
            {
                "evidence_id": "Q-SHORT",
                "kind": "quote",
                "issued_date": "2026-05-20",
                "expires_date": "2026-05-25",
            }
        ],
        as_of_date="2026-06-01",
    )
    assert report.items[0].status == "expired"
    assert report.auto_approval_blocked is True


def test_specialist_audit_summary_passes_valid_and_flags_violations():
    valid_screen = ScreenResult(
        case_id="CASE-300",
        findings=_sample_findings(),
        missing_project_facts=[],
        summary="One electrical finding routed to engineer of record.",
        confidence=0.85,
        confidence_basis="Backed by spec.pdf and alt-quote.pdf.",
        needs_human=["Engineer of record must review 5.75% impedance."],
        limitations=["Does not verify commercial pricing."],
    )

    bad_schema_and_bounds = {
        "specialist": "bad_estimator",
        "summary": "",
        "confidence": 1.4,
        "confidence_basis": "",
        "needs_human": "not-a-list",
        # missing limitations, missing citations
    }

    bad_handoff = {
        "specialist": "silent_planner",
        "answer": "needs_data",
        "summary": "Missing lead time.",
        "confidence": 0.2,
        "confidence_basis": "Schedule incomplete.",
        "needs_human": [],
        "limitations": ["No schedule date provided."],
        "documents": [{"name": "schedule.json"}],
    }

    summary = audit_specialist_outputs([valid_screen, bad_schema_and_bounds, bad_handoff])
    assert summary.total_outputs == 3
    assert summary.passed_count == 1
    assert summary.failed_count == 2
    assert summary.overall_passed is False
    assert summary.items[0].passed is True
    assert summary.items[1].schema_complete is False
    assert summary.items[1].confidence_valid is False
    assert summary.items[1].has_citations is False
    assert summary.items[2].handoff_compliant is False
    assert summary.issue_counts == {
        "schema_incomplete": 1,
        "missing_citations": 1,
        "confidence_out_of_bounds": 1,
        "handoff_non_compliant": 1,
    }


def test_human_review_flag_and_supplemental_findings_cannot_suppress_source_requirement():
    packet = create_adjudication_packet(
        "new-cutover-41", "procurement_manager",
        {"needs_human": True, "findings": [{"key": "neutral-bond", "label": "needs_engineer"}]},
        findings=[],
    )
    assert packet.requires_engineer_signoff
    assert {item.category for item in packet.items} == {"needs_engineer", "needs_human"}
    with pytest.raises(RoleAuthorizationError):
        record_adjudication_signoff(
            packet, "pm-without-engineering-role", "procurement_manager",
            "approved", "Acknowledged", SECRET_KEY,
        )


@pytest.mark.parametrize("edit", [{"target_role": "planner"}, {"items": []}, {"high_risk_items": []}])
def test_review_context_and_trusted_key_are_required_before_signed_acknowledgment(edit):
    packet = create_adjudication_packet(
        "electrical-cutover-41", "engineer_of_record",
        {"findings": [{"key": "load-step", "label": "needs_engineer"}]},
    )
    record = record_adjudication_signoff(
        packet, "trusted-reviewer", "engineer_of_record", "approved", "Witnessed independent review.", SECRET_KEY,
    )
    assert evaluate_adjudication_gate(packet, record, SECRET_KEY).allowed
    assert evaluate_adjudication_gate(packet, record, SECRET_KEY).authoritative_use is False
    assert not evaluate_adjudication_gate(packet, record).allowed
    modified = packet.model_copy(update=edit)
    assert not verify_signoff_signature(record, modified, SECRET_KEY)
    assert not evaluate_adjudication_gate(modified, record, SECRET_KEY).allowed
    with pytest.raises(TamperedPayloadError):
        record_adjudication_signoff(
            modified, "trusted-reviewer", "engineer_of_record", "approved", "Do not authorize.", SECRET_KEY,
        )


def test_future_and_reversed_evidence_dates_do_not_clear_purchase():
    report = evaluate_evidence_freshness(
        [
            {"evidence_id": "Q-49", "kind": "quote", "issued_date": "2026-09-02"},
            {"evidence_id": "INS-74", "kind": "insurance", "issued_date": "2026-08-01", "expires_date": "2026-07-01"},
            {"evidence_id": "T-86", "kind": "test_report", "issued_date": "2026-09-01", "expires_date": "2026-09-20"},
        ], "2026-09-01",
    )
    assert report.auto_approval_blocked
    assert [item.status for item in report.items] == ["inconsistent_dates", "inconsistent_dates", "fresh"]
    assert [(row.evidence_id, row.requested_action) for row in report.revalidation_requests] == [
        ("Q-49", "revalidate"), ("INS-74", "revalidate"),
    ]


def test_date_and_structural_audits_are_not_authority_and_require_observations():
    with pytest.raises(ValueError, match="bounded evidence records"):
        evaluate_evidence_freshness([], "2026-09-01")
    with pytest.raises(ValueError, match="unique"):
        evaluate_evidence_freshness(
            [{"evidence_id": "duplicate", "kind": "quote", "issued_date": "2026-08-31"}] * 2, "2026-09-01"
        )
    with pytest.raises(ValueError, match="observed"):
        audit_specialist_outputs([])
    report = evaluate_evidence_freshness(
        [{"evidence_id": "Q-UNKNOWN", "kind": "quote", "issued_date": "2026-08-31"}], "2026-09-01"
    )
    assert report.items[0].status == "fresh" and report.authoritative_use is False
