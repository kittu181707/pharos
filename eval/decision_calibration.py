"""Offline binary decision calibration audit; never consumes Pharos evidence scores."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from pathlib import Path

MAX_BYTES = 4_000_000
MAX_ROWS = 20_000
MIN_BIN_SUPPORT = 5
MIN_ECE_SUPPORT = 20
EVENT = "eligible_to_approve_under_stated_constraints"
KINDS = {"synthetic_harness_validation", "adjudicated_evaluation"}
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}")


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def _bad_constant(_):
    raise ValueError("Nonfinite JSON numbers are not allowed.")


def _read(data: bytes) -> dict:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Input must be a bounded nonempty JSON file.")
    obj = json.loads(data, object_pairs_hook=_strict_object, parse_constant=_bad_constant)
    if not isinstance(obj, dict):
        raise ValueError("Expected a JSON manifest object.")
    return obj


def _keys(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys() or not obj.keys() <= set(required) | set(optional):
        raise ValueError("Unexpected or missing manifest fields. Evidence scores are not probabilities.")


def _text(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError(f"Require nonempty provenance: {field}.")
    return value.strip()


def _identity(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Case IDs and cohort IDs must be bounded, nonempty identifiers.")
    return value


def _probability(value):
    if type(value) not in (float, int) or not 0 <= value <= 1:
        raise ValueError("Every probability must be a finite number between zero and one.")
    return float(value)


def _index(rows, keys, validate):
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("Require a nonempty bounded case list.")
    indexed = {}
    for row in rows:
        _keys(row, keys)
        case_id = _identity(row["id"])
        if case_id in indexed:
            raise ValueError("Duplicate case ID.")
        indexed[case_id] = validate(row)
    return indexed


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _confidence_bins(rows, bins):
    grouped = [[] for _ in range(bins)]
    for p, y in rows:
        grouped[min(bins - 1, int(p * bins))].append((p, y))
    results = []
    for i, members in enumerate(grouped):
        n = len(members)
        m = sum(y for _, y in members)
        pbar = sum(p for p, _ in members) / n if n >= MIN_BIN_SUPPORT else None
        actual = m / n if n >= MIN_BIN_SUPPORT else None
        results.append({
            "lower_inclusive": i / bins,
            "upper_bound": (i + 1) / bins,
            "upper_inclusive": i == bins - 1,
            "n": n, "positive_labels": m, "mean_probability": pbar,
            "positive_fraction": actual, "absolute_gap": abs(pbar - actual) if pbar is not None else None,
        })
    return results


def _proper_scores(rows, bins):
    n = len(rows)
    counts = _confidence_bins(rows, bins)
    # A wrong certainty gives infinite log loss. Keep it visible without unsafe JSON
    # numeric values or silently clipping its contribution.
    wrong_certainties = sum((p == 0 and y) or (p == 1 and not y) for p, y in rows)
    negative_log_probability_sum = None
    if n and not wrong_certainties:
        negative_log_probability_sum = -sum(math.log(p) if y else math.log1p(-p) for p, y in rows)
    can_ece = n >= MIN_ECE_SUPPORT and all(row["n"] == 0 or row["absolute_gap"] is not None for row in counts)
    return {
        "n": n, "observed_positives": sum(y for _, y in rows),
        "brier": sum((p - y) ** 2 for p, y in rows) / n if n else None,
        "log_loss": negative_log_probability_sum / n if negative_log_probability_sum is not None else None,
        "log_loss_infinite_certainty_errors": wrong_certainties,
        "equal_width_bins": counts,
        "reported_bin_support": sum(r["n"] for r in counts if r["absolute_gap"] is not None),
        "ece": sum(r["n"] * (r["absolute_gap"] or 0.0) for r in counts) / n if can_ece else None,
    }


def evaluate(probability_data: bytes, adjudication_data: bytes) -> dict:
    predictions, labels = _read(probability_data), _read(adjudication_data)
    _keys(predictions, ("cohort_id", "cohort_kind", "event", "provenance", "approval_threshold", "rows"),
          ("constant_baseline",))
    _keys(labels, ("cohort_id", "cohort_kind", "event", "provenance", "rows"))
    cohort = _identity(predictions["cohort_id"])
    kind = predictions["cohort_kind"]
    if (not isinstance(kind, str) or kind not in KINDS or cohort != labels["cohort_id"]
            or kind != labels["cohort_kind"] or predictions["event"] != EVENT or labels["event"] != EVENT):
        raise ValueError("Probability and adjudication manifests must match cohort, kind and the stated event.")
    prob_source, label_source = predictions["provenance"], labels["provenance"]
    _keys(prob_source, ("producer", "probability_method", "constraints", "artifact"))
    _keys(label_source, ("adjudicator", "label_method", "constraints", "artifact", "independence_declared"))
    p_provenance = {key: _text(value, key) for key, value in prob_source.items()}
    l_provenance = {
        key: _text(value, key) for key, value in label_source.items() if key != "independence_declared"
    }
    independence = label_source["independence_declared"]
    if (type(independence) is not bool or independence != (kind == "adjudicated_evaluation")
            or p_provenance["constraints"] != l_provenance["constraints"]):
        raise ValueError("Require declared adjudicator independence only for adjudicated cohorts and identical constraints.")
    if independence and (
        p_provenance["producer"].casefold() == l_provenance["adjudicator"].casefold()
        or p_provenance["artifact"] == l_provenance["artifact"]
    ):
        raise ValueError("Adjudicated cohorts require a separately attributed producer and adjudication artifact.")
    baseline = predictions.get("constant_baseline")
    baseline_probability = baseline_origin = None
    if "constant_baseline" in predictions:
        _keys(baseline, ("probability", "fixed_before_label_access", "origin"))
        if baseline["fixed_before_label_access"] is not True:
            raise ValueError("Baseline must be declared fixed before label access.")
        baseline_probability = _probability(baseline["probability"])
        baseline_origin = _text(baseline["origin"], "baseline origin")
    threshold = _probability(predictions["approval_threshold"])
    if not 0 < threshold < 1:
        raise ValueError("Approval threshold must be strictly between zero and one.")

    def adjudicated(row):
        label, critical = row["eligible"], row["critical_if_incorrectly_approved"]
        if type(label) is not bool or type(critical) is not bool or critical and label:
            raise ValueError("Adjudication requires explicit binary labels; only negatives can be critical.")
        return label, critical

    prob = _index(predictions["rows"], ("id", "probability"),
                  lambda row: _probability(row["probability"]) if row["probability"] is not None else None)
    actual = _index(labels["rows"], ("id", "eligible", "critical_if_incorrectly_approved"), adjudicated)
    if prob.keys() != actual.keys():
        raise ValueError("Probability and adjudication case IDs must match exactly; no rows are dropped.")
    outcomes = Counter({
        "true_positive": 0, "false_positive": 0, "true_negative": 0, "false_negative": 0,
        "abstained_eligible": 0, "abstained_ineligible": 0, "abstained_critical_negatives": 0,
        "critical_negatives_rejected": 0, "critical_false_approvals": 0,
    })
    scored = []
    for case_id in sorted(actual):
        eligible, critical = actual[case_id]
        p = prob[case_id]
        if p is None:
            outcomes["abstained_eligible" if eligible else "abstained_ineligible"] += 1
            outcomes["abstained_critical_negatives"] += critical
            continue
        scored.append((p, eligible))
        approved = p >= threshold
        outcomes[("true_positive" if eligible else "false_positive") if approved
                 else ("false_negative" if eligible else "true_negative")] += 1
        if critical:
            outcomes["critical_false_approvals" if approved else "critical_negatives_rejected"] += 1
    total, n = len(prob), len(scored)
    critical_total = sum(critical for _, critical in actual.values())
    approved_count = outcomes["true_positive"] + outcomes["false_positive"]
    baseline_result = None
    if baseline_probability is not None:
        baseline_result = {
            "origin": baseline_origin, "constant_probability": baseline_probability,
            "scope": "same nonabstained cases as supplied probabilities",
            "scores": _proper_scores([(baseline_probability, y) for _, y in scored], 10),
        }
    return {
        "evaluation": "offline descriptive probability reliability; not calibration certification",
        "cohort_id": cohort, "cohort_kind": kind, "event": EVENT,
        "source_provenance": {
            "probabilities": p_provenance, "adjudication": l_provenance,
            "independence_declared": independence, "independence_verified": False,
            "probabilities_sha256": hashlib.sha256(probability_data).hexdigest(),
            "adjudication_sha256": hashlib.sha256(adjudication_data).hexdigest(),
        },
        "threshold": threshold,
        "selective_decision": {
            "matched_cases": total, "scored_cases": n, "abstentions": total - n, "coverage": n / total,
            "approved_cases": approved_count, "critical_negative_labels": critical_total,
            "counts": outcomes, "false_approval_fraction_among_approved": _ratio(outcomes["false_positive"], approved_count),
            "critical_false_approval_fraction_of_all_critical_negatives": _ratio(
                outcomes["critical_false_approvals"], critical_total
            ),
            "critical_false_approval_fraction_of_scored_critical_negatives": _ratio(
                outcomes["critical_false_approvals"], critical_total - outcomes["abstained_critical_negatives"]
            ),
        },
        "probability_scores_on_nonabstentions": _proper_scores(scored, 10),
        "baseline": baseline_result,
        "limitations": [
            "Probability declarations and adjudication independence are not verifiable from the manifests alone.",
            "Do not substitute evidence completeness, extraction confidence or arbitrary scores for event probabilities.",
            "Selective score metrics exclude explicitly abstained cases; coverage and their outcomes remain visible.",
            "Bins show counts always and rates/gaps only with at least five observations. ECE additionally needs twenty scored observations and no sparse occupied bins.",
            "Reported proper scores and ECE are descriptive; they establish no production calibration, causal accuracy, or independence of correlated cases.",
            "This audit neither calibrates a model nor approves a procurement decision.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probabilities", type=Path)
    parser.add_argument("adjudication", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.probabilities.open("rb") as prob_file, args.adjudication.open("rb") as label_file:
            report = evaluate(prob_file.read(MAX_BYTES + 1), label_file.read(MAX_BYTES + 1))
        rendered = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as out:
                out.write(rendered)
        else:
            print(rendered, end="")
    except (ValueError, OSError, RecursionError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
