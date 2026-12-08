"""Tests for Round 1 (tolerance boundary rounding in find_alternatives) and Round 2 (delivery lead time phrasing in decide)."""
from __future__ import annotations

import json

from pharos import core
from pharos.schemas import CaseInput, DocumentInput
from pharos.store import Store


SPEC_IMPEDANCE = (
    "Rated power: 1,500 kVA (exact)\n"
    "Primary voltage: 12,470 V\n"
    "Secondary voltage: 480 V\n"
    "Impedance: 5.75 % (tolerance +/-7.5 %)\n"
    "Winding connection: delta-wye\n"
    "Total losses: maximum 13.0 kW\n"
    "Frequency: 60 Hz\n"
)


def _datasheet(model: str, impedance: str, losses: str = "Total losses: 12.0 kW\n") -> str:
    return (
        "Manufacturer: Synthetic Electric\n"
        f"Model: {model}\n"
        "Rated power: 1,500 kVA\n"
        "Primary voltage: 12,470 V\n"
        "Secondary voltage: 480 V\n"
        f"Impedance: {impedance}\n"
        "Winding connection: delta-wye\n"
        f"{losses}"
        "Frequency: 60 Hz\n"
    )


def test_find_alternatives_tolerance_boundary_respects_stated_precision():
    # 5.75 +/- 7.5% -> [5.31875, 6.18125].
    # When the stated precision (half-ulp) straddles a limit the row is handed to a person (needs_review):
    # 6.2 % ([6.15, 6.25]) and 5.3 % ([5.25, 5.35]) overlap; 6.20 % ([6.195, 6.205]) and 6.8 % do not.
    docs = [
        DocumentInput(role="spec", name="spec.txt", text=SPEC_IMPEDANCE),
        DocumentInput(role="library", name="m_1dec_hi.txt", text=_datasheet("M-1DEC-HI", "6.2 %", losses="")),
        DocumentInput(role="library", name="m_1dec_lo.txt", text=_datasheet("M-1DEC-LO", "5.3 %")),
        DocumentInput(role="library", name="m_2dec_hi.txt", text=_datasheet("M-2DEC-HI", "6.20 %")),
        DocumentInput(role="library", name="m_far_hi.txt", text=_datasheet("M-FAR-HI", "6.8 %")),
        DocumentInput(role="library", name="m_ok.txt", text=_datasheet("M-OK", "5.8 %")),
    ]
    res = core.find_alternatives(CaseInput(documents=docs), Store(":memory:"))
    by_model = {c.model: c for c in res.candidates}

    assert by_model["M-OK"].verdict == "supported"
    # Within stated precision of a limit: hand to a person, never complies and never a hard shortfall.
    for model in ("M-1DEC-HI", "M-1DEC-LO"):
        assert by_model[model].verdict == "needs_confirmation"
        row = next(r for r in by_model[model].requirements if r.field == "impedance_pct")
        assert row.verdict == "needs_review"
        assert any("rounding may overlap" in n for n in row.notes)
    # Outside the limit even at the stated precision: a definite shortfall.
    for model in ("M-2DEC-HI", "M-FAR-HI"):
        assert by_model[model].verdict == "falls_short"
        row = next(r for r in by_model[model].requirements if r.field == "impedance_pct")
        assert row.verdict == "deviates"
        assert not any("rounding may overlap" in n for n in row.notes)


def test_decide_missing_lead_time_next_call_mentions_delivery():
    spec = (
        "Rated power: 1,500 kVA\nPrimary voltage: 12,470 V\nSecondary voltage: 480 V\n"
        "Impedance: 5.75 % (tolerance +/-7.5 %)\nWinding connection: delta-wye\nTotal losses: maximum 13.0 kW\n"
    )
    original = (
        "Manufacturer: OrigCo\nModel: ORIG-1500\nRated power: 1,500 kVA\nPrimary voltage: 12,470 V\n"
        "Secondary voltage: 480 V\nImpedance: 5.75 %\nWinding connection: delta-wye\nTotal losses: 12.0 kW\n"
    )
    alternate = (
        "Manufacturer: AltCo\nModel: ALT-1500\nRated power: 1,500 kVA\nPrimary voltage: 12,470 V\n"
        "Secondary voltage: 480 V\nImpedance: 5.75 %\nWinding connection: delta-wye\nTotal losses: 12.0 kW\n"
        "Dimensions: 2000 x 1500 x 2200 mm\nHeaviest transport weight: 4,000 kg\nTotal weight: 5,000 kg\n"
    )
    schedule = {
        "milestone": {"name": "Energization", "install_test_weeks": 4},
        "order_release_week": 0,
        "submittal_approval_weeks": 4,
        "substituted_item": "T1",
        "items": [{"id": "T1", "name": "Transformer T1", "baseline_arrival_week": 30, "role": "substitution"}],
    }
    res = core.decide_and_ask(
        CaseInput(
            documents=[
                DocumentInput(role="spec", name="spec.txt", text=spec),
                DocumentInput(role="original", name="original.txt", text=original),
                DocumentInput(role="alternate", name="alternate.txt", text=alternate),
                DocumentInput(role="schedule", name="schedule.json", text=json.dumps(schedule)),
            ],
            target_weeks=2,
        ),
        Store(":memory:"),
    )
    assert res.answer == "needs_data"
    assert res.next_call is not None
    why = res.next_call["why"].lower()
    assert "delivery" in why and "lead time" in why


def _check_notes(note: str):
    spec = "Rated power: 1,500 kVA\nTotal losses: maximum 18 kW (see Note 3)\n\nNote 3: " + note + "\n"
    offer = "Manufacturer: AltCo\nModel: ALT-1\nRated power: 1,500 kVA\nTotal losses: 17.4 kW\n"
    res = core.check_submittal(CaseInput(documents=[
        DocumentInput(role="spec", name="spec.txt", text=spec),
        DocumentInput(role="alternate", name="alt.txt", text=offer)]), Store(":memory:"))
    return next(r for r in res.requirements if r.field == "heat_loss_kw")


def test_note_that_only_restates_the_limit_does_not_block_a_verdict():
    assert _check_notes("Total losses at rated load shall not exceed 18 kW.").verdict == "complies"


def test_note_adding_a_condition_still_needs_review():
    assert _check_notes("Total losses shall not exceed 18 kW at 40 C ambient.").verdict == "needs_review"
    assert _check_notes("Applies to the indoor variant only; see supplier.").verdict == "needs_review"
