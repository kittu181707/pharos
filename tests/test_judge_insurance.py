import pytest

from pharos.vendors import PrequalificationRequest, prequalify_vendor


ENTITY = "Tamarack Controls Fabrication Ltd"
ISSUER = "Marsh Candle Assurance"
IDENTIFIER = "CGL-QN82"
EXPIRY = "2028-03-16"


def _record(status="", *, label="Each occurrence", limit=2_400_000, carrier=ISSUER,
            cited_carrier=ISSUER, identifier=IDENTIFIER, limit_basis=None, **updates):
    quote = (f"{ENTITY} | {cited_carrier} | Commercial general liability policy {identifier} | "
             f"{label} USD {limit:,.0f}; expires {EXPIRY}. {status}").strip()
    return {
        "coverage": "general_liability", "carrier": carrier, "holder": ENTITY, "limit": limit,
        "currency": "USD", "expires_on": EXPIRY, "limit_basis": limit_basis,
        "evidence": {"document": "tamarack-coi.txt", "page": 2, "quote": quote}, **updates,
    }


def _evaluate(*records, basis=None, as_of="2027-11-19"):
    request = PrequalificationRequest.model_validate({
        "packet": {
            "legal_name": ENTITY, "packet_source": "Synthetic qualification control", "as_of": as_of,
            "insurance": records,
                "legal": {
                    "legal_name": ENTITY, "registration_id": "MN-742195", "jurisdiction": "MN",
                    "status": "active", "evidence": {"document": "registry.txt",
                        "quote": f"{ENTITY} | Registration MN-742195 | Minnesota | Active"},
                },
        },
        "requirements": {
            "require_litigation_disclosure": False,
            "insurance": [{
                "coverage": "general_liability", "minimum_limit": 2_000_000,
                "currency": "USD", "limit_basis": basis,
            }],
        },
    })
    return next(criterion for criterion in prequalify_vendor(request).criteria
                if criterion.key == "insurance:general_liability")


@pytest.mark.parametrize("text", [
    "This policy has never been cancelled and remains in full force.",
    "No notice of cancellation has been issued. The policy remains active.",
])
def test_negated_cancellation_does_not_undo_current_status(text):
    result = _evaluate(_record(text, policy_id=IDENTIFIER), basis="per_occurrence")
    assert result.status == "pass", result.finding
    assert result.evidence[0].quote.endswith(text)
    assert result.provenance == "buyer_excerpt_only"


@pytest.mark.parametrize("as_of,expected", [("2027-11-19", "needs_data"), ("2027-12-09", "fail")])
def test_effective_date_not_notice_issue_date_sets_policy_end(as_of, expected):
    notice = "Notice of cancellation issued November 12, 2027, effective December 9, 2027."
    result = _evaluate(_record(notice, policy_id=IDENTIFIER), as_of=as_of)
    assert result.status == expected, result.finding
    assert result.evidence[0].quote.endswith(notice)
    if expected == "needs_data":
        assert "not in force" not in result.finding
        assert result.confidence < 1


def test_two_unreconciled_statuses_on_same_policy_are_not_a_clean_fail_or_pass():
    active = _record("Policy status: active.", policy_id=IDENTIFIER)
    ended = _record(f"Policy {IDENTIFIER} was cancelled effective 2027-09-10.", policy_id=IDENTIFIER)
    result = _evaluate(active, ended)
    assert result.status == "needs_data", result.finding
    assert len(result.evidence) == 2


def test_cancellation_of_separately_numbered_policy_does_not_invalidate_current_policy():
    status = "Coverage is active. Policy CGL-QN91 was cancelled effective 2027-10-10."
    result = _evaluate(_record(status, policy_id=IDENTIFIER), basis="per_occurrence")
    assert result.status == "pass", result.finding


def test_bare_notice_does_not_silently_attach_to_policy_id_not_present_in_evidence():
    result = _evaluate(_record("Cancellation effective 2027-09-10.", policy_id="CGL-JJ89"))
    assert result.status == "needs_data", result.finding


@pytest.mark.parametrize("record", [
    _record("Coverage is active.", label="General aggregate", limit_basis="general_aggregate"),
    _record("Coverage is active.", label="General aggregate", limit_basis="per_occurrence"),
    _record("Coverage is active.", label="Each accident", limit_basis="each_accident"),
    _record("Previously issued declaration; current status is not known.", limit_basis="per_occurrence"),
    _record("Coverage is active.", cited_carrier="Foreign Strand Brokerage", limit_basis="per_occurrence"),
    _record("Coverage is active; general aggregate USD 4,800,000.", label="Each occurrence", limit=1_500_000,
            limit_basis="aggregate"),
])
def test_strict_buyer_requirement_holds_for_wrong_basis_or_missing_issuer_status(record):
    result = _evaluate(record, basis="per_occurrence")
    assert result.status == "needs_data", result.finding
    assert result.confidence < 1


def test_legacy_omits_basis_and_policy_status_fields_without_changing_screen():
    record = _record(label="Limit")
    del record["limit_basis"]
    result = _evaluate(record)
    assert result.status == "pass", result.finding


def test_same_quote_with_distinct_limiting_amounts_preserves_the_requested_amount():
    result = _evaluate(_record("Coverage is active; general aggregate USD 4,800,000.",
                               limit_basis="per_occurrence"), basis="per_occurrence")
    assert result.status == "pass", result.finding


def test_true_below_minimum_on_the_correct_basis_is_a_fail():
    result = _evaluate(_record("Coverage is active.", limit=1_500_000), basis="per_occurrence")
    assert result.status == "fail" and "below" in result.finding


@pytest.mark.parametrize("statement,expected", [
    ("Policy status: inactive.", "fail"),
    ("Coverage was withdrawn effective 2027-10-05.", "fail"),
    ("Coverage was withdrawn effective 2027-12-05.", "needs_data"),
    ("This policy was not withdrawn and remains in force.", "pass"),
])
def test_explicit_inactive_withdrawal_status_preserves_date_and_negation(statement, expected):
    result = _evaluate(_record(statement, policy_id=IDENTIFIER))
    assert result.status == expected, result.finding
    assert result.evidence[0].quote.endswith(statement)


@pytest.mark.parametrize("notice,expected", [
    ("Cancellation notice issued.", "fail"),
    ("Cancellation notice issued, effective 2027-12-15.", "needs_data"),
])
def test_legacy_single_anonymous_certificate_screen_is_not_an_issuer_status_claim(notice, expected):
    record = _record(notice)
    record["evidence"]["quote"] = record["evidence"]["quote"].replace(f" policy {IDENTIFIER}", "")
    result = _evaluate(record)
    assert result.status == expected, result.finding
    assert notice in result.finding
    assert "not in force" not in result.finding


def test_numbered_notice_with_no_effective_date_goes_to_human_review():
    result = _evaluate(_record("Notice of cancellation issued.", policy_id=IDENTIFIER))
    assert result.status == "needs_data", result.finding
    assert "confirm the policy identifier and effective status" in result.finding
