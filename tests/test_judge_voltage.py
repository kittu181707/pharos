"""Independent nominal winding rating, class, and impulse evidence controls."""

from contextlib import closing

import pytest

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


def _compare(requirements: str, offered: str):
    case = CaseInput(documents=[
        DocumentInput(role="spec", name="rfq-electrical.txt", text=f"Transformer winding requirements\n{requirements}"),
        DocumentInput(role="alternate", name="factory-datasheet.txt", text=f"Offered transformer\n{offered}"),
    ])
    with closing(Store(":memory:")) as store:
        return {row.field: row for row in core.check_submittal(case, store).requirements}


@pytest.mark.parametrize("delimiter", ["; ", ", "])
def test_exact_winding_voltage_and_impulse_have_distinct_verified_quotes_on_same_line(delimiter):
    rows = _compare(
        "Primary voltage: 24.94 kV line-to-line. BIL: 150 kV.",
        delimiter.join(("Primary nominal system voltage: 24.94 kV line-to-line", "BIL: 125 kV", "Insulation class: 27 kV.")),
    )
    primary = rows["primary_voltage_v"]
    bil = rows["bil_kv"]
    assert (primary.verdict, primary.requirement, primary.submittal_value) == ("complies", 24940, 24940)
    assert (bil.verdict, bil.requirement, bil.submittal_value) == ("deviates", 150, 125)
    voltage_evidence, = primary.submittal_evidence
    bil_evidence, = bil.submittal_evidence
    assert voltage_evidence.verified and voltage_evidence.page == 1
    assert voltage_evidence.quote == "Primary nominal system voltage: 24.94 kV line-to-line"
    assert bil_evidence.verified and bil_evidence.page == 1
    assert bil_evidence.quote == "BIL: 125 kV"


def test_secondary_system_label_is_separate_from_primary():
    rows = _compare(
        "Primary voltage: 7.2 kV\nSecondary voltage: 600 V line-to-line.",
        "Primary system voltage is 7.2 kV, secondary system voltage (L-L): 600 V.",
    )
    assert rows["primary_voltage_v"].verdict == "complies"
    item = rows["secondary_voltage_v"]
    assert item.verdict == "complies" and item.submittal_value == 600
    assert item.submittal_evidence[0].quote == "secondary system voltage (L-L): 600 V."


@pytest.mark.parametrize("offered", [
    "Primary system voltage class: 24.94 kV.",
    "Primary system voltage: 12.47–24.94 kV.",
    "Primary system voltage: 24.94 kV maximum.",
    "Primary system voltage: 24.94 kV or 12.47 kV.",
    "Primary system voltage: [24.94 kV].",
    "Primary system voltage: 24.94 kV, not selected.",
    "BIL: 125 kV for primary system voltage at 24.94 kV.",
    "Primary is designed for a 24.94 kV system voltage.",
    "System voltage: 24.94 kV.",
])
def test_non_nominal_or_unsided_statement_cannot_satisfy_primary_winding(offered):
    row = _compare("Primary voltage: 24.94 kV.", offered)["primary_voltage_v"]
    assert row.verdict in {"missing", "unreadable", "needs_review"}
    assert row.submittal_value is None
