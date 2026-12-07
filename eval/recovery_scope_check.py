"""Paired synthetic exercise for sourced recovery scope, before and after release."""

import argparse
import hashlib
import json
import random
import statistics
import subprocess
from pathlib import Path

from pharos import core
from pharos.schemas import CaseInput
from pharos.store import Store


PACKAGE = "samples/buyer/target-tradeoff"
COHORTS = {
    "price_reversal": ("excluded", "USD", True, 32000, "delivered"),
    "silent_scope": ("silent", "USD", True, 0, "delivered"),
    "qualified_scope": ("qualified", "USD", True, 0, "delivered"),
    "add_on_misses_date": ("excluded", "USD", False, 2000, "delivered"),
    "mixed_currency_adder": ("excluded", "EUR", True, 2000, "delivered"),
    "only_incomplete_quote": ("qualified", "USD", False, 0, "ask"),
    "legitimate_zero_adder": ("excluded", "USD", True, 0, "factory"),
    "expired_factory_offer": ("included", "USD", True, 0, "delivered"),
}


def make_cases(seed: int, per_cohort: int) -> list[tuple]:
    rng = random.Random(seed)
    cases = []
    for cohort, (status, currency, ready, adder, expected) in COHORTS.items():
        for index in range(per_cohort):
            code = f"{cohort}-{index:02}"
            freight = {"id": "freight", "item": "Door-to-site transport", "source": f"{code} buyer scope line 1"}
            offload = {"id": "offload", "item": "Unload to laydown area", "source": f"{code} buyer scope line 2"}
            basis = {"id": "offload", "status": "included", "source": f"{code} supplier scope line 2"}
            ax = {"id": "freight", "status": status, "source": f"{code} factory offer clause 4"}
            if status in {"excluded", "qualified"}:
                ax["add_on"] = {"price": {"amount": adder, "currency": currency, "source": f"{code} carrier offer"},
                                "ready_by_quoted_date": ready}
            a, b = rng.randrange(4000, 10000, 100), rng.randrange(18000, 29000, 100)
            factory_id, delivered_id = f"{code}-F", f"{code}-D"
            factory = {"id": factory_id, "type": "expedite", "line": "SG", "new_week": rng.randint(74, 76),
                       "premium": {"amount": a, "currency": "USD", "source": f"{code} factory quote"},
                       "scope": [basis] if status == "silent" else [basis, ax]}
            delivered = {"id": delivered_id, "type": "expedite", "line": "SG", "new_week": rng.randint(77, 78),
                         "premium": {"amount": b, "currency": "USD", "source": f"{code} delivered quote"},
                         "scope": [basis, {"id": "freight", "status": "included", "source": f"{code} DDP scope"}]}
            if cohort == "expired_factory_offer":
                factory.update(valid_until="2026-10-02", validity_source=f"{code} quote validity")
            options = [factory] if expected == "ask" else [factory, delivered]
            rng.shuffle(options)
            # By construction, the transformer substitution costs 15,000 and
            # switchgear is the bottleneck at week 80. These labels follow from
            # the authored quote terms, without using the code under test.
            labels = {
                "quote_id": factory_id if expected in {"factory", "ask"} else delivered_id,
                "plan_cost": None if expected == "ask" else 15000 + (a + adder if expected == "factory" else b),
                "buyer_action": "ask" if expected == "ask" else "switch_and_expedite",
            }
            facts = {"decision_as_of": "2026-10-03", "schedule": {
                "options": options, "scope_requirements": {"SG": [freight, offload]},
            }}
            cases.append((cohort, code, facts, labels))
    return cases


def score(seed: int, per_cohort: int) -> dict:
    cases = make_cases(seed, per_cohort)
    fingerprint = hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()
    rows = []
    timings = []
    cohorts: dict[str, dict[str, int]] = {}
    with_store = Store(":memory:")
    for cohort, code, facts, labels in cases:
        decision = core.decide_and_ask(CaseInput(case_id=code, package_dir=PACKAGE,
                                                project_facts=facts, recovery_target_weeks=4), with_store)
        chosen = next((option for option in decision.options if option["id"] == decision.recommended_option_id), {})
        quote_ids = chosen.get("quote_ids", [])
        incremental_cost = chosen.get("incremental_cost") or {}
        actual = {"quote_id": quote_ids[0] if len(quote_ids) == 1 else None,
                  "plan_cost": incremental_cost.get("amount"), "buyer_action": decision.buyer_action}
        totals = cohorts.setdefault(cohort, {"cases": 0, "exact": 0})
        totals["cases"] += 1
        totals["exact"] += actual == labels
        if actual != labels:
            rows.append({"case": code, "expected": labels, "actual": actual})
        if decision.meta is None or decision.meta.model_calls != 0 or decision.meta.cost_usd != 0:
            raise RuntimeError("Run this exercise without an extraction model configured.")
        timings.append(decision.meta.latency_ms)
    return {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "seed": seed, "input_and_label_sha256": fingerprint, "cases": len(cases), "exact": len(cases) - len(rows),
        "median_tool_ms": round(statistics.median(timings), 3), "model_calls": 0, "model_api_cost_usd": 0,
        "by_cohort": cohorts, "failures": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--per-cohort", type=int, default=20, choices=range(1, 201), metavar="1..200")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--record-only", action="store_true", help="retain the score even when checking a failing baseline")
    args = parser.parse_args()
    result = score(args.seed, args.per_cohort)
    if args.out:
        args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "failures"}, indent=2))
    return int(not args.record_only and bool(result["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
