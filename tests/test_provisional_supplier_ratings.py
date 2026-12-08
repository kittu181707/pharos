"""A provisional quoted rating cannot satisfy an issued buyer requirement."""
import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def _case(qualification: str, role: str = "alternate") -> tuple[CaseInput, str]:
    line = f"Transformer rated capacity: 1250 kVA ({qualification})."
    return CaseInput(documents=[
        DocumentInput(role="spec", name="issued.txt",
                      text="Project transformer issued procurement requirements.\nRated capacity: 1250 kVA."),
        DocumentInput(role=role, name="manufacturer.txt",
                      text=f"Manufacturer: Example Electrical\nModel: EX-1250\n{line}"),
    ]), line


@pytest.mark.parametrize("qualification", [
    "subject to final confirmation",
    "pending manufacturer confirmation",
    "not yet confirmed",
    "provisional, not a final submittal",
    "subject to written engineering verification",
])
def test_explicitly_provisional_rating_is_held_with_the_original_quote(qualification):
    case, quote = _case(qualification)
    result = core.check_submittal(case, Store(":memory:"))
    row = next(row for row in result.requirements if row.field == "rated_kva")
    assert row.verdict == "conflicting" and row.submittal_value is None
    assert any("Request the confirmed value" in note for note in row.notes)
    assert any(ev.quote == quote and ev.verified and ev.page == 1
               for ev in row.submittal_evidence)


@pytest.mark.parametrize("qualification", [
    "certified final value",
    "shipping subject to a separate purchase order",
    "manufacturing pending",
])
def test_clearly_issued_ratings_and_unrelated_qualifications_are_not_held(qualification):
    case, _ = _case(qualification)
    result = core.check_submittal(case, Store(":memory:"))
    row = next(row for row in result.requirements if row.field == "rated_kva")
    assert row.verdict == "complies" and row.submittal_value == 1250


def test_catalogue_alternative_cannot_get_support_from_provisional_technical_rating():
    case, _ = _case("subject to final manufacturer confirmation", "library")
    result = core.find_alternatives(case, Store(":memory:"))
    row, = result.candidates
    assert result.none_supported
    assert row.verdict == "needs_confirmation"
    assert next(check for check in row.requirements if check.field == "rated_kva").verdict == "conflicting"
