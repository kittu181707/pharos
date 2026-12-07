"""Strict, offline import of an explicitly reviewed whole-day Primavera P6 XER subset."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
import hashlib
import re
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from .schedule_network import Activity, Calendar, NetworkRequest

_MAX_BYTES = 12_000_000
_ID = re.compile(r"\d{1,12}", re.ASCII)
_DEC = re.compile(r"\d{1,8}(?:\.\d{1,6})?", re.ASCII)
_STAMP = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?", re.ASCII)
_CODES = re.compile(r"[A-Z][A-Z0-9_]{0,47}", re.ASCII)
_COL = re.compile(r"[a-z][a-z0-9_]{0,63}", re.ASCII)
_CORE = {
    "PROJECT": {"proj_id", "clndr_id", "plan_start_date"},
    "CALENDAR": {"clndr_id", "clndr_type", "day_hr_cnt", "clndr_data"},
    "TASK": {"task_id", "proj_id", "clndr_id", "task_code", "task_type", "status_code", "target_drtn_hr_cnt"},
    "TASKPRED": {"task_pred_id", "proj_id", "pred_proj_id", "task_id", "pred_task_id", "pred_type", "lag_hr_cnt"},
}
# Descriptive export metadata is not a source of schedule dates or logic.
_ANCILLARY = {"CURRTYPE", "FINTMPL", "OBS", "PROJECT", "PROJWBS", "USERDATA", "PROJECTCODE",
              "ACTVTYPE", "ACTVCODE", "TASKACTV", "UDFTYPE", "UDFVALUE", "MEMOTYPE", "TASKMEMO"}
_RESOURCES = {"RSRC", "TASKRSRC", "RSRCRATE", "RSRCROLE", "ROLE", "ROLERATE", "PROJRSRC", "RSRCLEVELLIST"}
_DATE_CONSTRAINTS = {"cstr_date", "cstr_date2", "expect_end_date", "act_start_date", "act_end_date",
                     "suspend_date", "resume_date"}


class XERCalendarReview(BaseModel, extra="forbid"):
    calendar_id: Annotated[str, StringConstraints(pattern=r"^\d{1,12}$")]
    calendar_payload_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    workday_start_local: time
    source: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    calendar: Calendar


@dataclass(frozen=True)
class ImportedXER:
    request: NetworkRequest
    provenance: dict


def _tables(raw: bytes, encoding: str) -> dict[str, list[tuple[int, dict[str, str]]]]:
    if len(raw) > _MAX_BYTES:
        raise ValueError("XER input exceeds the 12 MB limit.")
    if encoding not in {"utf-8-sig", "cp1252"}:
        raise ValueError("Use UTF-8 (default) or explicitly choose Windows-1252.")
    try:
        decoded = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError("XER bytes do not match the selected character encoding.") from exc
    if "\0" in decoded:
        raise ValueError("XER cannot contain NUL bytes.")
    tables: dict[str, list] = {}
    table, fields, ended, header = "", [], False, False
    for no, line in enumerate(decoded.split("\n"), 1):
        line = line.removesuffix("\r")
        if not line:
            continue
        mark, *values = line.split("\t")
        if no == 1 and mark == "ERMHDR" and values and re.fullmatch(r"\d+(?:\.\d+){1,3}", values[0]):
            header = True
            continue
        if not header:
            raise ValueError("Expected an ERMHDR Primavera XER header with a dotted version.")
        if ended:
            raise ValueError(f"Unexpected XER data after %E at line {no}.")
        if mark == "%T":
            table = values[0] if values else ""
            if not _CODES.fullmatch(table) or table in tables or any(values[1:]):
                raise ValueError(f"Invalid or repeated XER table at line {no}.")
            tables[table] = []
            fields = []
        elif mark == "%F":
            if not table or fields:
                raise ValueError(f"Unexpected field definition at line {no}.")
            fields = values
            if not fields or len(set(fields)) != len(fields) or not all(_COL.fullmatch(v) for v in fields):
                raise ValueError(f"Invalid or repeated column name at line {no}.")
        elif mark == "%R":
            if not table or not fields or len(values) != len(fields):
                raise ValueError(f"XER row length does not match its columns at line {no}.")
            if table in _RESOURCES:
                raise ValueError(f"Resource tables or assignments are outside this subset: {table} line {no}.")
            if table not in _CORE and table not in _ANCILLARY:
                raise ValueError(f"Cannot ignore populated XER table {table} at line {no}.")
            if table in _CORE:
                if not _CORE[table].issubset(fields):
                    raise ValueError(f"Missing required {table} fields at line {no}.")
                if len(tables[table]) >= (50_000 if table == "TASKPRED" else 20_000):
                    raise ValueError(f"Too many rows in {table}.")
                tables[table].append((no, dict(zip(fields, (v.strip() for v in values)))))
        elif mark == "%E" and not any(values):
            ended = True
        else:
            raise ValueError(f"Unrecognized XER record at line {no}.")
    if not (header and ended):
        raise ValueError("Incomplete XER; expected ERMHDR and %E markers.")
    return tables


def _id(value: str, name: str) -> str:
    if not _ID.fullmatch(value) or int(value) == 0:
        raise ValueError(f"Invalid {name}.")
    return str(int(value))


def _number(value: str, name: str) -> Decimal:
    if not _DEC.fullmatch(value):
        raise ValueError(f"Invalid or unsupported {name}.")
    return Decimal(value)


def _stamp(value: str, name: str) -> datetime:
    if not _STAMP.fullmatch(value):
        raise ValueError(f"Expected dated local XER timestamp for {name}.")
    return datetime.fromisoformat(value)


def import_primavera_xer(raw: bytes, filename: str, review: XERCalendarReview, *, encoding: str = "utf-8-sig") -> ImportedXER:
    if review.workday_start_local.tzinfo is not None:
        raise ValueError("Review must specify the project-local working-day start without a timezone offset.")
    tables = _tables(raw, encoding)
    projects = tables.get("PROJECT", [])
    if len(projects) != 1:
        raise ValueError("Exactly one project must be exported.")
    project_line, project = projects[0]
    project_id = _id(project["proj_id"], "project ID")
    calendar_id = _id(project["clndr_id"], "project calendar ID")
    if calendar_id != _id(review.calendar_id, "reviewed calendar ID"):
        raise ValueError("The reviewed calendar ID does not match the exported project.")
    start = _stamp(project["plan_start_date"], "project planned start")
    if (start.time() != review.workday_start_local or start.weekday() not in review.calendar.weekdays
            or start.date() in review.calendar.shutdowns):
        raise ValueError("Planned start is not at the explicitly reviewed local workday boundary.")
    if project.get("plan_end_date") or (project.get("last_recalc_date") and _stamp(project["last_recalc_date"], "data date") != start):
        raise ValueError("Must-finish constraints and data dates differing from planned start are unsupported.")

    calendar_rows = [(no, row) for no, row in tables.get("CALENDAR", [])
                    if _id(row["clndr_id"], "calendar ID") == calendar_id]
    if len(calendar_rows) != 1:
        raise ValueError("The referenced calendar must have one row in the XER.")
    calendar_line, selected = calendar_rows[0]
    if (selected["clndr_type"] not in {"CA_Base", "CA_Project"}
            or selected.get("base_clndr_id", "") not in {"", "0"}
            or selected.get("rsrc_private", "") not in {"", "N"}
            or selected.get("proj_id", "") not in {"", project["proj_id"]}):
        raise ValueError("Inherited, personal, foreign-project and resource calendars are unsupported.")
    data_hash = hashlib.sha256(selected["clndr_data"].encode("utf-8")).hexdigest()
    if not selected["clndr_data"] or data_hash != review.calendar_payload_sha256:
        raise ValueError("The calendar payload does not match the independently reviewed calendar hash.")
    hours = _number(selected["day_hr_cnt"], "calendar hours per day")
    if not Decimal(0) < hours <= Decimal(24):
        raise ValueError("Calendar hours per day must be in (0, 24].")

    tasks = {}
    used_codes = set()
    for no, row in tables.get("TASK", []):
        key = _id(row["task_id"], f"TASK ID at line {no}")
        if _id(row["proj_id"], "task project") != project_id or _id(row["clndr_id"], "task calendar") != calendar_id:
            raise ValueError(f"Foreign project or alternate activity calendar at TASK line {no}.")
        if row["task_type"] not in {"TT_Task", "TT_Mile", "TT_FinMile"} or row["status_code"] != "TK_NotStart":
            raise ValueError(f"Progressed, resource-dependent, summary and level-of-effort tasks are unsupported (line {no}).")
        if any(row.get(field) for field in _DATE_CONSTRAINTS) or any(
            row.get(field, "") not in {"", "0", "CT_None"} for field in ("cstr_type", "cstr_type2")
        ) or row.get("rsrc_id", "") not in {"", "0"}:
            raise ValueError(f"Constraints, expected dates, actuals and primary resources are unsupported (line {no}).")
        if any(row.get(field) and _number(row[field], field) != 0 for field in
               ("phys_complete_pct", "act_work_qty", "act_equip_qty", "target_work_qty", "target_equip_qty")):
            raise ValueError(f"Task progress and resource-driven work are unsupported (line {no}).")
        duration, remainder = divmod(_number(row["target_drtn_hr_cnt"], "planned duration hours"), hours)
        if remainder or duration > 3660 or (row["task_type"] != "TT_Task" and duration != 0):
            raise ValueError(f"Durations must be whole working days; milestones must be zero (line {no}).")
        if key in tasks or not row["task_code"] or row["task_code"] in used_codes:
            raise ValueError(f"Task and activity IDs must be unique and nonempty (line {no}).")
        used_codes.add(row["task_code"])
        tasks[key] = (no, row["task_code"], int(duration))

    predecessors = defaultdict(list)
    relationship_rows = []
    used_links = set()
    seen_pairs = set()
    for no, row in tables.get("TASKPRED", []):
        key = _id(row["task_pred_id"], "relationship ID")
        parent = _id(row["pred_task_id"], "predecessor activity")
        child = _id(row["task_id"], "successor activity")
        if any(_id(row[field], "relationship project") != project_id for field in ("proj_id", "pred_proj_id")):
            raise ValueError(f"Cross-project relationship at TASKPRED line {no}.")
        if row["pred_type"] != "PR_FS" or _number(row["lag_hr_cnt"], "relationship lag") != 0:
            raise ValueError(f"Only finish-to-start relationships with zero lag are supported (line {no}).")
        if parent not in tasks or child not in tasks or key in used_links or (parent, child) in seen_pairs:
            raise ValueError(f"Unknown task or duplicate relationship at TASKPRED line {no}.")
        used_links.add(key)
        seen_pairs.add((parent, child))
        predecessors[child].append(parent)
        relationship_rows.append({"row": no, "relationship_id": key, "predecessor_id": parent, "successor_id": child})

    file_hash = hashlib.sha256(raw).hexdigest()
    request = NetworkRequest(project_start=start.date(), calendar=review.calendar, activities=[
        Activity(id=key, duration=duration, predecessors=predecessors[key],
                 source=f"XER {filename[:70]} TASK line {no} sha256:{file_hash}")
        for key, (no, _, duration) in tasks.items()
    ])
    return ImportedXER(request, {
        "sha256": file_hash, "project_id": project_id, "project_line": project_line,
        "calendar_id": calendar_id, "calendar_line": calendar_line, "calendar_payload_sha256": data_hash,
        "calendar_review_source": review.source, "day_hours": str(hours),
        "working_start_local": review.workday_start_local.isoformat(),
        "tasks": [{"id": key, "activity_code": code, "row": no} for key, (no, code, _) in tasks.items()],
        "relationships": relationship_rows,
    })


def review_reference(raw: bytes, *, encoding: str = "utf-8-sig") -> dict:
    """Report a calendar ID and hash, without auto-producing an accepted review."""
    tables = _tables(raw, encoding)
    projects = tables.get("PROJECT", [])
    if len(projects) != 1:
        raise ValueError("Exactly one project must be exported.")
    _, project = projects[0]
    calendar_id = _id(project["clndr_id"], "project calendar ID")
    matches = [row for _, row in tables.get("CALENDAR", [])
               if _id(row["clndr_id"], "calendar ID") == calendar_id]
    if len(matches) != 1 or not matches[0]["clndr_data"]:
        raise ValueError("Expected one nonempty referenced calendar payload.")
    return {"calendar_id": calendar_id,
            "calendar_payload_sha256": hashlib.sha256(matches[0]["clndr_data"].encode("utf-8")).hexdigest(),
            "project_planned_start": project["plan_start_date"], "exported_day_hours": matches[0]["day_hr_cnt"],
            "notice": "Inspect the workweek, exceptions and shift start in Primavera; this reference alone is not a review."}
