"""A duplicated impedance nominal cannot silently select a conflicting tolerance."""

import pytest

from pharos.core import check_submittal
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store

WIDE = "Impedance: 5.75 % (tolerance +/-7.5 %)"
NARROW = "Impedance: 5.75 % (tolerance +/-1 %)"


def _row(*clauses, offer="6.00"):
    spec = DocumentInput(
        role="spec", name="issued-spec.txt",
        text="Transformer specification\nRated capacity: 2,500 kVA\n" + "\n".join(clauses),
    )
    sub = DocumentInput(
        role="alternate", name="supplier.txt",
        text=f"Transformer equipment submittal\nRated capacity: 2,500 kVA\nImpedance: {offer} %",
    )
    decision = check_submittal(CaseInput(equipment_type="transformer", documents=[spec, sub]), Store(":memory:"))
    return next(row for row in decision.requirements if row.field == "impedance_pct")


@pytest.mark.parametrize("clauses", [(WIDE, NARROW), (NARROW, WIDE)])
@pytest.mark.parametrize("offer", ["6.00", "5.75"])
def test_competing_impedance_tolerances_hold_in_either_order(clauses, offer):
    row = _row(*clauses, offer=offer)
    assert row.verdict == "conflicting"
    assert {quote.quote for quote in row.requirement_evidence} == set(clauses)
    assert all(quote.page == 1 and quote.verified for quote in row.requirement_evidence)
    assert row.requirement is None


def test_narrow_and_wide_tolerances_still_work_when_issued_separately():
    assert _row(WIDE).verdict == "complies"
    assert _row(NARROW).verdict == "deviates"


def test_equal_and_unqualified_restatements_do_not_create_a_conflict():
    same_band = "Impedance: 5.75 % (tolerance ±7.50 %)"
    assert _row(WIDE, same_band, "Impedance: 5.75 %").verdict == "complies"
