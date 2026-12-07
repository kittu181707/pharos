"""Reproducible structured bid-leveling scale check; synthetic data only."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import json
import math
import platform
from statistics import median
from time import perf_counter

from pharos.bids import BidLevelRequest, LeveledBids, level_bids

CASES = (
    "firm", "foreign_fx", "omitted_item", "conditional", "different_tax_basis", "tier_mismatch",
    "commercial_exclusion", "expired", "incomplete_cash_flow", "warranty_limitation", "wrong_quantity", "missing_extension",
)
ELIGIBLE = {"firm", "incomplete_cash_flow", "warranty_limitation"}
BASIS = {"tax": "excluded", "freight": "included", "duties": "not_applicable"}
USAGE = "2,000 operating hours per year"


@dataclass
class Expected:
    scenario: str
    cents: int
    quoted_cents: int
    rows_in_cents: dict[str, int]
    first_payment_cents: int | None


def money(cents: int) -> str:
    return f"{Decimal(cents) / 100:.2f}"


def fixture(bid_count: int = 48, line_count: int = 36) -> tuple[dict, dict[str, Expected]]:
    if not 32 <= bid_count <= 50 or not 4 <= line_count <= 250:
        raise ValueError("Use 32–50 bids and 4–250 lines.")
    requirements = [
        {"id": f"item-{i:03}", "item": f"Item {i:03}", "quantity": 12, "unit": "each",
         "evidence": {"document": "Synthetic buyer schedule", "page": i // 8 + 1, "quote": f"Item {i:03}: 12 each"}}
        for i in range(line_count)
    ]
    bids, expected = [], {}
    for supplier in range(bid_count):
        vendor = f"Test Vendor {supplier:02}"
        scenario = CASES[supplier % len(CASES)]

        def evidence(quote):
            return {"document": f"Synthetic offer {supplier:02}", "page": 2, "quote": quote}

        lines, independent_extensions = [], {}
        for i, required in enumerate(requirements):
            item = required["id"]
            base = (4_000 + supplier * 75 + i * 55) * 10
            row = {"id": item, "status": "included", "quantity": 12, "unit": "ea"}
            variant = (i + supplier) % 4
            if variant == 0:  # ordinary quantity × rate
                extension = 12 * base
                row["unit_price"] = money(base)
            elif variant == 1:  # separate fixed charge plus a replacement rate at 12 units
                extension = 12 * (base - 600) + 725
                row.update(unit_price=money(base), fixed_charge={
                    "amount": money(725), "evidence": evidence("Setup charge: 7.25"),
                }, volume_discount={"basis": "all_units_in_this_line", "unit": "each",
                                    "evidence": evidence("All units in this line"),
                                    "thresholds": [
                                        {"minimum_quantity": 6, "unit_price": money(base - 200),
                                         "evidence": evidence(f"At 6 or more: {money(base - 200)} each")},
                                        {"minimum_quantity": 12, "unit_price": money(base - 600),
                                         "evidence": evidence(f"At 12 or more: {money(base - 600)} each")},
                                    ]})
            elif variant == 2:  # percentage applies to variable price only
                extension = 12 * base * 9 // 10 + 925
                row.update(unit_price=money(base), fixed_charge={
                    "amount": money(925), "evidence": evidence("Setup charge: 9.25"),
                }, volume_discount={"basis": "all_units_in_this_line", "unit": "each",
                                    "evidence": evidence("All units in this line"),
                                    "thresholds": [{"minimum_quantity": 12, "percentage_discount": 10,
                                                    "evidence": evidence("At 12 or more: 10% off unit price")}]})
            else:  # explicit lump sum, without imputing a unit price
                extension = 12 * base + 237
            independent_extensions[item] = extension
            stated = extension + (100 if scenario == "tier_mismatch" and variant == 1 and i < 4 else 0)
            row.update(extended_price=money(stated), evidence=evidence(f"{item}: 12 ea; extension {money(stated)}"))
            lines.append(row)

        if scenario == "omitted_item":
            lines.pop()
        elif scenario == "wrong_quantity":
            lines[0]["quantity"] = 11
        subtotal = sum(int(Decimal(row["extended_price"]) * 100) for row in lines)
        if scenario == "missing_extension":
            lines[0].pop("extended_price")
        basis = dict(BASIS)
        if scenario == "different_tax_basis":
            basis["tax"] = "included"
        second_share = 50 if scenario == "incomplete_cash_flow" else 60
        terms = {
            "basis": basis, "basis_evidence": evidence(f"Commercial basis: {basis}"),
            "pricing": "conditional" if scenario == "conditional" else "firm",
            "pricing_evidence": evidence("Subject to factory capacity" if scenario == "conditional" else "Firm price"),
            "payments": [
                {"due_date": "2027-02-08", "percent": second_share, "evidence": evidence(f"{second_share}% on delivery")},
                {"due_date": "2027-01-04", "percent": 40, "evidence": evidence("40% on order")},
            ],
            "lifecycle": {
                "usage_basis": USAGE,
                **{k: {"amount": value, "evidence": evidence(f"{k}: {value}")} for k, value in (
                    ("annual_energy", "80.25"), ("annual_maintenance", "54.50"), ("annual_other_operation", "10.25"),
                    ("end_of_life", "50.00"),
                )},
            },
        }
        if scenario == "commercial_exclusion":
            terms["exclusions"] = [evidence("Site acceptance work by others")]
        if scenario == "warranty_limitation":
            terms["warranty"] = {"months": 12, "coverage_start": "shipment", "stated_exclusions": ["field labor"],
                                 "evidence": evidence("12 months from shipment, excluding field labor")}
        bids.append({
            "vendor": vendor, "currency": "EUR" if scenario == "foreign_fx" else "USD", "quoted_subtotal": money(subtotal),
            "subtotal_evidence": evidence(f"Stated subtotal {money(subtotal)}"),
            "valid_through": "2026-12-01" if scenario == "expired" else "2026-12-31",
            "validity_evidence": evidence("Stated December validity"),
            "lines": list(reversed(lines)) if supplier % 2 else lines, "terms": terms,
        })
        # Exact integer 40% nearest-cent calculation; numerator / 5 cannot tie on a half-cent.
        first = (subtotal * 2 + 2) // 5
        expected[vendor] = Expected(
            scenario, sum(independent_extensions.values()), subtotal, independent_extensions,
            None if scenario == "incomplete_cash_flow" else first,
        )

    return {"requirements": requirements, "bids": bids, "decision_as_of": "2026-12-07", "currency": "USD",
            "required_basis": BASIS, "lifecycle_years": 5, "lifecycle_usage_basis": USAGE,
            "fx_observations": [{"from_currency": "EUR", "to_currency": "USD", "units_per_source_unit": "1.25",
                                 "observed_on": "2026-12-07", "source": "Synthetic FX fixture (not a market rate)"}]}, expected


def compare(result: LeveledBids, expected: dict[str, Expected]) -> list[str]:
    errors = []
    expected_rank = sorted((vendor for vendor, case in expected.items() if case.scenario in ELIGIBLE),
                           key=lambda vendor: (expected[vendor].cents, vendor))
    if result.comparable_vendors_by_price != expected_rank:
        errors.append("Comparable subset or price order is wrong.")
    if Counter(review.bid.vendor for review in result.reviews) != Counter(expected.keys()):
        return errors + ["Review count or vendor identities are wrong."]

    for review in result.reviews:
        vendor = review.bid.vendor
        case = expected[vendor]
        eligible = case.scenario in ELIGIBLE
        expected_total = Decimal(case.cents) / 100
        if (review.comparable_subtotal != (expected_total if eligible else None)
                or bool(review.holds) == eligible):
            errors.append(f"{vendor}: incorrect total or hold for {case.scenario}.")
        if set(review.rows) != set(case.rows_in_cents):
            errors.append(f"{vendor}: missing or unknown requirement rows.")
            continue
        if case.scenario == "omitted_item":
            plugs = [cell for cell in review.rows.values() if cell.status == "silent"]
            if (len(plugs) != 1 or plugs[0].planning_plug is None or len(plugs[0].plug_sources) < 2
                    or review.planning_total != Decimal(case.quoted_cents) / 100 + plugs[0].planning_plug):
                errors.append(f"{vendor}: expected a sourced planning-only plug for the missing item.")
        elif review.planning_total is not None:
            errors.append(f"{vendor}: unexpected planning plug.")
        for item, row in review.rows.items():
            if (row.pricing_audit is not None and row.pricing_audit.status != "needs_data"
                    and row.pricing_audit.computed_extended_price != Decimal(case.rows_in_cents[item]) / 100):
                errors.append(f"{vendor}/{item}: cent extension oracle disagrees.")
        if case.scenario == "tier_mismatch" and sum(
            cell.pricing_audit is not None and cell.pricing_audit.status == "mismatch" for cell in review.rows.values()
        ) != 1:
            errors.append(f"{vendor}: the injected tier mismatch was not independently exposed.")
        if case.first_payment_cents is None:
            if review.payment_cash_flow:
                errors.append(f"{vendor}: an incomplete payment schedule was accepted.")
        elif ([payment.subtotal_share for payment in review.payment_cash_flow] != [
            Decimal(case.first_payment_cents) / 100, Decimal(case.quoted_cents - case.first_payment_cents) / 100,
        ] or [str(payment.due_date) for payment in review.payment_cash_flow] != ["2027-01-04", "2027-02-08"]):
            errors.append(f"{vendor}: dated cash-flow cent allocation is wrong.")
        if case.scenario == "foreign_fx":
            fx = review.converted_planning_subtotal
            if fx is None or fx.amount != (expected_total * Decimal("1.25")).quantize(Decimal("0.01")):
                errors.append(f"{vendor}: missing or wrong planning-only FX estimate.")
        elif review.converted_planning_subtotal is not None:
            errors.append(f"{vendor}: unexpected FX estimate.")
        lifecycle = review.lifecycle_planning_total
        if eligible:
            if lifecycle is None or lifecycle.cost != expected_total + Decimal("775.00"):
                errors.append(f"{vendor}: lifecycle cost differs from the independent total.")
        elif lifecycle is not None:
            errors.append(f"{vendor}: lifecycle total appeared for a held bid.")
        if case.scenario == "warranty_limitation" and (
            review.bid.terms.warranty is None or review.bid.terms.warranty.stated_exclusions != ["field labor"]
        ):
            errors.append(f"{vendor}: warranty limitation was lost.")
    return errors


def benchmark(bid_count: int, line_count: int, repeat: int) -> dict:
    if not 1 <= repeat <= 100:
        raise ValueError("Repeat 1 to 100 times.")
    raw, expected = fixture(bid_count, line_count)
    request = BidLevelRequest.model_validate(raw)
    durations, violations = [], []
    for _ in range(repeat):
        tick = perf_counter()
        result = level_bids(request)
        durations.append((perf_counter() - tick) * 1_000)
        violations.extend(compare(result, expected))
    sorted_timings = sorted(durations)
    return {
        "dataset": "synthetic structured offers, not real quotes",
        "bids": bid_count, "rows_per_matrix": bid_count * line_count, "runs": repeat,
        "scenario_counts": dict(Counter(item.scenario for item in expected.values())),
        "eligible_bids": len(result.comparable_vendors_by_price),
        "held_bids": sum(bool(review.holds) for review in result.reviews),
        "algorithm_ms": {"first": round(durations[0], 3), "median": round(median(durations), 3),
                         "p95_nearest_rank": round(sorted_timings[math.ceil(.95 * repeat) - 1], 3),
                         "max": round(sorted_timings[-1], 3)},
        "violations": sorted(set(violations)), "python": platform.python_version(), "platform": platform.platform(),
        "timing_scope": "Validated in-process calls, including result construction; excludes fixture generation, input validation, oracle and serialization.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bids", type=int, default=48)
    parser.add_argument("--lines", type=int, default=36)
    parser.add_argument("--repeat", type=int, default=25)
    args = parser.parse_args()
    try:
        report = benchmark(args.bids, args.lines, args.repeat)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return bool(report["violations"])


if __name__ == "__main__":
    raise SystemExit(main())
