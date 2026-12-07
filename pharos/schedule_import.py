"""Primavera P6 (.xer) and Microsoft Project (.xml / MSPDI) schedule importers."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from .checks import CitedFact
from .schedule import PurchaseOrderLine, ReadyDate
from .telemetry import ToolOutput, measured


RelType = Literal["FS", "SS", "FF", "SF"]

_P6_REL_MAP: dict[str, RelType] = {
    "PR_FS": "FS",
    "PR_SS": "SS",
    "PR_FF": "FF",
    "PR_SF": "SF",
    "FS": "FS",
    "SS": "SS",
    "FF": "FF",
    "SF": "SF",
}

_MSP_REL_MAP: dict[str, RelType] = {
    "0": "FF",
    "1": "FS",
    "2": "SF",
    "3": "SS",
}

_ISO_DUR_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?(?:(?P<mins>\d+(?:\.\d+)?)M)?(?:(?P<secs>\d+(?:\.\d+)?)S)?)?$"
)


class WorkingCalendar(BaseModel):
    """Normalized working-day calendar."""

    calendar_id: str
    name: str = "Standard"
    working_days: tuple[int, ...] = (0, 1, 2, 3, 4)  # 0=Monday .. 6=Sunday
    hours_per_day: float = Field(default=8.0, gt=0)
    holidays: list[str] = Field(default_factory=list)  # ISO YYYY-MM-DD

    def is_working_day(self, day: date) -> bool:
        if day.weekday() not in self.working_days:
            return False
        return day.isoformat() not in self.holidays

    def add_working_days(self, start: date, days: int) -> date:
        if days == 0:
            return start
        step = 1 if days > 0 else -1
        remaining = abs(days)
        cur = start
        # Guard against degenerate calendars with zero working days
        if not self.working_days:
            return start + timedelta(days=days)
        while remaining > 0:
            cur += timedelta(days=step)
            if self.is_working_day(cur):
                remaining -= 1
        return cur

    def working_days_between(self, start: date, end: date) -> int:
        if end == start:
            return 0
        step = 1 if end > start else -1
        cur = start
        count = 0
        while cur != end:
            cur += timedelta(days=step)
            if self.is_working_day(cur):
                count += step
        return count


class Dependency(BaseModel):
    """Normalized predecessor/successor relationship."""

    predecessor_id: str
    successor_id: str
    rel_type: RelType = "FS"
    lag_days: float = 0.0


class ScheduleItem(BaseModel):
    """Normalized schedule activity or procurement task."""

    item_id: str
    name: str
    wbs_id: str | None = None
    calendar_id: str | None = None
    duration_days: float = Field(default=0.0, ge=0.0)
    start_date: str | None = None
    finish_date: str | None = None
    early_start_week: int | None = None
    early_finish_week: int | None = None
    is_milestone: bool = False
    is_summary: bool = False
    is_critical: bool = False
    total_float_days: float | None = None
    percent_complete: float = Field(default=0.0, ge=0.0, le=100.0)
    resource_ids: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ScheduleMilestone(BaseModel):
    """Normalized project milestone."""

    milestone_id: str
    name: str
    item_id: str
    target_date: str | None = None
    target_week: int | None = None
    is_critical: bool = False


class NormalizedSchedule(ToolOutput):
    """Normalized Pharos schedule structure produced by P6 / MS Project parsers."""

    source_format: Literal["p6_xer", "msp_xml", "pharos"]
    project_id: str
    project_name: str
    data_date: str | None = None
    items: list[ScheduleItem] = Field(default_factory=list)
    dependencies: list[Dependency] = Field(default_factory=list)
    calendars: dict[str, WorkingCalendar] = Field(default_factory=dict)
    milestones: list[ScheduleMilestone] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def item_map(self) -> dict[str, ScheduleItem]:
        return {item.item_id: item for item in self.items}

    def predecessors_of(self, item_id: str) -> list[Dependency]:
        return [dep for dep in self.dependencies if dep.successor_id == item_id]

    def successors_of(self, item_id: str) -> list[Dependency]:
        return [dep for dep in self.dependencies if dep.predecessor_id == item_id]

    def to_network_request(self, project_start: date | None = None):
        """Convert into the release's reviewed dated CPM request (pharos.schedule_network.NetworkRequest).

        Lossless only: raises ValueError naming anything the strict subset cannot represent (non-FS links,
        lags, resources, progress, mixed calendars, fractional days) rather than approximating it.
        """
        from .schedule_network import Activity, Calendar, NetworkRequest

        real = [i for i in self.items if not i.is_summary]
        problems: list[str] = []
        if len({i.calendar_id for i in real}) > 1:
            problems.append("multiple activity calendars")
        if any(d.rel_type != "FS" or d.lag_days for d in self.dependencies):
            problems.append("non-FS relationships or lags")
        if any(i.resource_ids for i in real):
            problems.append("resource assignments")
        if any(i.percent_complete for i in real):
            problems.append("progressed activities")
        if any(i.duration_days != int(i.duration_days) for i in real):
            problems.append("fractional working days")
        start = project_start
        if start is None:
            raw = self.data_date or next((i.start_date for i in real if i.start_date), None)
            start = date.fromisoformat(raw) if raw else None
        if start is None:
            problems.append("no project start date")
        if problems:
            raise ValueError("Outside the reviewed CPM subset: " + ", ".join(problems) + ".")
        cal = self.calendars.get(real[0].calendar_id or "") if real else None
        calendar = Calendar(weekdays=set(cal.working_days) if cal and cal.working_days else {0, 1, 2, 3, 4},
                            shutdowns={date.fromisoformat(h) for h in cal.holidays} if cal else set())
        preds: dict[str, list[str]] = {}
        known = {i.item_id for i in real}
        for dep in self.dependencies:
            if dep.predecessor_id in known and dep.successor_id in known:
                preds.setdefault(dep.successor_id, []).append(dep.predecessor_id)
        return NetworkRequest(project_start=start, calendar=calendar, activities=[
            Activity(id=i.item_id, duration=int(i.duration_days), predecessors=preds.get(i.item_id, []),
                     source=f"{self.source_format}:{self.project_id}:{i.item_id}")
            for i in real])

    def to_po_lines(self, source: str = "imported_schedule", include_milestones: bool = False) -> list[PurchaseOrderLine]:
        """Convert schedule items into Pharos PurchaseOrderLine objects."""
        lines: list[PurchaseOrderLine] = []
        for item in self.items:
            if item.is_summary:
                continue
            if item.is_milestone and not include_milestones:
                continue
            week = item.early_finish_week
            if week is not None and week < 0:
                week = 0
            lines.append(
                PurchaseOrderLine(
                    line_id=item.item_id,
                    baseline=ReadyDate(
                        week=week,
                        source=f"{source}:{item.item_id}",
                    ),
                )
            )
        return lines


def _guard_text(text: str, *, xml: bool) -> None:
    """Apply the same input gates as the reviewed release importers (size, NUL, XML DTD/entities)."""
    from .schedule_primavera_xer import _MAX_BYTES  # one shared limit with the strict importers
    from .schedule_project_xml import _LIMIT

    limit = _LIMIT if xml else _MAX_BYTES
    if len(text) > limit:
        raise ValueError(f"Schedule input exceeds the {limit // 1_000_000} MB limit.")
    if "\0" in text:
        raise ValueError("Schedule input cannot contain NUL bytes.")
    if xml and re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("XML document type and entity declarations are unsupported.")


def _parse_iso_date(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    if not text:
        return None
    # Common P6 format: "2026-03-15 08:00" or "2026-03-15T08:00:00"
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).date().isoformat()
        except ValueError:
            continue
    if len(text) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", text):
        return text[:10]
    return None


def _week_from_dates(origin_iso: str | None, target_iso: str | None) -> int | None:
    if not origin_iso or not target_iso:
        return None
    try:
        origin = date.fromisoformat(origin_iso)
        target = date.fromisoformat(target_iso)
    except ValueError:
        return None
    return max(0, (target - origin).days // 7)


def _safe_float(raw: str | None, default: float = 0.0) -> float:
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except ValueError:
        return default


def _parse_p6_calendar_weekdays(clndr_data: str) -> tuple[int, ...]:
    """Extract working weekdays from P6 clndr_data lisp-like blob if present."""
    if not clndr_data:
        return (0, 1, 2, 3, 4)
    # P6 encodes DaysOfWeek blocks as (0||1()...).. (0||7()...) where 1=Sun .. 7=Sat
    # When a day has working hours like (s|08:00|f|17:00), it is a working day.
    day_map = {"1": 6, "2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5}
    working: list[int] = []
    for p6_day, py_day in day_map.items():
        pattern = rf"\(0\|\|{p6_day}\(\)([^)]*(?:\([^)]*\)[^)]*)*)\)"
        match = re.search(pattern, clndr_data)
        if match and ("s|" in match.group(1) or "08:" in match.group(1)):
            working.append(py_day)
    if not working:
        return (0, 1, 2, 3, 4)
    return tuple(sorted(set(working)))


@measured
def parse_p6_xer(content: str | Path) -> NormalizedSchedule:
    """Parse Primavera P6 .xer text or file path into a NormalizedSchedule."""
    text = Path(content).read_text(encoding="utf-8", errors="replace") if isinstance(content, Path) else content
    if not isinstance(text, str) or "%T" not in text:
        raise ValueError("Invalid Primavera P6 XER content: missing %T table markers.")
    _guard_text(text, xml=False)

    tables: dict[str, list[dict[str, str]]] = {}
    current_table: str | None = None
    headers: list[str] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r\n")
        if not line:
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag == "%T":
            current_table = parts[1].strip() if len(parts) > 1 else ""
            tables.setdefault(current_table, [])
            headers = []
        elif tag == "%F":
            headers = [h.strip() for h in parts[1:]]
        elif tag == "%R" and current_table and headers:
            values = parts[1:]
            row = {headers[i]: (values[i] if i < len(values) else "") for i in range(len(headers))}
            tables[current_table].append(row)

    warnings: list[str] = []
    projects = tables.get("PROJECT", [])
    proj = projects[0] if projects else {}
    project_id = proj.get("proj_id", "P6-PROJ") or "P6-PROJ"
    project_name = proj.get("proj_short_name", "") or proj.get("proj_name", "") or "Primavera P6 Project"
    data_date = _parse_iso_date(proj.get("last_recalc_date") or proj.get("plan_start_date"))

    calendars: dict[str, WorkingCalendar] = {}
    for row in tables.get("CALENDAR", []):
        cid = row.get("clndr_id", "").strip()
        if not cid:
            continue
        hours = _safe_float(row.get("day_hr_cnt"), 8.0)
        if hours <= 0:
            hours = 8.0
        calendars[cid] = WorkingCalendar(
            calendar_id=cid,
            name=row.get("clndr_name", "") or f"Calendar {cid}",
            working_days=_parse_p6_calendar_weekdays(row.get("clndr_data", "")),
            hours_per_day=hours,
        )
    if not calendars:
        calendars["default"] = WorkingCalendar(calendar_id="default", name="Default 5-day")

    # Resource assignments by task_id
    task_resources: dict[str, list[str]] = {}
    for row in tables.get("TASKRSRC", []):
        tid = row.get("task_id", "").strip()
        rid = row.get("rsrc_id", "").strip()
        if tid and rid:
            task_resources.setdefault(tid, []).append(rid)

    items: list[ScheduleItem] = []
    milestones: list[ScheduleMilestone] = []
    task_rows = tables.get("TASK", [])
    if not task_rows:
        warnings.append("No TASK rows found in XER file.")

    # Infer data_date from earliest start if PROJECT lacked one
    if data_date is None:
        starts = [
            d
            for d in (_parse_iso_date(r.get("early_start_date") or r.get("target_start_date")) for r in task_rows)
            if d is not None
        ]
        if starts:
            data_date = min(starts)

    for row in task_rows:
        tid = row.get("task_id", "").strip()
        if not tid:
            continue
        cal_id = row.get("clndr_id", "").strip() or None
        hours_per_day = calendars[cal_id].hours_per_day if cal_id and cal_id in calendars else 8.0
        dur_hours = _safe_float(row.get("target_drtn_hr_cnt") or row.get("remain_drtn_hr_cnt"), 0.0)
        dur_days = round(max(0.0, dur_hours / hours_per_day), 4)
        float_raw = row.get("total_float_hr_cnt")
        float_days = round(_safe_float(float_raw) / hours_per_day, 4) if float_raw not in (None, "") else None
        task_type = row.get("task_type", "").strip()
        is_milestone = task_type in {"TT_Mile", "TT_FinMile"} or dur_days == 0.0
        start_iso = _parse_iso_date(row.get("early_start_date") or row.get("target_start_date"))
        finish_iso = _parse_iso_date(row.get("early_end_date") or row.get("target_end_date"))
        is_critical = (float_days is not None and float_days <= 0.0)
        pct = min(100.0, max(0.0, _safe_float(row.get("phys_complete_pct"), 0.0)))
        name = row.get("task_name", "").strip() or row.get("task_code", "").strip() or tid
        item = ScheduleItem(
            item_id=tid,
            name=name,
            wbs_id=row.get("wbs_id", "").strip() or None,
            calendar_id=cal_id,
            duration_days=dur_days,
            start_date=start_iso,
            finish_date=finish_iso,
            early_start_week=_week_from_dates(data_date, start_iso),
            early_finish_week=_week_from_dates(data_date, finish_iso),
            is_milestone=is_milestone,
            is_summary=task_type == "TT_WBS",
            is_critical=is_critical,
            total_float_days=float_days,
            percent_complete=pct,
            resource_ids=task_resources.get(tid, []),
            metadata={"task_code": row.get("task_code", ""), "task_type": task_type},
        )
        items.append(item)
        if is_milestone:
            milestones.append(
                ScheduleMilestone(
                    milestone_id=f"MS-{tid}",
                    name=name,
                    item_id=tid,
                    target_date=finish_iso or start_iso,
                    target_week=item.early_finish_week if item.early_finish_week is not None else item.early_start_week,
                    is_critical=is_critical,
                )
            )

    item_ids = {it.item_id: it for it in items}
    dependencies: list[Dependency] = []
    for row in tables.get("TASKPRED", []):
        succ = row.get("task_id", "").strip()
        pred = row.get("pred_task_id", "").strip()
        if not succ or not pred:
            continue
        if succ not in item_ids or pred not in item_ids:
            warnings.append(f"Skipped dangling dependency {pred} -> {succ}.")
            continue
        cal_id = item_ids[succ].calendar_id
        hours_per_day = calendars[cal_id].hours_per_day if cal_id and cal_id in calendars else 8.0
        lag_days = round(_safe_float(row.get("lag_hr_cnt"), 0.0) / hours_per_day, 4)
        rel = _P6_REL_MAP.get(row.get("pred_type", "PR_FS").strip(), "FS")
        dependencies.append(
            Dependency(predecessor_id=pred, successor_id=succ, rel_type=rel, lag_days=lag_days)
        )

    return NormalizedSchedule(
        source_format="p6_xer",
        project_id=project_id,
        project_name=project_name,
        data_date=data_date,
        items=items,
        dependencies=dependencies,
        calendars=calendars,
        milestones=milestones,
        warnings=warnings,
    )


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _child_text(elem: ET.Element, name: str) -> str | None:
    for child in elem:
        if _strip_ns(child.tag) == name:
            return child.text.strip() if child.text else ""
    return None


def _children(elem: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in elem if _strip_ns(child.tag) == name]


def _parse_iso_duration_days(raw: str | None, hours_per_day: float = 8.0) -> float:
    if not raw:
        return 0.0
    text = raw.strip()
    m = _ISO_DUR_RE.match(text)
    if not m:
        return 0.0
    days = float(m.group("days") or 0.0)
    hours = float(m.group("hours") or 0.0)
    mins = float(m.group("mins") or 0.0)
    secs = float(m.group("secs") or 0.0)
    total_hours = days * hours_per_day + hours + mins / 60.0 + secs / 3600.0
    return round(total_hours / hours_per_day, 4)


@measured
def parse_msp_xml(content: str | Path) -> NormalizedSchedule:
    """Parse Microsoft Project XML (MSPDI) text or file path into a NormalizedSchedule."""
    text = Path(content).read_text(encoding="utf-8", errors="replace") if isinstance(content, Path) else content
    if not isinstance(text, str):
        raise ValueError("Invalid Microsoft Project XML content.")
    _guard_text(text, xml=True)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid Microsoft Project XML: {exc}") from exc

    if _strip_ns(root.tag) != "Project":
        raise ValueError("Invalid Microsoft Project XML: root element must be <Project>.")

    warnings: list[str] = []
    project_name = _child_text(root, "Title") or _child_text(root, "Name") or "MS Project Schedule"
    project_id = _child_text(root, "GUID") or _child_text(root, "Name") or "MSP-PROJ"
    data_date = _parse_iso_date(_child_text(root, "StatusDate") or _child_text(root, "StartDate"))

    mins_per_day = _safe_float(_child_text(root, "MinutesPerDay"), 480.0)
    hours_per_day = mins_per_day / 60.0 if mins_per_day > 0 else 8.0

    # Calendars
    calendars: dict[str, WorkingCalendar] = {}
    for cals_el in _children(root, "Calendars"):
        for cal_el in _children(cals_el, "Calendar"):
            cid = _child_text(cal_el, "UID") or ""
            if not cid:
                continue
            cname = _child_text(cal_el, "Name") or f"Calendar {cid}"
            # MSP DayType: 1=Sun, 2=Mon, 3=Tue, 4=Wed, 5=Thu, 6=Fri, 7=Sat
            msp_day_map = {"1": 6, "2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5}
            working = set(range(5))  # default Mon-Fri
            for wds_el in _children(cal_el, "WeekDays"):
                for wd_el in _children(wds_el, "WeekDay"):
                    dt = _child_text(wd_el, "DayType") or ""
                    dw = _child_text(wd_el, "DayWorking")
                    if dt in msp_day_map and dw is not None:
                        py_day = msp_day_map[dt]
                        if dw in {"1", "true", "True"}:
                            working.add(py_day)
                        else:
                            working.discard(py_day)
            holidays: list[str] = []
            for exs_el in _children(cal_el, "Exceptions"):
                for ex_el in _children(exs_el, "Exception"):
                    dw = _child_text(ex_el, "DayWorking")
                    if dw in {"0", "false", "False"}:
                        for tp in _children(ex_el, "TimePeriod"):
                            fdate = _parse_iso_date(_child_text(tp, "FromDate"))
                            if fdate:
                                holidays.append(fdate)
            calendars[cid] = WorkingCalendar(
                calendar_id=cid,
                name=cname,
                working_days=tuple(sorted(working)),
                hours_per_day=hours_per_day,
                holidays=sorted(set(holidays)),
            )
    if not calendars:
        calendars["1"] = WorkingCalendar(calendar_id="1", name="Standard", hours_per_day=hours_per_day)

    # Resource assignments
    task_resources: dict[str, list[str]] = {}
    for assigns_el in _children(root, "Assignments"):
        for assign_el in _children(assigns_el, "Assignment"):
            tuid = _child_text(assign_el, "TaskUID") or ""
            ruid = _child_text(assign_el, "ResourceUID") or ""
            if tuid and ruid and ruid != "-65535":
                task_resources.setdefault(tuid, []).append(ruid)

    items: list[ScheduleItem] = []
    milestones: list[ScheduleMilestone] = []
    raw_deps: list[Dependency] = []

    task_elements: list[ET.Element] = []
    for tasks_el in _children(root, "Tasks"):
        task_elements.extend(_children(tasks_el, "Task"))

    if data_date is None:
        starts = [
            d
            for d in (_parse_iso_date(_child_text(t, "Start")) for t in task_elements)
            if d is not None
        ]
        if starts:
            data_date = min(starts)

    for task_el in task_elements:
        uid = _child_text(task_el, "UID") or ""
        if not uid:
            continue
        # UID 0 is the project summary task in MSPDI; skip if it has no name or Summary=1 and UID=0
        is_summary = (_child_text(task_el, "Summary") in {"1", "true", "True"})
        if uid == "0" and is_summary:
            continue
        name = _child_text(task_el, "Name") or f"Task {uid}"
        cal_id = _child_text(task_el, "CalendarUID") or None
        hpd = calendars[cal_id].hours_per_day if cal_id and cal_id in calendars else hours_per_day
        dur_days = _parse_iso_duration_days(_child_text(task_el, "Duration"), hpd)
        is_milestone = (_child_text(task_el, "Milestone") in {"1", "true", "True"}) or (dur_days == 0.0 and not is_summary)
        is_critical = (_child_text(task_el, "Critical") in {"1", "true", "True"})
        start_iso = _parse_iso_date(_child_text(task_el, "Start"))
        finish_iso = _parse_iso_date(_child_text(task_el, "Finish"))
        slack_raw = _child_text(task_el, "TotalSlack")
        float_days: float | None = None
        if slack_raw:
            # TotalSlack in MSPDI is in tenths of a minute
            float_days = round(_safe_float(slack_raw) / (10.0 * 60.0 * hpd), 4)
        pct = min(100.0, max(0.0, _safe_float(_child_text(task_el, "PercentComplete"), 0.0)))

        item = ScheduleItem(
            item_id=uid,
            name=name,
            wbs_id=_child_text(task_el, "WBS") or None,
            calendar_id=cal_id,
            duration_days=dur_days,
            start_date=start_iso,
            finish_date=finish_iso,
            early_start_week=_week_from_dates(data_date, start_iso),
            early_finish_week=_week_from_dates(data_date, finish_iso),
            is_milestone=is_milestone,
            is_summary=is_summary,
            is_critical=is_critical,
            total_float_days=float_days,
            percent_complete=pct,
            resource_ids=task_resources.get(uid, []),
            metadata={"msp_id": _child_text(task_el, "ID") or ""},
        )
        items.append(item)
        if is_milestone:
            milestones.append(
                ScheduleMilestone(
                    milestone_id=f"MS-{uid}",
                    name=name,
                    item_id=uid,
                    target_date=finish_iso or start_iso,
                    target_week=item.early_finish_week if item.early_finish_week is not None else item.early_start_week,
                    is_critical=is_critical,
                )
            )

        for pred_el in _children(task_el, "PredecessorLink"):
            pred_uid = _child_text(pred_el, "PredecessorUID") or ""
            if not pred_uid:
                continue
            rel = _MSP_REL_MAP.get(_child_text(pred_el, "Type") or "1", "FS")
            lag_raw = _safe_float(_child_text(pred_el, "LinkLag"), 0.0)
            # LinkLag in MSPDI is tenths of a minute
            lag_days = round(lag_raw / (10.0 * 60.0 * hpd), 4)
            raw_deps.append(Dependency(predecessor_id=pred_uid, successor_id=uid, rel_type=rel, lag_days=lag_days))

    valid_ids = {it.item_id for it in items}
    dependencies: list[Dependency] = []
    for dep in raw_deps:
        if dep.predecessor_id in valid_ids and dep.successor_id in valid_ids:
            dependencies.append(dep)
        else:
            warnings.append(f"Skipped dangling dependency {dep.predecessor_id} -> {dep.successor_id}.")

    return NormalizedSchedule(
        source_format="msp_xml",
        project_id=project_id,
        project_name=project_name,
        data_date=data_date,
        items=items,
        dependencies=dependencies,
        calendars=calendars,
        milestones=milestones,
        warnings=warnings,
    )
