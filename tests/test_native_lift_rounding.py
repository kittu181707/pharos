import pytest

from helpers import docs
from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store

HANDLING = "Rigging and handling equipment weight per lift"


@pytest.mark.parametrize(
    ("section", "limit", "additional", "label", "gross", "excess"),
    [
        ("3,000 kg", "3,000 kg", f"{HANDLING}: 0.001 lb", "conclusive", 3000.00045359237, 0.00045359237),
        ("3,000.0004 kg", "3,000 kg", "", "conclusive", None, 0.0004),
        ("2,999.9996 kg", "3,000.0004 kg", f"{HANDLING}: 0.0006 kg", "cleared", 3000.0002, None),
        ("6,011 lb", "2,726.54373607 kg", f"{HANDLING}: 0 kg", "cleared", 2726.54373607, None),
        ("3,000 kg", "3,000 kg", "Gross lift weight: 3,000.0004 kg", "conclusive", 3000.0004, 0.0004),
        ("3,000 kg", "3,000 kg", f"{HANDLING}: 0 kg\nGross lift weight: 3,010 kg", "not_stated", None, None),
    ],
)
def test_screen_and_recovery_compare_native_lift_masses(section, limit, additional, label, gross, excess):
    section_quote = f"Heaviest shipping section: {section}"
    limit_quote = f"Freight elevator capacity: {limit}"
    inp = CaseInput(documents=docs(
        alternate=f"Model: TR-1\n{section_quote}",
        logistics=f"{limit_quote}\n{additional}",
    ))
    for tool in (core.screen_consequences, core.decide_and_ask):
        result = tool(inp, Store(":memory:"))
        lift = next(f for f in result.findings if f.key == "weight:elevator")
        assert lift.label == label
        if gross is None:
            assert lift.computed["gross_kg"] is None
        else:
            assert lift.computed["gross_kg"] == pytest.approx(gross, abs=1e-11, rel=0)
        assert [(e.quote, e.verified) for e in lift.requirement_evidence] == [(limit_quote, True)]
        assert (section_quote, True) in [(e.quote, e.verified) for e in lift.supplier_evidence]
        for quote in additional.splitlines():
            assert (quote, True) in [(e.quote, e.verified) for e in lift.supplier_evidence]
        if excess is not None:
            assert lift.computed["excess_kg"] == pytest.approx(excess, abs=1e-11, rel=0)
            shown_load, shown_limit = lift.formula.replace(" kg", "").replace(",", "").split(" > ")
            assert float(shown_load) > float(shown_limit)
