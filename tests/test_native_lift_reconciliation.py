import pytest

from helpers import BASE_ALT, docs
from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store


@pytest.mark.parametrize(
    ("section", "payload", "declared", "expected"),
    [
        ("3000.0004 kg", "0.0004 kg", "3000.0008 kg", "cleared"),
        ("3000.0004 kg", "0.0004 kg", "3000.0003 kg", "not_stated"),
        ("3000.0000 kg", "0.0004 kg", "3000.0001 kg", "not_stated"),
        ("3.0000004 t", "0.0004 kg", "3000.0008 kg", "cleared"),
    ],
)
def test_screen_and_recovery_reconcile_native_mass_before_rounding(section, payload, declared, expected):
    section_row = f"Heaviest shipping section: {section}"
    payload_row = f"Rigging and handling equipment weight per lift: {payload}"
    gross_row = f"Gross lift: {declared} including rigging"
    logistics = "\n".join(["Freight elevator capacity: 3600 kg", payload_row, gross_row])
    inp = CaseInput(documents=docs(
        alternate=BASE_ALT.replace("Heaviest shipping section: 3,000 kg", section_row),
        logistics=logistics,
    ))
    for tool in (core.screen_consequences, core.decide_and_ask):
        result = tool(inp, Store(":memory:"))
        finding = next(f for f in result.findings if f.key == "weight:elevator")
        assert finding.label == expected
        assert [ev.quote for ev in finding.supplier_evidence] == [section_row, payload_row, gross_row]
        if expected == "not_stated":
            assert finding.computed["gross_kg"] is None
            assert finding.computed["declared_gross_kg"] != finding.computed["section_plus_payload_kg"]
            assert finding.confidence == 0
        else:
            assert finding.computed["gross_kg"] == pytest.approx(3000.0008, abs=1e-10, rel=0)
