import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def review(spec, offered):
    result = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", name="WWTP RFQ.txt", text="Dry-type transformer T-S3. " + spec),
        DocumentInput(role="alternate", name="Asterion T-S3.txt", text="Asterion T-S3 dry-type transformer. " + offered),
    ]), Store(":memory:"))
    return {row.field: row for row in result.requirements}


def test_audit_same_line_bil_taps_and_temperature_rise():
    rows = review(
        "Capacity: 500 kVA. Primary voltage: 13.8 kV. Secondary voltage: 480 V. Minimum BIL: 95 kV. "
        "Provide two 2.5% taps above and below nominal. Winding temperature rise maximum: 80 C.",
        "Capacity: 500 kVA. Primary voltage: 13.8 kV. Secondary voltage: 480 V. BIL: 60 kV. "
        "No taps furnished. Winding temperature rise: 150 C.",
    )
    for field, required, offered, spec_quote, offer_quote in [
        ("bil_kv", 95, 60, "Minimum BIL: 95 kV.", "BIL: 60 kV."),
        ("tap_configuration", {"above": 2, "below": 2, "above_step_pct": 2.5, "below_step_pct": 2.5},
         {"above": 0, "below": 0}, "Provide two 2.5% taps above and below nominal.", "No taps furnished."),
        ("temperature_rise_c", 80, 150, "Winding temperature rise maximum: 80 C.", "Winding temperature rise: 150 C."),
    ]:
        row = rows[field]
        assert (row.requirement, row.submittal_value, row.verdict) == (required, offered, "deviates")
        assert [(ev.quote, ev.page, ev.verified) for ev in row.requirement_evidence] == [(spec_quote, 1, True)]
        assert [(ev.quote, ev.page, ev.verified) for ev in row.submittal_evidence] == [(offer_quote, 1, True)]
    assert not any(field.startswith("unassessed:") for field in rows)


@pytest.mark.parametrize("bil", [
    "Primary voltage: 13.8 kV, BIL: 95 kV",
    "Basic impulse level: not less than 95 kV BIL",
    "Impulse withstand (BIL): 95 kV (minimum)",
])
def test_labelled_ratings_affirmative_control(bil):
    rows = review(
        f"{bil}; Provide two 2.5% taps above and below nominal; Temperature rise: 150 degrees C maximum rise.",
        "Primary voltage: 13.8 kV; 110 kV BIL; Taps: 2 2.5% below and 2 2.5% above nominal;"
        " Ambient temperature: 40 C; Temperature rise: 207 F.",
    )
    assert rows["bil_kv"].verdict == rows["tap_configuration"].verdict == rows["temperature_rise_c"].verdict == "complies"
    assert rows["temperature_rise_c"].submittal_value == 115
    assert not any(field.startswith("unassessed:") for field in rows)


@pytest.mark.parametrize("ambiguous_buyer", [True, False])
def test_ambiguous_bil_stays_open(ambiguous_buyer):
    ambiguous = "BIL: 60 kV or 95 kV."
    clear = "BIL: 95 kV."
    rows = review(ambiguous if ambiguous_buyer else clear, clear if ambiguous_buyer else ambiguous)
    row = rows["bil_kv"]
    assert row.verdict == "conflicting"
    evidence = row.requirement_evidence if ambiguous_buyer else row.submittal_evidence
    assert any(ev.verified and ev.quote == ambiguous for ev in evidence)


def test_direction_and_temperature_basis_cannot_be_inferred():
    rows = review(
        "Provide two 2.5% taps above and below nominal; Temperature rise maximum: 80 C.",
        "Taps: 1 above and 3 below nominal; Ambient temperature: 40 C.",
    )
    assert rows["tap_configuration"].verdict == "deviates"
    assert rows["temperature_rise_c"].verdict == "missing"
    rows = review(
        "Provide two 2.5% taps above and below nominal; Temperature rise maximum: 80 C.",
        "Taps: 2 above and 2 below nominal; Temperature rise: 65 C or 95 C.",
    )
    assert rows["tap_configuration"].verdict == "needs_review"
    assert rows["temperature_rise_c"].verdict == "conflicting"
