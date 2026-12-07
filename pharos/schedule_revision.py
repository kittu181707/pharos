"""Compare reviewed P6 XER revisions locally without applying schedule changes."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict, deque
from pathlib import Path

from .schedule_primavera_xer import ImportedXER, XERCalendarReview, import_primavera_xer

_MAX_XER_BYTES = 12_000_000
_MAX_REVIEW_BYTES = 100_000


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        result = stream.read(limit + 1)
    if len(result) > limit:
        raise ValueError(f"{path.name}: input exceeds the {limit:,}-byte limit.")
    return result


def _tasks(snapshot: ImportedXER) -> dict:
    activities = {activity.id: activity for activity in snapshot.request.activities}
    return {
        row["id"]: {"source_id": row["id"], "activity_code": row["activity_code"],
                    "working_days": activities[row["id"]].duration,
                    "predecessor_ids": sorted(activities[row["id"]].predecessors),
                    "source": activities[row["id"]].source}
        for row in snapshot.provenance["tasks"]
    }


def _validate_dependencies(tasks: dict, which: str) -> None:
    outgoing = defaultdict(list)
    remaining = {}
    for key, row in tasks.items():
        remaining[key] = len(row["predecessor_ids"])
        for parent in row["predecessor_ids"]:
            outgoing[parent].append(key)
    head = deque(key for key, count in remaining.items() if count == 0)
    visited = 0
    while head:
        current = head.popleft()
        visited += 1
        for next_key in outgoing[current]:
            remaining[next_key] -= 1
            if remaining[next_key] == 0:
                head.append(next_key)
    if visited != len(tasks):
        raise ValueError(f"The {which} schedule contains a dependency cycle.")


def _source(snapshot: ImportedXER, version: str) -> dict:
    return {"version": version, "sha256": snapshot.provenance["sha256"],
            "project_id": snapshot.provenance["project_id"],
            "project_start": snapshot.request.project_start.isoformat(),
            "calendar_id": snapshot.provenance["calendar_id"],
            "calendar_payload_sha256": snapshot.provenance["calendar_payload_sha256"],
            "calendar_review_source": snapshot.provenance["calendar_review_source"],
            "working_start_local": snapshot.provenance["working_start_local"],
            "day_hours": snapshot.provenance["day_hours"],
            "working_weekdays": sorted(snapshot.request.calendar.weekdays),
            "shutdowns": sorted(day.isoformat() for day in snapshot.request.calendar.shutdowns)}


def compare_xer_revisions(old: ImportedXER, new: ImportedXER, *, before_version: str, after_version: str) -> dict:
    before_version = before_version.strip()
    after_version = after_version.strip()
    if not all(0 < len(label) <= 200 for label in (before_version, after_version)) or before_version == after_version:
        raise ValueError("Supply two distinct nonempty revision labels of at most 200 characters.")
    baseline = _tasks(old)
    candidate = _tasks(new)
    _validate_dependencies(baseline, "before")
    _validate_dependencies(candidate, "after")
    previous = _source(old, before_version)
    current = _source(new, after_version)
    report = {
        "before": previous,
        "after": current,
        "adds": [],
        "deletions": [],
        "changes": [],
        "unchanged_count": 0,
        "unresolved_mappings": [],
        "project_context_changes": {},
        "limits": ["Review only; no schedule, database, or upstream system is updated.",
                   "Task matches require checked project lineage, matching TASK IDs and unchanged activity codes.",
                   "Compares the importer-supported working-day durations and finish-to-start predecessor sets, not dates calculated by P6."],
    }
    if previous["project_id"] != current["project_id"]:
        return {**report, "status": "unresolved_project_identity",
                "project_context_changes": {"project_id": {"before": previous["project_id"],
                                                            "after": current["project_id"]}}}
    report["project_context_changes"] = {
        field: {"before": previous[field], "after": current[field]}
        for field in ("project_start", "calendar_id", "calendar_payload_sha256", "working_start_local",
                      "day_hours", "working_weekdays", "shutdowns")
        if previous[field] != current[field]
    }
    old_codes = {row["activity_code"]: key for key, row in baseline.items()}
    new_codes = {row["activity_code"]: key for key, row in candidate.items()}
    unmatched_old = set()
    unmatched_new = set()

    def unresolved(kind, before, after):
        unmatched_old.add(before["source_id"])
        unmatched_new.add(after["source_id"])
        report["unresolved_mappings"].append({"reason": kind, "before": before, "after": after})

    for key in sorted(baseline.keys() & candidate.keys()):
        if baseline[key]["activity_code"] != candidate[key]["activity_code"]:
            unresolved("source_id_retained_but_activity_code_changed", baseline[key], candidate[key])
    for code in sorted(old_codes.keys() & new_codes.keys()):
        if old_codes[code] != new_codes[code]:
            unresolved("activity_code_retained_but_source_id_changed", baseline[old_codes[code]], candidate[new_codes[code]])
    report["adds"] = [candidate[key] for key in sorted(candidate.keys() - baseline.keys() - unmatched_new)]
    report["deletions"] = [baseline[key] for key in sorted(baseline.keys() - candidate.keys() - unmatched_old)]
    matched = (baseline.keys() & candidate.keys()) - unmatched_old - unmatched_new
    for key in sorted(matched):
        previous_row = baseline[key]
        current_row = candidate[key]
        fields = [name for name in ("working_days", "predecessor_ids") if previous_row[name] != current_row[name]]
        unresolved_dependencies = sorted((set(previous_row["predecessor_ids"]) & unmatched_old)
                                         | (set(current_row["predecessor_ids"]) & unmatched_new))
        if fields or unresolved_dependencies:
            report["changes"].append({"source_id": key, "activity_code": previous_row["activity_code"],
                                      "fields": fields, "before": previous_row, "after": current_row,
                                      "unresolved_predecessor_ids": unresolved_dependencies})
        else:
            report["unchanged_count"] += 1
    needs_attention = report["unresolved_mappings"] or report["project_context_changes"]
    return {**report, "status": "unresolved_mapping_or_context" if needs_attention else "review_only"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--before-version", required=True)
    parser.add_argument("--after-version", required=True)
    parser.add_argument("--before-calendar", type=Path, required=True)
    parser.add_argument("--after-calendar", type=Path, required=True)
    parser.add_argument("--encoding", choices=("utf-8-sig", "cp1252"), default="utf-8-sig")
    args = parser.parse_args(argv)
    try:
        old_calendar = XERCalendarReview.model_validate_json(_read(args.before_calendar, _MAX_REVIEW_BYTES))
        new_calendar = XERCalendarReview.model_validate_json(_read(args.after_calendar, _MAX_REVIEW_BYTES))
        old = import_primavera_xer(_read(args.before, _MAX_XER_BYTES), args.before.name, old_calendar, encoding=args.encoding)
        new = import_primavera_xer(_read(args.after, _MAX_XER_BYTES), args.after.name, new_calendar, encoding=args.encoding)
        result = compare_xer_revisions(old, new, before_version=args.before_version, after_version=args.after_version)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
