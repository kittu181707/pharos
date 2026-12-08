"""Compare reviewed P6 XER or Microsoft Project XML revisions without applying changes."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import defaultdict, deque
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree as ET

from .schedule_network import Calendar
from .schedule_primavera_xer import ImportedXER, XERCalendarReview, import_primavera_xer
from .schedule_project_xml import import_project_xml

_MAX_SCHEDULE_BYTES = 12_000_000
_MAX_REVIEW_BYTES = 100_000
_PROJECT_NS = {"p": "http://schemas.microsoft.com/project"}
_GUID_PATTERN = re.compile(r"\{?[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\}?", re.I)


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
        dependencies = row["predecessor_ids"]
        if len(set(dependencies)) != len(dependencies) or set(dependencies) - tasks.keys():
            raise ValueError(f"The {which} schedule has a duplicate or unknown predecessor for task {key!r}.")
        remaining[key] = len(dependencies)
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


def _xml_value(node, element: str) -> str | None:
    matches = node.findall(f"p:{element}", _PROJECT_NS)
    if len(matches) > 1:
        raise ValueError(f"Duplicate {element} elements make Project XML identity or context ambiguous.")
    return ((matches[0].text or "").strip() or None) if matches else None


def _xml_guid(value: str | None, label: str) -> str | None:
    if not value:
        return None
    if not _GUID_PATTERN.fullmatch(value) or value.startswith("{") != value.endswith("}"):
        raise ValueError(f"Invalid {label} GUID.")
    guid = UUID(value)
    return str(guid) if guid.int else None


def _xml_snapshot(raw: bytes, filename: str, reviewed_calendar: Calendar, version: str) -> tuple[dict, dict]:
    # Use the existing guarded parser as the gatekeeper for encoding, XML
    # declarations, task constraints and working-day semantics. This pass
    # reads only metadata that is not represented by NetworkRequest.
    request = import_project_xml(raw, filename, reviewed_calendar)
    project = ET.fromstring(raw.decode("utf-8-sig"))
    active = {activity.id: activity for activity in request.activities}
    if len(active) != len(request.activities):
        raise ValueError("Project XML task UIDs must be unique.")
    rows = {}
    used_guids = set()
    for task in project.findall("p:Tasks/p:Task", _PROJECT_NS):
        uid = _xml_value(task, "UID")
        if uid == "0" or _xml_value(task, "Summary") in {"1", "true"} or _xml_value(task, "IsNull") in {"1", "true"}:
            continue
        if uid not in active or uid in rows or str(int(uid)) != uid:
            raise ValueError("Project XML task UIDs must be canonical and unique for revision review.")
        activity = active[uid]
        guid = _xml_guid(_xml_value(task, "GUID"), f"task {uid}")
        if guid in used_guids:
            raise ValueError("Project XML task GUIDs must be unique when present.")
        if guid is not None:
            used_guids.add(guid)
        rows[uid] = {"source_id": uid, "task_guid": guid, "working_days": activity.duration,
                     "predecessor_ids": sorted(activity.predecessors), "source": activity.source}
    embedded_calendars = project.findall("p:Calendars", _PROJECT_NS)
    if len(embedded_calendars) > 1:
        raise ValueError("Multiple Project XML calendar collections are unsupported.")
    embedded_digest = hashlib.sha256(ET.tostring(embedded_calendars[0])).hexdigest() if embedded_calendars else None
    info = {"format": "microsoft_project_xml", "version": version, "sha256": hashlib.sha256(raw).hexdigest(),
            "project_guid": _xml_guid(_xml_value(project, "GUID"), "project"),
            "project_start": _xml_value(project, "StartDate"),
            "minutes_per_day": int(_xml_value(project, "MinutesPerDay")),
            "calendar_uid": _xml_value(project, "CalendarUID"),
            "embedded_calendar_fingerprint": embedded_digest,
            "working_weekdays": sorted(request.calendar.weekdays),
            "shutdowns": sorted(day.isoformat() for day in request.calendar.shutdowns)}
    return info, rows


def compare_project_xml_revisions(before: bytes, after: bytes, *, before_filename: str, after_filename: str,
                                  before_calendar: Calendar, after_calendar: Calendar,
                                  before_version: str, after_version: str) -> dict:
    before_version, after_version = before_version.strip(), after_version.strip()
    if not all(0 < len(label) <= 200 for label in (before_version, after_version)) or before_version == after_version:
        raise ValueError("Supply two distinct nonempty revision labels of at most 200 characters.")
    prior, old_rows = _xml_snapshot(before, before_filename, before_calendar, before_version)
    current, new_rows = _xml_snapshot(after, after_filename, after_calendar, after_version)
    _validate_dependencies(old_rows, "before")
    _validate_dependencies(new_rows, "after")
    report = {"before": prior, "after": current, "adds": [], "deletions": [], "changes": [],
              "unchanged_count": 0, "unresolved_mappings": [], "project_context_changes": {},
              "limits": [
                  "Read-only supported XML fields; no changes are applied.",
                  "Project lineage must be reviewed separately; matching GUIDs are not globally authoritative evidence.",
                  "Task comparison requires matching numeric UID and native task GUID; names are not identity.",
                  "The caller supplies calendars; native calendar interpretation, calculated dates and MPP round-trip are unsupported.",
              ]}
    if prior["project_guid"] is None or prior["project_guid"] != current["project_guid"]:
        report["project_context_changes"]["project_guid"] = {"before": prior["project_guid"], "after": current["project_guid"]}
        return {**report, "status": "unresolved_project_identity"}
    for field in ("project_start", "minutes_per_day", "calendar_uid", "embedded_calendar_fingerprint",
                  "working_weekdays", "shutdowns"):
        if prior[field] != current[field]:
            report["project_context_changes"][field] = {"before": prior[field], "after": current[field]}
    old_guids = {row["task_guid"]: key for key, row in old_rows.items() if row["task_guid"] is not None}
    new_guids = {row["task_guid"]: key for key, row in new_rows.items() if row["task_guid"] is not None}
    unsafe_old, unsafe_new = set(), set()

    def unresolved(reason, original, revised):
        if original:
            unsafe_old.add(original["source_id"])
        if revised:
            unsafe_new.add(revised["source_id"])
        report["unresolved_mappings"].append({"reason": reason, "before": original, "after": revised})

    for uid in sorted(old_rows.keys() | new_rows.keys()):
        original, revised = old_rows.get(uid), new_rows.get(uid)
        if (original and original["task_guid"] is None) or (revised and revised["task_guid"] is None):
            unresolved("native_task_guid_missing", original, revised)
        elif original and revised and original["task_guid"] != revised["task_guid"]:
            unresolved("uid_reused_with_different_guid", original, revised)
    for guid in sorted(old_guids.keys() & new_guids.keys()):
        original, revised = old_guids[guid], new_guids[guid]
        if original != revised:
            unresolved("native_guid_retained_but_uid_changed", old_rows[original], new_rows[revised])
    old_identity_missing = any(row["task_guid"] is None for row in old_rows.values())
    new_identity_missing = any(row["task_guid"] is None for row in new_rows.values())
    for uid in sorted(new_rows.keys() - old_rows.keys() - unsafe_new):
        if old_identity_missing:
            unresolved("prior_guid_missing_cannot_confirm_addition", None, new_rows[uid])
        else:
            report["adds"].append(new_rows[uid])
    for uid in sorted(old_rows.keys() - new_rows.keys() - unsafe_old):
        if new_identity_missing:
            unresolved("revised_guid_missing_cannot_confirm_deletion", old_rows[uid], None)
        else:
            report["deletions"].append(old_rows[uid])
    for uid in sorted((old_rows.keys() & new_rows.keys()) - unsafe_old - unsafe_new):
        original, revised = old_rows[uid], new_rows[uid]
        fields = [key for key in ("working_days", "predecessor_ids") if original[key] != revised[key]]
        dependency_holds = sorted((set(original["predecessor_ids"]) & unsafe_old)
                                  | (set(revised["predecessor_ids"]) & unsafe_new))
        if fields or dependency_holds:
            report["changes"].append({"source_id": uid, "task_guid": original["task_guid"], "fields": fields,
                                      "before": original, "after": revised,
                                      "unresolved_predecessor_ids": dependency_holds})
        else:
            report["unchanged_count"] += 1
    status = "unresolved_mapping_or_context" if report["project_context_changes"] or report["unresolved_mappings"] else "review_only"
    return {**report, "status": status}



def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--before-version", required=True)
    parser.add_argument("--after-version", required=True)
    parser.add_argument("--before-calendar", type=Path, required=True)
    parser.add_argument("--after-calendar", type=Path, required=True)
    parser.add_argument("--encoding", choices=("utf-8-sig", "cp1252"), default="utf-8-sig")
    parser.add_argument("--format", choices=("xer", "project-xml"), default="xer")
    args = parser.parse_args(argv)
    try:
        old_raw = _read(args.before, _MAX_SCHEDULE_BYTES)
        new_raw = _read(args.after, _MAX_SCHEDULE_BYTES)
        before_review = _read(args.before_calendar, _MAX_REVIEW_BYTES)
        after_review = _read(args.after_calendar, _MAX_REVIEW_BYTES)
        if args.format == "project-xml":
            if args.encoding != "utf-8-sig":
                raise ValueError("Project XML requires UTF-8; the alternate encoding is for XER only.")
            result = compare_project_xml_revisions(
                old_raw, new_raw, before_filename=args.before.name, after_filename=args.after.name,
                before_calendar=Calendar.model_validate_json(before_review), after_calendar=Calendar.model_validate_json(after_review),
                before_version=args.before_version, after_version=args.after_version,
            )
        else:
            old = import_primavera_xer(old_raw, args.before.name, XERCalendarReview.model_validate_json(before_review),
                                       encoding=args.encoding)
            new = import_primavera_xer(new_raw, args.after.name, XERCalendarReview.model_validate_json(after_review),
                                       encoding=args.encoding)
            result = compare_xer_revisions(old, new, before_version=args.before_version, after_version=args.after_version)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
