"""Reproduce exact or analytically checkable synthetic schedule scenarios.

Run `uv run --locked python -m eval.kaya_rc_schedule`. Generated task facts
are illustrative inputs (not observed construction project outcomes).
"""

import json
from statistics import median
from time import perf_counter

from pharos.schedule_sim import (
    ScheduleSimulationRequest, SimTask, schedule_deterministic, simulate_schedule_risk,
)


def run() -> dict:
    tasks = [
        {"task_id": "coil", "source": "Synthetic assumption A",
         "duration_dist": {"kind": "empirical", "samples": [2, 6]}},
        {"task_id": "testing", "source": "Synthetic assumption B", "predecessors": ["coil"],
         "duration_dist": {"kind": "empirical", "samples": [1, 9]}},
        {"task_id": "ready", "source": "Synthetic commissioning row", "is_milestone": True,
         "duration_weeks": 1, "predecessors": ["testing"]},
    ]
    # Independently varying outcomes have four equiprobable path lengths.
    expected_support = sorted(a + b + 1 for a in [2, 6] for b in [1, 9])
    deadline = 9
    expected = sum(value <= deadline for value in expected_support) / len(expected_support)
    trials = []
    for seed in (19, 701, 935):
        request = ScheduleSimulationRequest(
            tasks=tasks, n_simulations=2000, seed=seed, deadline_week=deadline,
            deadline_source="Synthetic buyer gate",
        )
        result = simulate_schedule_risk(request)
        assert result.completion.min == expected_support[0] and result.completion.max == expected_support[-1]
        assert result.completion.p10 == expected_support[0] and result.completion.p90 == expected_support[-1]
        assert abs(result.prob_on_time - expected) <= 0.035
        assert result.milestones["ready"] == result.completion
        assert result.criticality_index == {"coil": 1, "testing": 1, "ready": 1}
        assert set(result.task_sources) == {"coil", "testing", "ready"}
        trials.append({"seed": seed, "draws": result.n_simulations, "probability_at_deadline": result.prob_on_time,
                       "absolute_error": round(abs(result.prob_on_time-expected), 4),
                       "p10": result.completion.p10, "p90": result.completion.p90})

    chain = [SimTask(task_id=f"line-{i}", duration_weeks=.25,
                     predecessors=[f"line-{i-1}"] if i else []) for i in range(5000)]
    wall_ms = []
    for _ in range(5):
        start = perf_counter()
        scheduled = schedule_deterministic(chain)
        wall_ms.append(round((perf_counter()-start)*1000, 3))
        assert scheduled.completion_week == 1250 and len(scheduled.critical_path_ids) == 5000
        assert scheduled.tasks["line-3750"].start_week == 937.5
    return {"scope": "Seeded analytical simulation and generated CPU stress, not real-world forecast validation.",
            "known_distribution": {"support_weeks": expected_support, "exact_deadline_probability": expected,
                                   "deadline_week": deadline, "trials": trials},
            "deterministic_chain": {"tasks": len(chain), "expected_completion_week": 1250,
                                    "all_five_runs_exact": True, "wall_ms": wall_ms, "median_wall_ms": median(wall_ms)}}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
