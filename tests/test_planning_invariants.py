"""Deterministic generated checks for planning invariants, not independent field accuracy."""
from datetime import date
from random import Random

from pharos.schedule_network import Activity, Delay, NetworkRequest, Plan, RiskCase, assess_network


def test_shared_nonnegative_delays_never_advance_any_generated_network():
    rand = Random(20261207)
    for case_index in range(32):
        count = rand.randint(3, 14)
        activities = [
            Activity(id=f"activity-{ix}", duration=rand.randint(0, 6), source="synthetic generator",
                     predecessors=[f"activity-{j}" for j in range(ix) if rand.random() < 0.18])
            for ix in range(count)
        ]
        chosen = [activity.id for activity in activities if rand.random() < 0.5] or [activities[0].id]
        delays = [Delay(activities=chosen, days=rand.randint(1, 8), source="synthetic shared event")]
        request = NetworkRequest(project_start=date(2026, 12, 7), activities=activities,
                                 plans=[Plan(id="late plan", delays=delays)],
                                 risk_cases=[RiskCase(id="on time", probability="0.6", probability_source="fixture"),
                                             RiskCase(id="event", probability="0.4", probability_source="fixture",
                                                      delays=delays)])
        actual = assess_network(request)
        assert actual["plans"][0]["finish_boundary"] >= actual["baseline"]["finish_boundary"], case_index
        assert actual["plans"][0]["calendar_days_recovered"] <= 0, case_index
        distribution = actual["risk_distribution"]
        assert distribution["finish_p90_boundary"] >= distribution["finish_p50_boundary"], case_index
        assert all(0 <= weight <= 1 for weight in distribution["activity_critical_probability"].values()), case_index
