"""Conservatively import the whole-day finish-to-start subset of Microsoft Project XML."""
from __future__ import annotations

from datetime import date
import hashlib
import re
from xml.etree import ElementTree as ET

from .schedule_network import Activity, Calendar, NetworkRequest

_NS = {"p": "http://schemas.microsoft.com/project"}
_DURATION = re.compile(r"PT(?:(\d{1,8})H)?(?:(\d{1,8})M)?(?:(0)S)?")
_LIMIT = 12_000_000


def _field(node, field, default=None):
    val = node.findtext("p:" + field, namespaces=_NS)
    return val.strip() if val is not None else default


def import_project_xml(raw: bytes, filename: str, reviewed_calendar: Calendar) -> NetworkRequest:
    """Never infer a calendar or round fractional tasks into compliance."""
    if len(raw) > _LIMIT:
        raise ValueError("Project XML exceeds the 12 MB input limit.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Upload UTF-8 Microsoft Project XML.") from exc
    if "\0" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("XML document type and entity declarations are unsupported.")
    try:
        project = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Cannot parse Microsoft Project XML.") from exc
    if project.tag != "{" + _NS["p"] + "}Project":
        raise ValueError("Expected Microsoft Project XML, not native MPP or Primavera.")
    if _field(project, "ScheduleFromStart", "1") not in {"1", "true"}:
        raise ValueError("Schedule-from-finish projects are unsupported.")
    minutes = _field(project, "MinutesPerDay", "")
    if not re.fullmatch(r"\d{1,4}", minutes) or not 0 < int(minutes) <= 1440:
        raise ValueError("Provide valid Project MinutesPerDay.")
    start = _field(project, "StartDate", "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d\d:\d\d:\d\d)?", start):
        raise ValueError("Provide the Project local StartDate.")
    origin = date.fromisoformat(start[:10])
    if any(_field(r, "ResourceUID") != "-65535" for r in project.findall("p:Assignments/p:Assignment", _NS)):
        raise ValueError("Resource assignments must be removed from this import subset; capacity is not leveled.")
    digest = hashlib.sha256(raw).hexdigest()
    tasks = []
    for task in project.findall("p:Tasks/p:Task", _NS):
        uid = _field(task, "UID", "")
        if uid == "0" or _field(task, "Summary", "0") in {"1", "true"} or _field(task, "IsNull", "0") in {"1", "true"}:
            continue
        if not re.fullmatch(r"\d{1,12}", uid):
            raise ValueError("Each imported task must have a numeric UID.")
        if any(_field(task, key, "0") not in {"0", "false"} for key in ("Manual", "ExternalTask", "PercentComplete")):
            raise ValueError(f"Task {uid}: manual, external, or progressed tasks are unsupported.")
        if _field(task, "Active", "1") not in {"1", "true"}:
            raise ValueError(f"Task {uid}: inactive tasks are unsupported.")
        if (_field(task, "ConstraintType", "0") != "0"
                or _field(task, "CalendarUID", "-1") not in {"-1", _field(project, "CalendarUID", "-1")}
                or _field(task, "LevelingDelay", "0") != "0" or _field(task, "Deadline") is not None):
            raise ValueError(f"Task {uid}: custom constraints or task calendars are unsupported.")
        if _field(task, "DurationFormat", "7") not in {"3", "5", "7", "9"}:
            raise ValueError(f"Task {uid}: unsupported elapsed, estimated, or variable duration format.")
        duration = _DURATION.fullmatch(_field(task, "Duration", ""))
        if not duration or not any(duration.groups()):
            raise ValueError(f"Task {uid}: unsupported duration.")
        total = 60 * int(duration[1] or 0) + int(duration[2] or 0)
        days, partial = divmod(total, int(minutes))
        if partial:
            raise ValueError(f"Task {uid}: fractional working days cannot be imported.")
        predecessors = []
        for link in task.findall("p:PredecessorLink", _NS):
            predecessor = _field(link, "PredecessorUID", "")
            if (not re.fullmatch(r"\d{1,12}", predecessor) or _field(link, "Type") != "1"
                    or _field(link, "CrossProject", "0") not in {"0", "false"} or _field(link, "LinkLag", "0") != "0"):
                raise ValueError(f"Task {uid}: only internal finish-to-start links with zero lag are supported.")
            predecessors.append(predecessor)
        tasks.append(Activity(id=uid, duration=days, predecessors=predecessors,
                              source=f"{filename[:90]} Project Task UID {uid} sha256:{digest}"))
    return NetworkRequest(project_start=origin, calendar=reviewed_calendar, activities=tasks)
