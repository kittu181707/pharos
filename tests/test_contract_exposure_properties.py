"""Independent, synthetic boundary checks through the recovery and procurement calculators."""
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from random import Random

import pytest

from pharos.checks import MassFact, WeekFact, check_elevator_load
from pharos.schedule import PurchaseOrderLine, ReadyDate, assess_delivery_risk
from test_bids_commercial_terms import BASIS, EVIDENCE, TERMS, check, sample
from test_exposure import PREMIUM, TERM, exposure


@pytest.mark.parametrize("amount", [1e-20, 1e-200, 123.456, 1e12])
def test_unsupported_money_never_erases_the_recovery_brief(amount):
    result = exposure(premium={**PREMIUM, "amount": amount})
    assert result["status"] == "conditional_scenario"
    assert result["best"]["gross_avoided"] == 25_000
    assert result["best"]["net_benefit"] is None and result["best"]["roi_percent"] is None
    assert "precision or range" in result["reason"]


def test_the_smallest_supported_spend_retains_exact_cent_and_roi():
    result = exposure(premium={**PREMIUM, "amount": 0.01})
    assert result["best"]["net_benefit"] == 24_999.99
    assert result["best"]["roi_percent"] == 249_999_900


@pytest.mark.parametrize("due, cap", [(87, 100), (88, 18_000), (89, 4_400), (90, 3_000), (91, 0), (92, 5_000)])
def test_tier_and_cap_match_independently_enumerated_whole_weeks(due, cap):
    tiers = [{"through_late_week": 2, "amount_per_week": 715},
             {"through_late_week": 4, "amount_per_week": 3_459},
             {"through_late_week": None, "amount_per_week": 8_813}]
    terms = {k: v for k, v in TERM.items() if k != "amount"} | {
        "basis": "tiered_per_late_week", "due_week": due, "cap": cap, "tiers": tiers,
    }
    result = exposure(terms)

    def expected(finish):
        return min(cap, sum(715 if week <= 2 else 3459 if week <= 4 else 8813
                            for week in range(1, finish - due + 1)))

    assert result["baseline_exposure"] == expected(92)
    assert result["best"]["option_exposure"] == expected(90)
    assert result["best"]["gross_avoided"] == expected(92) - expected(90)
    assert result["best"]["net_benefit"] == expected(92) - expected(90) - PREMIUM["amount"]


@pytest.mark.parametrize("term", [
    {**TERM, "milestone": "Partial Energization"},
    {**TERM, "milestone": "Energization Phase 2"},
    [TERM, {**TERM, "due_week": 90, "source": "Synthetic second clause"}],
    {"terms": [TERM], "shared_cap": 30_000},
])
def test_partial_names_and_unreviewed_stacking_cannot_generate_exposure(term):
    result = exposure(term)
    assert result["status"] == "needs_data"
    assert "best" not in result and "baseline_exposure" not in result


def test_elevator_exact_boundary_and_conflict_for_seeded_masses():
    rng = Random(609)

    def mass(value, source):
        return MassFact(value=Decimal(value) / 1000, source=source)

    for index in range(30):
        section = rng.randint(100_000, 10_000_000)
        rigging = rng.randint(1, 1_000_000)
        offset = index % 3 - 1
        payload = section + rigging
        section_fact, limit_fact = mass(section, "section"), mass(payload + offset, "lift")
        actual = check_elevator_load(section_fact, limit_fact, mass(rigging, "rigging"))
        expected = "exceeds_limit" if offset < 0 else "within_weight_limit"
        assert actual.status == expected
        assert actual.gross_kg * 1000 == payload
        wrong = check_elevator_load(section_fact, limit_fact, mass(rigging, "rigging"), mass(payload + 1, "manifest"))
        assert wrong.status == "needs_review" and wrong.gross_kg is None
        assert check_elevator_load(section_fact, limit_fact).status == "needs_data"


def test_dated_payment_apportionment_conserves_cents_for_seeded_quotes():
    rng = Random(225)
    for _ in range(24):
        cuts = sorted(rng.sample(range(1, 1_000_000), 4))
        weights = [high - low for low, high in zip([0, *cuts], [*cuts, 1_000_000], strict=True)]
        cents = rng.randrange(1, 987_654_321)
        raw = sample()
        raw["required_basis"] = BASIS
        bid = raw["bids"][1]
        bid["quoted_subtotal"] = str(Decimal(cents) / 100)
        dated = [date(2027, 2, 1) + timedelta(days=i) for i in range(len(weights))]
        payments = [{"due_date": day.isoformat(), "percent": str(Decimal(weight) / 10_000), "evidence": EVIDENCE}
                    for day, weight in zip(dated, weights, strict=True)]
        rng.shuffle(payments)
        bid["terms"] = {**TERMS, "payments": payments}
        flow = check(raw).reviews[1].payment_cash_flow
        assert [row.due_date for row in flow] == dated
        delivered = [int(row.subtotal_share * 100) for row in flow]
        exact = [Fraction(cents * weight, 1_000_000) for weight in weights]
        assert sum(delivered) == cents
        assert all(abs(given - actual) < 1 for given, actual in zip(delivered, exact, strict=True))
        assert all(row.currency == bid["currency"] and row.evidence.quote == EVIDENCE["quote"] for row in flow)
        bid["terms"]["payments"] = payments[:-1]
        assert check(raw).reviews[1].payment_cash_flow == []


def test_a_delayed_joint_handoff_never_increases_recovery_for_seeded_po_networks():
    rng = Random(715)

    def weeks(value):
        return WeekFact(value=value, source="synthetic duration")

    def readiness(week):
        return ReadyDate(week=week, source="synthetic documented week")

    for _ in range(30):
        base = [rng.randrange(5, 60) for _ in range(9)]
        proposed = [rng.randrange(1, 75) for _ in base]
        duration = rng.randint(0, 26)

        def run(previous, new, lag):
            lines = [PurchaseOrderLine(line_id=f"line-{i}", baseline=readiness(old), proposed=readiness(revision))
                     for i, (old, revision) in enumerate(zip(previous, new, strict=True))]
            return assess_delivery_risk(lines, weeks(lag))

        first = run(base, proposed, duration)
        assert first.baseline.milestone_week == max(base) + duration
        assert first.proposed.milestone_week == max(proposed) + duration
        assert first.potential_recovery_weeks == max(base) - max(proposed)
        revised = proposed.copy()
        revised[rng.randrange(len(revised))] += rng.randint(1, 15)
        second = run(base, revised, duration + 4)
        assert second.proposed.milestone_week >= first.proposed.milestone_week + 4
        assert second.potential_recovery_weeks <= first.potential_recovery_weeks
