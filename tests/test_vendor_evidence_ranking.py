from datetime import date

from pharos.vendors import VendorClaim, VendorDiscoveryRequest, VendorRegistryEntry, discover_vendors


AS_OF = date(2026, 4, 30)


def _vendor(name, *, cited=False):
    return VendorRegistryEntry(
        legal_name=name, location="Texas", categories=["switchgear"],
        source_url="https://registry.example/" + name.split()[0].lower(),
        retrieved_at=AS_OF,
        capabilities=[VendorClaim(
            value="medium voltage switchgear", quote="We supply medium voltage switchgear.",
            source_url="https://claims.example/" + name.split()[0].lower() if cited else None,
            retrieved_at=AS_OF if cited else None,
        )],
        certifications=[VendorClaim(
            value="ISO 9001", quote=f"Certificate holder: {name}; certified to ISO 9001.",
        )],
    )


def _discover(*rows, limit=10, requirements=True):
    return discover_vendors(VendorDiscoveryRequest(
        category="switchgear",
        as_of=AS_OF,
        registry=list(rows),
        capabilities=["medium voltage switchgear"] if requirements else [],
        certifications=["ISO 9001"] if requirements else [],
        location="Texas" if requirements else None,
        max_candidates=limit,
    ))


def test_rank_prefers_direct_dated_citation_with_same_required_coverage():
    result = _discover(_vendor("Alpha Power"), _vendor("Zeta Power", cited=True))
    zeta, alpha = result.candidates
    assert zeta.legal_name == "Zeta Power"
    assert zeta.evidence_coverage == alpha.evidence_coverage == 1
    assert zeta.score == 0.95 and alpha.score == 0.9
    assert zeta.ranking_evidence.directly_cited_capabilities == 1
    assert zeta.ranking_evidence.directly_cited_certifications == 0
    assert zeta.ranking_evidence.direct_citation_fraction == 0.5
    assert zeta.ranking_evidence.location_evidence == "buyer_registry_label_only"
    assert zeta.matched_capabilities[0].citation_basis == "claim_source_and_date"
    assert zeta.matched_certifications[0].citation_basis == "registry_fallback"
    assert zeta.current_availability == "unknown" and zeta.supplier_risk == "not_assessed"
    assert zeta.decision_confidence is None


def test_claim_selection_uses_dated_citation_and_is_invariant_to_claim_order():
    vendor = _vendor("Example Power")
    undated = vendor.capabilities[0]
    older = undated.model_copy(update={"source_url": "https://claims.example/older", "retrieved_at": date(2025, 1, 1)})
    newer = undated.model_copy(update={"source_url": "https://claims.example/newer", "retrieved_at": date(2026, 1, 1)})
    two_versions = vendor.model_copy(update={"capabilities": [older, undated, newer]})
    first = _discover(two_versions).candidates[0]
    second = _discover(two_versions.model_copy(update={"capabilities": [newer, older, undated]})).candidates[0]
    assert first == second
    assert first.matched_capabilities[0].source_url == newer.source_url
    assert first.ranking_evidence.oldest_evidence_date == newer.retrieved_at
    assert first.ranking_evidence.age_days_at_reference == (AS_OF - newer.retrieved_at).days


def test_fresh_direct_citation_does_not_override_a_contradiction_or_missing_gate():
    contradictory = _vendor("Alpha Power", cited=True)
    contradictory.capabilities.append(VendorClaim(
        value="medium voltage switchgear", quote="We do not supply medium voltage switchgear.",
    ))
    wrong_area = _vendor("Other Power", cited=True)
    wrong_area.location = "Florida"
    result = _discover(contradictory, wrong_area, _vendor("Zeta Power"))
    assert [candidate.legal_name for candidate in result.candidates] == ["Zeta Power"]
    assert len(result.excluded) == 2
    assert any("does not evidence" in row.reason for row in result.excluded)
    assert any("Location" in row.reason for row in result.excluded)


def test_same_evidence_is_tied_even_when_only_one_row_is_shown():
    zeta, alpha = _vendor("Zeta Power"), _vendor("Alpha Power")
    result = _discover(zeta, alpha, limit=1, requirements=False)
    candidate, = result.candidates
    assert candidate.legal_name == "Alpha Power" and candidate.tied_candidate_count == 2
    assert candidate.ranking_evidence.direct_citation_fraction is None
    assert candidate.ranking_evidence.matched_claim_count == 0
    assert not candidate.matched_capabilities
    assert any("omitted by max_candidates=1" in limit for limit in result.limitations)
