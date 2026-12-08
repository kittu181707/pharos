"""decide_and_ask: compare baseline and alternate at the same project milestone.

Answers the buyer's recovery target: yes / only_if / no_not_alone / no / needs_data. Dates are
compared at the milestone (not lead time against lead time), approvals and remediation are
included only when documented, and costs are reported only when a quote or documented estimate
backs them.
"""
from __future__ import annotations

from typing import Any, Optional

import hashlib
import json
import math
import re
from datetime import date
from decimal import Decimal

from .checks import ComparableObservation, ProductionRange, WeekFact, estimate_arrival
from .context import CaseContext
from .exposure import CostRangeInput, add_delay_exposure
from .quote_intake import extract_substitution_quote_cost
from .recovery_options import ExpediteQuote, QuotePrice, QuoteValidity, plan_quote_sets
from .stages import Stage, assess_stage_path
from .schedule import OpenCondition, PurchaseOrderLine, ReadyDate, Scenario, assess_delivery_risk
from .scope import LeveledScope, ScopeRequest, level_recovery_quote, unmatched_scope_issue
from .schemas import (
    SubmittalCheck,
    CostItem,
    DecisionResult,
    Finding,
    MilestoneResult,
    PlanAssessment,
    PlanFit,
    PlanLineAction,
    Requirement,
    ScreenResult,
)


def _g(x: float) -> str:
    return f"{x:g}"


def _uniq(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for s in seq:
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _calendar_date(value: Any, field: str) -> date:
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{field} must be a calendar date in YYYY-MM-DD format.")


def _ceil(x: Any) -> int:
    """Whole weeks, rounding part weeks up (the cautious direction for a delivery date)."""
    return max(0, int(math.ceil(float(x) - 1e-9)))


def _src(evs: list) -> str:
    if not evs:
        return ""
    e = evs[0]
    return f"{e.document}{', rev ' + e.revision if e.revision else ''} p.{e.page}: {e.quote}"[:400]


def _alternate_supplier(ctx: CaseContext, sub_name: str) -> str:
    supplier = ctx.f("alternate", "manufacturer")
    if supplier.status == "documented" and isinstance(supplier.value, str) and supplier.value.strip():
        return supplier.value.strip()
    return f"{sub_name} vendor"


def _route_supplier(route: dict[str, Any]) -> str:
    for key in ("vendor", "supplier", "owner", "party"):
        value = route.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    source = route.get("source")
    if isinstance(source, str):
        match = re.match(r"\s*(?:quote|proposal|estimate)\b[^,]*,\s*(.+?)\s*$", source, re.I)
        if match:
            return match.group(1)
    return "Route contractor"


def _blocker_phrase(f: Finding) -> str:
    return {
        "weight:elevator": "the elevator route blocked",
        "dims:door": "the door route blocked",
        "dims:ceiling": "the overhead clearance exceeded",
        "weight:slab": "the floor loading limit exceeded",
        "heat:cooling": "the cooling allowance exceeded",
    }.get(f.key, f"'{f.title.lower()}' unresolved")


def _collect_questions(findings: list[Finding]) -> tuple[list[str], list[str], list[str]]:
    vendor, eng, copy = [], [], []
    for f in findings:
        q = f.follow_up.question
        if not q:
            continue
        if f.follow_up.kind in {"vendor", "route"}:
            vendor.append(q)
        elif f.follow_up.kind == "engineer":
            eng.append(q)
        elif f.follow_up.kind == "readable_copy":
            copy.append(q)
    return _uniq(vendor), _uniq(eng), _uniq(copy)


def decide(ctx: CaseContext, screen_res: ScreenResult, compliance: Optional[SubmittalCheck]) -> DecisionResult:
    if ctx.facts.get("site_media"):  # opt-in job-site media findings; no effect without media
        from .site_media_bridge import augment_screen
        screen_res = augment_screen(ctx, screen_res)
    findings = screen_res.findings
    settled = [f.key for f in findings if f.label in {"conclusive", "cleared"}]
    open_keys = [f.key for f in findings if f.label not in {"conclusive", "cleared"}]
    verification_findings = [f for f in findings if (f.topic == "physical" and f.label in {"not_stated", "could_not_read"})
                             or _unanchored_electrical_gap(ctx, f)]
    verification_keys = {f.key for f in verification_findings}
    vendor_q, eng_q, copy_q = _collect_questions(findings)
    requirements = compliance.requirements if compliance else []
    checks = [r for r in requirements if not r.field.startswith("procedure:")]
    for procedure in (r for r in requirements if r.field.startswith("procedure:")):
        vendor_q.append(f"Provide the required substitution deviation list: {procedure.requirement_evidence[0].quote}")
    unfilled = [r.label for r in checks if r.basis == "unfilled project rating"]
    compliance_holds = []
    for check in checks:
        if check.verdict == "complies" or check.basis == "unfilled project rating":
            continue
        if check.field.startswith("unassessed:") and check.requirement_evidence:
            evidence = check.requirement_evidence[0]
            compliance_holds.append(f"Provide evidence for ‘{evidence.quote}’ ({evidence.document}, page {evidence.page})")
        else:
            compliance_holds.append(f"{check.label}: {check.verdict} (required: {check.basis}; offered: {check.submittal_value})")
    if not checks:
        compliance_holds.append("No supported buyer requirements were verified against the offer")
    for hold in compliance_holds:
        vendor_q.append(f"Please resolve before substitution: {hold}.")
    spec_request = None
    if unfilled:
        spec_request = "Request the issued project specification with these ratings filled in: " + ", ".join(unfilled)
        copy_q.append(spec_request)
        compliance_holds.append(spec_request)
    missing = list(screen_res.missing_project_facts)
    sched = ctx.schedule
    target = ctx.target
    lt = ctx.f("alternate", "lead_time_weeks")
    st = ctx.f("alternate", "lead_time_start")
    refs = [d.ref() for d in ctx.docs.values()]
    evidence_basis = ("Minimum evidence score across assessed findings, also reduced by open compliance checks. "
                      "This score describes the available evaluation evidence. Supplier delivery certainty comes from the dated range and open conditions.")
    confs = [f.confidence for f in findings if f.confidence > 0]
    base_conf = min(confs, default=0.0)
    if compliance_holds:
        base_conf = min(base_conf, min((r.confidence for r in checks), default=0.0))

    def result(answer: str, headline: str, **kw: Any) -> DecisionResult:
        return DecisionResult(
            case_id=ctx.case_id, version=0, inputs_hash=ctx.inputs_hash, target_weeks=target, answer=answer,  # type: ignore[arg-type]
            headline=headline, settled=settled, open=open_keys, findings=findings, requirement_checks=checks,
            vendor_questions=_uniq(vendor_q), engineer_questions=_uniq(eng_q), readable_copy_requests=_uniq(copy_q),
            missing_project_facts=_uniq(missing), documents=refs, evidence_score_basis=evidence_basis, **kw,
        )

    # ---- needs data: lead time of the alternate
    timing_hold = None
    timing_question = None
    if lt.status != "documented":
        if lt.status == "could_not_read":
            copy_q.append(f"The quoted delivery lead time could not be read (page(s) {lt.unreadable_pages}). Please send a text-based copy or state the delivery lead time and its start condition.")
            why = "The alternate's quoted lead time could not be read."
        elif lt.status == "conflicting":
            vendor_q.append("The submittal gives conflicting delivery lead times. Please confirm one delivery lead time and whether it counts from order placement or from approved drawings.")
            why = "The alternate's submittal gives conflicting lead times."
        else:
            vendor_q.append("Please confirm the earliest committed on-site delivery date, or state the quoted delivery lead time and whether it counts from order placement or from approved drawings.")
            why = "The alternate's quoted lead time is not stated."
        timing_hold = f"Cannot say how many weeks this swap recovers. {why}"
        timing_question = (copy_q if lt.status == "could_not_read" else vendor_q)[-1]

    # ---- needs data: schedule
    if ctx.schedule_conflicts:
        schedule_doc = ctx.docs["schedule"]
        rev = f", revision {schedule_doc.effective_revision}" if schedule_doc.effective_revision else ""
        keys = ", ".join(ctx.schedule_conflicts)
        missing.append(
            f"Controlling schedule inputs ({keys}): uploaded {schedule_doc.name}{rev} and "
            "caller-supplied project facts do not agree. Confirm the uploaded schedule, or provide its revised document."
        )
        return result(
            "needs_data", "The controlling schedule inputs need reconciliation before this recovery can be evaluated.",
            conditions=[], cost_note="", confidence=0.0, schedule_answer="needs_data",
        )
    items = (sched or {}).get("items") if isinstance(sched, dict) else None
    if not sched or not isinstance(items, list) or not items:
        missing.append("project schedule: baseline arrival week of the substituted item and the arrival weeks of the other items the milestone needs")
        return result(
            "needs_data",
            timing_hold or "Milestone dates and controlling items are needed to say how many weeks this swap can recover. "
            "Provide the baseline arrival week of the substituted item and the arrival weeks of the other items the milestone depends on.",
            conditions=[], cost_note="", confidence=0.3, schedule_answer="needs_data",
        )
    sub_id = sched.get("substituted_item")
    sub = next((i for i in items if i.get("id") == sub_id), None) or next((i for i in items if i.get("role") == "substitution"), None)
    base_sub = _num((sub or {}).get("baseline_arrival_week", (sub or {}).get("arrival_week")))
    if sub is None or base_sub is None:
        missing.append("baseline arrival week of the substituted item")
        return result("needs_data", "The schedule does not give the baseline arrival week of the substituted item.", conditions=[], cost_note="", confidence=0.3, schedule_answer="needs_data")

    sub_name = str(sched.get("substituted_item_label") or sub.get("name") or "substituted item")
    alternate_supplier = _alternate_supplier(ctx, sub_name)
    others: list[tuple[str, float, Optional[str]]] = []
    unknown_items: list[str] = []
    for it in items:
        if it is sub or it.get("requires") is False:
            continue
        w = _num(it.get("arrival_week", it.get("baseline_arrival_week")))
        if w is not None:
            others.append((str(it.get("name") or it.get("id")), w, it.get("vendor")))
        else:
            unknown_items.append(str(it.get("name") or it.get("id")))
    if unknown_items:
        for n in unknown_items:
            missing.append(f"arrival week of '{n}' (the milestone needs it; set requires=false if it does not)")
        return result(
            "needs_data",
            f"The schedule gives no arrival week for {', '.join(unknown_items)}, which the {str((sched.get('milestone') or {}).get('name') or 'milestone').lower()} needs. "
            "Without it the controlling item, and so the weeks the swap can recover, cannot be stated.",
            conditions=[], cost_note="", confidence=0.3, schedule_answer="needs_data",
        )
    ms_cfg = sched.get("milestone") or {}
    ms_name = str(ms_cfg.get("name") or "Milestone")
    install_test = _num(ms_cfg.get("install_test_weeks"))
    raw_deadline = ms_cfg.get("required_handoff_week")
    deadline = WeekFact.model_validate(raw_deadline) if raw_deadline is not None else None
    stage_path = None
    if "post_handoff_stages" in ms_cfg:
        raw_stages = ms_cfg["post_handoff_stages"]
        if not isinstance(raw_stages, list) or not 1 <= len(raw_stages) <= 200:
            raise ValueError("post_handoff_stages must contain one to 200 sourced stages.")
        if install_test is not None:
            raise ValueError("Use either install_test_weeks or post_handoff_stages for completion.")
        stage_path = assess_stage_path([Stage.model_validate(raw) for raw in raw_stages])
        install_test = stage_path.weeks_after_handoff

    conditions: list[str] = []
    conds: list[OpenCondition] = []
    arrival_data = None
    alt_ready_best = alt_ready_cons = None

    # ---- the shared schedule engine: baseline ranking and the substitution scenario, best and conservative
    schedule_doc = ctx.docs.get("schedule")
    sched_src = schedule_doc.name if schedule_doc and isinstance(schedule_doc.data, dict) else "project facts: schedule"
    base_lines: list[PurchaseOrderLine] = []
    for it in items:
        if it.get("requires") is False:
            continue
        w = base_sub if it is sub else _num(it.get("arrival_week", it.get("baseline_arrival_week")))
        line_id = str(it.get("id") or it.get("name"))
        source = f"{sched_src}, item {line_id}"
        open_items = [OpenCondition.model_validate({**term, "source": term.get("source") or source})
                      for term in it.get("baseline_conditions") or []]
        base_lines.append(PurchaseOrderLine(line_id=line_id, baseline=ReadyDate(
            week=_ceil(w or 0), source=source, open_conditions=open_items)))
    sub_line_id = str(sub.get("id") or sub.get("name"))
    duration_source = "not provided; taken as 0 (only differences between scenarios are meaningful)"
    if stage_path is not None:
        duration_source = f"{sched_src}: post-handoff critical path"
    elif install_test is not None:
        duration_source = f"{sched_src}: milestone install_test_weeks"
    post = WeekFact(value=_ceil(install_test or 0), source=duration_source)
    baseline_week = max(line.baseline.week for line in base_lines)
    requested_weeks = _ceil(target) if target is not None else 0
    required_weeks = max(0, baseline_week - deadline.value) if deadline else 0
    target_weeks = max(requested_weeks, required_weeks)
    target_source = deadline.source if deadline and required_weeks > requested_weeks else "requested recovery target"
    explicit_zero_target = target is not None and target_weeks == 0
    tgt = WeekFact(value=target_weeks, source=target_source) if target_weeks else None

    def run_engine(week: int | None, lines_override: Optional[dict[str, ReadyDate]] = None):
        lines = []
        for ln in base_lines:
            prop = None
            if ln.line_id == sub_line_id and week is not None:
                prop = ReadyDate(week=week, source=lt_src, open_conditions=conds)
            elif lines_override and ln.line_id in lines_override:
                prop = lines_override[ln.line_id]
            lines.append(PurchaseOrderLine(line_id=ln.line_id, baseline=ln.baseline, proposed=prop))
        return assess_delivery_risk(lines, post, required_handoff_week=deadline, recovery_target_weeks=tgt)

    names = {str(it.get("id") or it.get("name")): str(it.get("name") or it.get("id")) for it in items}
    vendors = {str(it.get("id") or it.get("name")): it.get("vendor") for it in items}
    baseline_risk = run_engine(None)
    baseline_ms = float(baseline_risk.baseline.handoff_week)
    ranking = [
        {"line_id": r.line_id, "name": names.get(r.line_id, r.line_id), "ready_week": r.ready.week, "float_to_handoff_weeks": r.float_to_handoff_weeks,
         "margin_to_deadline_weeks": r.margin_to_deadline_weeks, "action": r.action, "owner": vendors.get(r.line_id)}
        for r in baseline_risk.baseline.lines_by_urgency
    ]

    if timing_hold is None:
        # ---- alternate arrival window, through the deterministic estimate_arrival
        order_wk = _num(sched.get("order_release_week"))
        appr = _num(sched.get("submittal_approval_weeks"))
        transit = _num(sched.get("transit_weeks"))
        quoted_includes_transit = bool((lt.detail or {}).get("includes_transit"))
        if quoted_includes_transit:
            transit = 0.0  # the quoted duration already runs to on-site arrival; do not add transit again
        alt_text = " ".join(page.text for page in ctx.docs["alternate"].pages) if "alternate" in ctx.docs else ""
        if transit is None and re.search(
            r"\bexw\b|\bex[- ]works?\b|\b(?:transport|freight|carriage)\s+(?:is\s+)?(?:excluded|not\s+included)\b",
            alt_text,
            re.I,
        ):
            timing_question = ("The alternate excludes transport and no transit duration is supplied. "
                               "Please state the transit time from the supplier's facility to the site, with its source.")
            vendor_q.append(timing_question)
            timing_hold = f"Cannot say how many weeks this swap recovers. {timing_question}"
        lt_min = float((lt.detail or {}).get("min", lt.value))
        lt_max = float((lt.detail or {}).get("max", lt.value))
        start = st.value if st.status == "documented" else None
        short: list[str] = []
        lt_src = _src(lt.evidence)
        pr = ProductionRange(minimum=_ceil(lt_min), maximum=_ceil(lt_max), source=lt_src)  # part weeks round up
        tw = WeekFact(value=_ceil(transit or 0), source="quoted on-site arrival already includes transit" if quoted_includes_transit else "schedule: transit_weeks" if transit is not None else "quoted delivery terms; no separate transit duration supplied")
        ow = WeekFact(value=_ceil(order_wk), source="schedule: order_release_week") if order_wk is not None else None
        obs_raw = (ctx.facts.get("arrival_observations") or (sched or {}).get("arrival_observations") or [])
        observations = [ComparableObservation(quoted_weeks=_ceil(o["quoted_weeks"]), actual_weeks=_ceil(o["actual_weeks"]), source=str(o["source"]), observation_id=o.get("observation_id")) for o in obs_raw if isinstance(o, dict) and o.get("quoted_weeks") and o.get("actual_weeks") is not None and o.get("source")]
        a_order = estimate_arrival(pr, tw, start="order", order_week=ow, comparable_observations=observations)
        approval_week = (WeekFact(value=_ceil(order_wk + appr), source="schedule: order release plus submittal approval")
                         if order_wk is not None and appr is not None else None)
        a_appr = estimate_arrival(pr, tw, approval_week=approval_week, comparable_observations=observations)
        if order_wk is None:
            missing.append("order release week")
            conditions.append("The order release week was not provided.")
        if start != "order" and appr is None:
            missing.append("submittal approval duration")
            conditions.append("The approval duration was not provided.")
        if start not in {"order", "approval"}:
            start = None
            vendor_q.append("Please state whether the quoted lead time counts from order placement or from approved drawings.")
        if ow is None or (start != "order" and approval_week is None):
            relative = a_order if start == "order" else a_appr
            anchor = {"approval": "drawing approval date", "order": "order release date"}.get(
                start, "lead-time start event and its calendar date")
            question = f"Confirm the {anchor} before estimating milestone recovery."
            vendor_q.append(question)
            arrival_data = relative.model_dump(mode="json")
            if start is None:
                arrival_data.update(start=None, weeks_after_approval=None, onsite_week_range=None,
                                    reference_onsite_week_range=None, status="needs_start_event", reason=question,
                                    confidence=0.0, confidence_basis="The event that starts the quoted duration is unconfirmed.")
            timing_hold = timing_question = question
        if timing_hold is None:
            if start == "order":
                arrival = a_order
                arr_best, arr_cons = arrival.onsite_week_range
            elif start == "approval":
                arrival = a_appr
                arr_best, arr_cons = arrival.onsite_week_range
            else:
                arrival = a_order
                arr_best = a_order.onsite_week_range[0]
                arr_cons = a_appr.onsite_week_range[1]
                conditions.append(f"the lead-time start condition is not stated; the best case counts from order release and the conservative case adds the {_g(appr)}-week submittal approval")
            arrival_data = arrival.model_dump(mode="json")
            if start is None:
                arrival_data.update(start=None, status="needs_start_event", weeks_after_approval=None,
                                    onsite_week_range=[arr_best, arr_cons], confidence=0.0,
                                    confidence_basis="Bounds across two possible anchors; the supplier has not confirmed which applies.",
                                    reason=conditions[-1])
                arrival_data["sources"].update(a_appr.sources)
            if arrival.reference is not None:
                ref_hi = (arrival.reference_onsite_week_range or (arr_best, arr_cons))[1]
                if ref_hi > arr_cons:
                    arr_cons = ref_hi
                conditions.append(f"comparable delivered orders ({arrival.reference.observations}) slipped between {arrival.reference.slip_ratio_min:g}x and {arrival.reference.slip_ratio_max:g}x of their quotes; the conservative window allows for that observed spread")
            elif arrival.reference_note:
                conditions.append(arrival.reference_note)
            if lt_max > lt_min:
                conditions.append(f"the quoted lead time is a range ({_g(round(lt_min, 1))}–{_g(round(lt_max, 1))} weeks)")

    active_route: Optional[dict[str, Any]] = None
    option_scenarios: dict[str, Scenario] = {}
    if timing_hold is not None:
        answer, headline = "needs_data", timing_hold
        base_conf = 0.0 if arrival_data is not None else 0.3
        milestone, costs, cost_note, reqs = None, [], "", []
        unresolved, open_findings = [], []
        max_rec = cons_rec = alt_ms_best = alt_ms_cons = None
        party = "Project specification owner" if spec_request else alternate_supplier
        next_call = {"party": party, "why": spec_request or timing_question or timing_hold}
    else:
        # ---- route and remediation
        blockers = [f for f in findings if f.label == "conclusive"]
        phys_blockers = [f for f in blockers if f.topic == "physical"]
        routes = [r for r in (sched.get("alternate_routes") or []) if _num(r.get("ready_week")) is not None]

        def route_for(f: Finding) -> Optional[float]:
            ready = [float(r["ready_week"]) for r in routes if f.topic == "physical" and (not r.get("resolves") or f.key in r["resolves"])]
            return min(ready) if ready else None

        route_ready = max((route_for(f) or 0.0 for f in phys_blockers if route_for(f) is not None), default=None)
        active_route = next((r for f in phys_blockers if route_ready is not None and route_for(f) == route_ready
                             for r in routes if (not r.get("resolves") or f.key in r["resolves"])
                             and float(r["ready_week"]) == route_ready), None)
        rem_weeks = 0.0
        costs: list[CostItem] = []
        for r in sched.get("remediation") or []:
            w = _num(r.get("weeks"))
            if w and r.get("affects") in (None, "substituted_item", sub.get("id")):
                rem_weeks += w
            c = r.get("cost")
            amount = _num(c.get("amount")) if isinstance(c, dict) else None
            if amount is not None and math.isfinite(amount) and amount >= 0 and c.get("source"):
                costs.append(CostItem(item=str(r.get("description", "remediation")), amount=amount,
                                      currency=str(c.get("currency", "")), source=str(c["source"])))
        unresolved = [f for f in blockers if not (f.topic == "physical" and route_for(f) is not None)]
        open_findings = [f for f in findings
                         if f.label not in {"conclusive", "cleared"} and f.key not in verification_keys]
        alt_ready_best = _ceil(max(arr_best, route_ready or 0.0) + rem_weeks)
        alt_ready_cons = _ceil(max(arr_cons, route_ready or 0.0) + rem_weeks)
        if route_ready is not None:
            conditions.append(f"the documented alternative route is ready in week {_g(route_ready)}")
        if rem_weeks:
            conditions.append(f"documented remediation adds {_g(rem_weeks)} week(s)")
        if unresolved:
            titles = "; ".join(f.title for f in unresolved)
            conditions.insert(0, f"unresolved: {titles}")
            short.append("the delivery route is resolved in time" if any(f.topic == "physical" for f in unresolved) else "the conclusive deviation is resolved")
        conditions.append("installation and testing durations are unchanged")
        short.append("installation and testing durations are unchanged")

        conds = [OpenCondition(description=f.title, source=_src(f.supplier_evidence or f.requirement_evidence) or f.key) for f in (unresolved + open_findings)]
        if start is None:
            conds.append(OpenCondition(description="Confirm whether the quote starts at order release or drawing approval", source=lt_src))

        if active_route is not None and rem_weeks:
            conds.append(OpenCondition(description="Confirm the alternative rigging route and remediation dates",
                                       source=str(active_route.get("source") or "project schedule: alternative route")))
        eng_best = run_engine(alt_ready_best)
        eng_cons = run_engine(alt_ready_cons)
        option_scenarios["substitute"] = eng_cons.proposed
        alt_ms_best = float(eng_best.proposed.handoff_week)
        alt_ms_cons = float(eng_cons.proposed.handoff_week)
        max_rec = float(eng_best.potential_recovery_weeks)
        cons_rec = float(eng_cons.potential_recovery_weeks)
        base_sub = float(next(l.baseline.week for l in base_lines if l.line_id == sub_line_id))
        ships_earlier = float(base_sub - _ceil(arr_best))
        others = [(names[l.line_id], float(l.baseline.week), vendors[l.line_id]) for l in base_lines if l.line_id != sub_line_id]
        max_other = max((w for _, w, _ in others), default=None)
        ctrl_base_ids = eng_best.baseline.controlling_line_ids
        ctrl_base = " and ".join(names[i] if i != sub_line_id else sub_name for i in ctrl_base_ids) or sub_name
        ctrl_alt_item = max(others, key=lambda o: o[1]) if others else None
        alt_ctrl_ids = eng_best.proposed.controlling_line_ids
        ctrl_alt = sub_name if (ctrl_alt_item is None or sub_line_id in alt_ctrl_ids and alt_ready_best >= ctrl_alt_item[1]) else ctrl_alt_item[0]
        milestone = MilestoneResult(
            name=ms_name, baseline_week=baseline_ms, alternate_week_best=alt_ms_best, alternate_week_conservative=alt_ms_cons,
            max_recoverable_weeks=max_rec, conservative_recoverable_weeks=cons_rec, weeks_earlier_alternate_ships=ships_earlier,
            controlling_item_baseline=ctrl_base, controlling_item_alternate=ctrl_alt, install_test_weeks=install_test,
        )
        if ships_earlier > 0:
            ships_txt = f"The alternate ships {_g(ships_earlier)} weeks earlier"
        elif ships_earlier == 0:
            ships_txt = "The alternate ships in the same week"
        else:
            ships_txt = f"The alternate ships {_g(-ships_earlier)} weeks later"
        assump = ", ".join(short[:-1]) + (" and " if len(short) > 1 else "") + short[-1] if short else ""
        rec_txt = (f"the most this swap can recover is {_g(max_rec)} weeks" if max_rec >= 0
                   else f"this swap would make the milestone {_g(-max_rec)} weeks later")
        potential = ""
        if unresolved and any(f.topic == "physical" for f in unresolved):
            phr = " and ".join(_blocker_phrase(f) for f in unresolved if f.topic == "physical")
            potential = f" With {phr} and no dated alternative, {_g(max_rec)} weeks is potential recovery, not a promised saving."
        cost_note = ""
        if phys_blockers and not costs:
            cost_note = "Cost of resolving the blocked constraint is unknown: no quote or documented estimate was provided. Request a quote."
        elif costs:
            cost_note = "Costs shown are only those backed by the quote or documented estimate cited."

        swap_target = float(tgt.value) if tgt and required_weeks > requested_weeks else target
        reqs: list[Requirement] = []
        answer: str
        headline: str
        if swap_target is None:
            ctrl_txt = f" {ctrl_alt} (week {_g(ctrl_alt_item[1])}) controls the {ms_name.lower()} milestone." if (ctrl_alt_item and ctrl_alt != sub_name) else ""
            answer = "no_target"
            headline = (f"Against the week-{_g(baseline_ms)} baseline, {rec_txt}, assuming {assump}.{ctrl_txt}{potential} "
                        "Set a recovery target to get a yes or no.")
        elif explicit_zero_target:
            answer = "yes"
            headline = (f"Keep the existing orders. A zero-week recovery target needs no acceleration; the current plan is the "
                        f"week-{_g(baseline_ms)} baseline.{potential}")
        else:
            needed = baseline_ms - swap_target
            alt_ok = alt_ready_best <= needed + 1e-9 and needed >= 0
            for name, w, vendor in others:
                if needed >= 0 and w > needed + 1e-9:
                    reqs.append(Requirement(item=name, currently_week=w, must_be_ready_by_week=round(needed, 2), owner=vendor))
            if alt_ok and not reqs:
                cons_miss = alt_ready_cons > needed + 1e-9
                if unresolved or cons_miss or open_findings or start is None:
                    answer = "only_if"
                    need = list(short[:-1])
                    if start is None:
                        need.append("the supplier confirms the lead-time start event")
                    if cons_miss:
                        need.append("the vendor delivers at the low end of its quoted lead-time range")
                    if open_findings:
                        need.append("the open items are resolved without adding time (" + "; ".join(f.title for f in open_findings) + ")")
                        conditions.append("open items still to resolve: " + "; ".join(f.title for f in open_findings))
                    need_txt = " and ".join(need) if need else "the stated conditions hold"
                    headline = f"Only if {need_txt}. {rec_txt[0].upper() + rec_txt[1:]}, against a {_g(swap_target)}-week target.{potential}"
                else:
                    answer = "yes"
                    headline = (f"Yes. {ships_txt} and the {ms_name.lower()} milestone can move {_g(max_rec)} weeks earlier, "
                                f"meeting the {_g(swap_target)}-week target, assuming {assump}.")
            elif alt_ok and reqs:
                answer = "no_not_alone"
                req_txt = " and ".join(f"{r.item} must also be ready by week {_g(r.must_be_ready_by_week)}" for r in reqs)
                headline = (f"No, not from the {sub_name} swap alone. {ships_txt}, but {ctrl_alt} is still due in week {_g(ctrl_alt_item[1]) if ctrl_alt_item else _g(alt_ready_best)}. "
                            f"Against the week-{_g(baseline_ms)} baseline, {rec_txt}, assuming {assump}. "
                            f"To recover {_g(swap_target)} weeks, {req_txt}.{potential}")
            elif needed < 0:
                answer = "no"
                headline = f"No. A {_g(swap_target)}-week recovery is longer than the whole baseline (week {_g(baseline_ms)}), so it cannot be reached by any substitution."
            else:
                answer = "no"
                headline = (f"No. Even in the best case the alternate is ready in week {_g(alt_ready_best)}; a {_g(swap_target)}-week recovery needs it by week {_g(needed)}.{potential}")

        next_call: Optional[dict[str, str]] = None
        if reqs:
            r = reqs[0]
            next_call = {"party": r.owner or r.item, "why": f"{r.item} must be ready by week {_g(r.must_be_ready_by_week)} to reach the {_g(swap_target or 0)}-week target"}
        elif unresolved:
            next_call = {"party": alternate_supplier, "why": unresolved[0].follow_up.question or unresolved[0].title}
        elif eng_q:
            next_call = {"party": "Engineer of record", "why": "open electrical review questions (see engineer questions)"}

    # ---- recovery options compared at the same milestone: substitute, priced expedites, and the combination
    def meets(res) -> Optional[bool]:
        st = res.recovery_target_status
        return None if st is None else (True if st in {"met_on_stated_dates", "conditional_on_open_items"} else False if st == "not_met" else None)

    unsupported_credits: dict[str, list[QuotePrice]] = {}
    credit_review = "Confirm the plan's gross charges and document the negative amount as a separate credit."

    def priced_part(part: Any, option_id: str) -> QuotePrice | None:
        if not isinstance(part, dict):
            return None
        amount = _num(part.get("amount"))
        currency, source = part.get("currency"), part.get("source")
        if amount is None or not math.isfinite(amount) or not isinstance(currency, str) or not isinstance(source, str):
            return None
        if not re.fullmatch(r"[A-Za-z]{3}", currency.strip()) or not source.strip():
            return None
        quote: QuotePrice = {"amount": amount, "currency": currency.strip().upper(), "source": source.strip()}
        if amount < 0:
            # No reviewed policy here models credits or rebate conditions.
            # Keep the declaration visible without turning it into a ranked price.
            unsupported_credits.setdefault(option_id, []).append(quote)
            return None
        return quote

    def cost_of(parts: list[QuotePrice | None], quote_ids: list[str]) -> dict:
        known = [p for p in parts if p is not None]
        total = None
        if known and len(known) == len(parts) and len({p['currency'] for p in known}) == 1:
            amount = float(sum(Decimal(str(p["amount"])) for p in known))
            if not math.isfinite(amount):
                raise ValueError("Incremental plan cost is out of range.")
            total = {"amount": amount, "currency": known[0]['currency'],
                     "sources": [p['source'] for p in known]}
        note = "Sum of documented quotes." if total else "Total unknown; request a quote on a common currency basis. No price is assumed."
        if known and total is None:
            note += " Known: " + "; ".join(f"{p['amount']:,.2f} {p['currency']} ({p['source']})" for p in known) + "."
        credits = [credit for quote_id in quote_ids for credit in unsupported_credits.get(quote_id, [])]
        if credits:
            note += " Review separately, not applied: " + "; ".join(
                f"{quote['amount']} {quote['currency']} ({quote['source']})" for quote in credits
            ) + ". " + credit_review
        return {"incremental_cost": total, "known_cost_components": known, "cost_note": note}

    required = sched.get("scope_requirements", {})
    if not isinstance(required, dict):
        raise ValueError("scope_requirements must map PO line IDs to required scope items.")
    scope_reviews: dict[str, LeveledScope] = {}

    def scoped_price(quote_id: str, line: str, price: QuotePrice | None, scope: Any) -> QuotePrice | None:
        if line not in required:
            if scope is not None:
                raise ValueError(f"Define scope_requirements for PO line {line!r} before supplying its offered scope.")
            return price
        request = ScopeRequest(requirements=required[line], offers=[] if scope is None else scope, base_price=price)
        review = level_recovery_quote(request.requirements, request.offers, request.base_price)
        scope_reviews[quote_id] = review
        if review.incremental_cost is None or review.currency is None:
            return None
        return {"amount": review.incremental_cost, "currency": review.currency, "source": " + ".join(review.price_sources)}

    def scope_conditions(quote_id: str) -> list[OpenCondition]:
        review = scope_reviews.get(quote_id)
        if not review:
            return []
        conditions = [
            OpenCondition(description=f"{row.requirement.item}: {row.issue}",
                          source=row.offer.source if row.offer else row.requirement.source)
            for row in review.findings if row.issue
        ]
        conditions.extend(OpenCondition(description=unmatched_scope_issue(offer), source=offer.source)
                          for offer in review.unmatched_offers)
        return conditions

    def attach_scope(option: dict, quote_ids: list[str]) -> None:
        checks = [{"quote_id": qid, **scope_reviews[qid].model_dump(mode="json", exclude={"meta"})}
                  for qid in quote_ids if qid in scope_reviews]
        if checks:
            option["scope_reviews"] = checks

    raw_sub_cost = sched.get("substitution_cost")
    if raw_sub_cost is None:
        quote_docs = [d for role, d in ctx.docs.items() if role in {"alternate", "quote", "quotes"}]
        cited_sub_cost = extract_substitution_quote_cost(quote_docs or list(ctx.docs.values()))
        if cited_sub_cost is not None:
            raw_sub_cost = cited_sub_cost.to_quote_price()
    sub_parts = [scoped_price("substitute", sub_line_id, priced_part(raw_sub_cost, "substitute"),
                              sched.get("substitution_scope"))]
    sub_parts.extend(priced_part(r.get("cost"), "substitute") for r in sched.get("remediation") or [])
    if unresolved and not sched.get("remediation"):
        sub_parts.append(None)  # The cost of addressing an uncovered blocker is unknown.

    sub_scope_open = scope_conditions("substitute")
    sub_conditions = [c.description for c in conds + sub_scope_open]
    if unsupported_credits.get("substitute"):
        sub_conditions.append(credit_review)
    followup_finding = next((f for f in unresolved + open_findings if f.follow_up.question), None)
    sub_next = followup_finding.follow_up.question if followup_finding else None
    sub_party = ("Engineer of record" if followup_finding and followup_finding.follow_up.kind == "engineer"
                 else alternate_supplier)
    if active_route is not None:
        route_desc = str(active_route.get("description") or "the documented alternative route")
        route_source = str(active_route.get("source") or "the supplied route record")
        route_week = _ceil(float(active_route["ready_week"]) + rem_weeks)
        sub_next = f"Please confirm {route_desc} and documented remediation can be completed by week {route_week} ({route_source})."
        sub_party = _route_supplier(active_route)
    option_follow_ups: dict[str, dict[str, str]] = {}
    if timing_hold:
        sub_conditions.append(timing_hold)
        sub_next = timing_question
        sub_party = alternate_supplier
    if sub_next:
        option_follow_ups["substitute"] = {"party": sub_party, "why": sub_next}
    elif sub_scope_open:
        sub_next = f"{sub_scope_open[0].description} ({sub_scope_open[0].source})"
        option_follow_ups["substitute"] = {"party": alternate_supplier, "why": sub_next}
    options: list[dict[str, Any]] = [{
        "id": "substitute", "type": "substitute", "description": f"Take the alternate {sub_name}", "line": sub_line_id,
        "ready_week": alt_ready_best, "recovery_weeks_best": max_rec, "recovery_weeks_conservative": cons_rec,
        "handoff_week_best": alt_ms_best, "handoff_week_conservative": alt_ms_cons,
        "controlling_lines_conservative": eng_cons.proposed.controlling_line_ids if timing_hold is None else [],
        "target_status": eng_best.recovery_target_status if timing_hold is None else "needs_data",
        "meets_target": meets(eng_best) if timing_hold is None else None, "conditions": sub_conditions,
        **cost_of(sub_parts, ["substitute"]),
        "owner": alternate_supplier, "next_action": sub_next,
    }]
    attach_scope(options[0], ["substitute"])
    baseline = {line.line_id: line.baseline.week for line in base_lines}
    expedites: list[ExpediteQuote] = []
    cost_ranges: dict[str, CostRangeInput] = {}
    ids = {"substitute", "substitute+expedite", "keep"}
    as_of_raw = ctx.facts.get("decision_as_of", sched.get("decision_as_of"))
    as_of = _calendar_date(as_of_raw, "decision_as_of") if as_of_raw is not None else None
    for raw in sched.get("options") or []:
        if not isinstance(raw, dict) or raw.get("type") != "expedite" or str(raw.get("line")) not in baseline:
            continue
        line_id = str(raw["line"])
        option_id = str(raw.get("id") or f"expedite-{line_id}")
        if option_id in ids or option_id.startswith(("combined:", "expedites:")):
            raise ValueError(f"Each expedite quote needs a unique option ID. Check {option_id!r}.")
        ids.add(option_id)
        low = _num(raw.get("new_week"))
        high = _num(raw.get("new_week_conservative", low))
        if low is None or high is None or not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high):
            raise ValueError(f"Expedite quote {option_id!r} needs a valid readiness week or date range.")
        source = str(raw.get("source") or f"{sched_src}, option {option_id}")
        terms = raw.get("conditions", [])
        open_items = []
        if not isinstance(terms, list):
            terms = [terms]
        for term in terms:
            description = term.get("description") if isinstance(term, dict) else term
            term_source = term.get("source") if isinstance(term, dict) else None
            open_items.append(OpenCondition(
                description=description.strip() if isinstance(description, str) and description.strip() else "Verify the quote condition",
                source=str(term_source or source),
            ))
        price = scoped_price(option_id, line_id, priced_part(raw.get("premium"), option_id), raw.get("scope"))
        if unsupported_credits.get(option_id):
            open_items.append(OpenCondition(description=credit_review, source=unsupported_credits[option_id][0]["source"]))
        open_items += scope_conditions(option_id)
        validity: QuoteValidity | None = None
        if raw.get("valid_until") is not None:
            until = _calendar_date(raw["valid_until"], f"Expedite quote {option_id!r} valid_until")
            validity_source = str(raw.get("validity_source") or source)
            status = "needs_as_of" if as_of is None else "expired" if as_of > until else "current"
            validity = {"valid_until": until.isoformat(), "decision_as_of": as_of.isoformat() if as_of else None,
                        "source": validity_source, "status": status}
            if status == "needs_as_of":
                open_items.append(OpenCondition(description=f"Confirm quote validity as of the decision date (valid through {until})",
                                                source=validity_source))
        if raw.get("cost_range") is not None:
            explicit_source = raw.get("source")
            quote_source = explicit_source.strip() if isinstance(explicit_source, str) else None
            cost_ranges[option_id] = CostRangeInput(
                raw=raw["cost_range"],
                quote_source=quote_source,
                blocked=(price is not None or raw.get("premium") is not None or line_id in required
                         or bool(open_items) or validity is None or validity["status"] != "current"
                         or validity["source"].strip() != quote_source),
            )
        expedites.append(ExpediteQuote(
            id=option_id, line=line_id, description=str(raw.get("description") or f"Expedite {names[line_id]}"),
            best=ReadyDate(week=_ceil(low), source=source, open_conditions=open_items),
            conservative=ReadyDate(week=_ceil(high), source=source, open_conditions=open_items),
            price=price,
            validity=validity,
        ))

    def append_plan(bundle: tuple[ExpediteQuote, ...], substitute: bool, option_id: str, description: str) -> None:
        best_dates = {q.line: q.best for q in bundle}
        conservative_dates = {q.line: q.conservative for q in bundle}
        eb = run_engine(alt_ready_best if substitute else None, best_dates)
        ec = run_engine(alt_ready_cons if substitute else None, conservative_dates)
        option_scenarios[option_id] = ec.proposed
        quote_ids = (["substitute"] if substitute else []) + [q.id for q in bundle]
        pricing = cost_of((sub_parts if substitute else []) + [q.price for q in bundle], quote_ids)
        first = min(bundle, key=lambda q: (not q.best.open_conditions, -q.conservative.week, q.id))
        owner = vendors.get(first.line) or names[first.line]
        ready_range = str(first.best.week) if first.best.week == first.conservative.week else f"{first.best.week} to {first.conservative.week}"
        next_action = f"Confirm {names[first.line]} on site in week {ready_range} ({first.best.source})"
        if first.best.open_conditions:
            next_action += ". Resolve " + "; ".join(f"{c.description} ({c.source})" for c in first.best.open_conditions)
        if first.price is None:
            next_action += ". Request the expedite premium"
        if not (substitute and sub_conditions):
            option_follow_ups[option_id] = {"party": owner, "why": next_action}
        elif "substitute" in option_follow_ups:
            option_follow_ups[option_id] = option_follow_ups["substitute"]
        conditions = (sub_conditions if substitute else []) + [c.description for q in bundle for c in q.best.open_conditions]
        options.append({
            "id": option_id, "type": "combined" if substitute else "expedite", "description": description,
            "line": sub_line_id if substitute else first.line, "ready_week": alt_ready_best if substitute else first.best.week,
            "quote_ids": [q.id for q in bundle],
            "quote_dates": [{"id": q.id, "line_id": q.line, "best": q.best.model_dump(),
                             "conservative": q.conservative.model_dump()} for q in bundle],
            "handoff_week_best": eb.proposed.handoff_week, "handoff_week_conservative": ec.proposed.handoff_week,
            "controlling_lines_conservative": ec.proposed.controlling_line_ids,
            "recovery_weeks_best": float(eb.potential_recovery_weeks), "recovery_weeks_conservative": float(ec.potential_recovery_weeks),
            "target_status": eb.recovery_target_status, "meets_target": meets(eb), "conditions": conditions,
            **pricing, "owner": "several parties" if substitute or len(bundle) > 1 else owner,
            "next_action": sub_next if substitute and sub_conditions else next_action,
        })
        attach_scope(options[-1], quote_ids)

    for quote in expedites:
        append_plan((quote,), False, quote.id, quote.description)
    intake_evidence = {raw["id"]: raw["intake_evidence"] for raw in sched.get("options") or []
                       if isinstance(raw, dict) and "id" in raw and "intake_evidence" in raw}
    validity_by_id = {q.id: q.validity for q in expedites if q.validity}
    expired = {q.id: q for q in expedites if q.validity and q.validity["status"] == "expired"}
    live = [q for q in expedites if q.id not in expired]
    cutoff = baseline_ms - tgt.value if tgt else None
    remaining = {line: week for line, week in baseline.items() if line != sub_line_id}
    compatible = [quote for quote in live if quote.line != sub_line_id]
    for use_sub, plans in (
        (False, plan_quote_sets(baseline, live, cutoff)),
        (True, plan_quote_sets(remaining, compatible, cutoff, fixed_ready=(alt_ready_best, alt_ready_cons), base_prices=sub_parts)
         if alt_ready_best is not None and alt_ready_cons is not None else []),
    ):
        for bundle in plans:
            if not use_sub and len(bundle) == 1:
                continue  # Shown above with its original quote ID.
            digest = hashlib.sha256(json.dumps([q.id for q in bundle]).encode()).hexdigest()[:12]
            option_id = f"combined:{digest}" if use_sub else f"expedites:{digest}"
            if use_sub and len(compatible) == 1:
                option_id = "substitute+expedite"  # Preserve the existing one-quote contract.
            prefix = f"Take the alternate {sub_name} and expedite " if use_sub else "Expedite "
            multiple = len({q.line for q in expedites}) < len(expedites)
            scope = ", ".join(f"{names[q.line]} ({q.id})" if multiple else names[q.line] for q in bundle)
            append_plan(bundle, use_sub, option_id, prefix + scope)
    # A conclusive physical blocker with no cited alternative route leaves the substitution undeliverable:
    # its modeled weeks are potential recovery only and are not credited.
    route_holds = [f"{f.title} ({f.formula})" if f.formula else f.title
                   for f in (unresolved if timing_hold is None else []) if f.topic == "physical"]
    for option in options:
        validity = [validity_by_id[qid] for qid in option.get("quote_ids", []) if qid in validity_by_id]
        if validity:
            option["quote_validity"] = validity
        citations = {qid: intake_evidence[qid] for qid in option.get("quote_ids", []) if qid in intake_evidence}
        if citations:
            option["quote_intake_evidence"] = citations
        if option["id"] in expired:
            term = validity_by_id[option["id"]]
            option["target_status"] = "quote_expired"
            option["eligible_for_recommendation"] = False
            option["next_action"] = f"Request a refreshed quote. This offer expired after {term['valid_until']} ({term['source']})."
            continue
        if option["type"] == "substitute" and timing_hold is not None:
            option["eligible_for_recommendation"] = False
            option["conditions"].extend(compliance_holds)
        elif option["type"] in {"substitute", "combined"} and route_holds:
            option["conditions"].extend(route_holds)
            option["next_action"] = "Hold substitution: " + "; ".join(route_holds)
            option["eligible_for_recommendation"] = False
            option["meets_target"] = False
            option["target_status"] = "route_blocked"
            option["recovery_weeks_credited"] = 0.0
        elif option["type"] in {"substitute", "combined"} and compliance_holds:
            option["conditions"].extend(compliance_holds)
            option["next_action"] = "Hold substitution: " + "; ".join(compliance_holds)
            option["eligible_for_recommendation"] = False
        else:
            option["eligible_for_recommendation"] = True
        if tgt is not None and option["meets_target"]:
            if not option["eligible_for_recommendation"]:
                option["target_status"] = "compliance_hold"
            elif option["recovery_weeks_conservative"] < tgt.value:
                option["target_status"] = "best_case_only"
    delay_key = "delay_cost_per_week"
    native_term = schedule_doc.data.get(delay_key) if schedule_doc and isinstance(schedule_doc.data, dict) else None
    caller_schedule = ctx.facts.get("schedule")
    delay_conflict = native_term is not None and (
        (delay_key in ctx.facts and ctx.facts[delay_key] != native_term)
        or (isinstance(caller_schedule, dict) and delay_key in caller_schedule
            and caller_schedule[delay_key] != native_term)
    )
    delay_hold = None
    dated_options = [o for o in options if o["id"] not in expired and o["recovery_weeks_best"] is not None]
    if delay_conflict and schedule_doc is not None:
        revision = f", revision {schedule_doc.effective_revision}" if schedule_doc.effective_revision else ""
        delay_hold = (
            f"The delay terms in uploaded {schedule_doc.name}{revision} and caller-supplied project facts differ. "
            "Confirm the controlling terms before relying on delay exposure or committing recovery spend."
        )
        for option in dated_options:
            option["delay_exposure"] = {"status": "needs_data", "reason": delay_hold}
    else:
        term = native_term if native_term is not None else ctx.facts.get(delay_key, sched.get(delay_key))
        add_delay_exposure(dated_options, term, ms_cfg.get("name"), baseline_risk.baseline.milestone_week,
                           install_test is not None and install_test >= 0, cost_ranges=cost_ranges)
    viable = [o for o in options if o["meets_target"] and o["eligible_for_recommendation"]]
    recommendation: Optional[str] = None
    recommended_plan_id: Optional[str] = None
    buyer_action = "ask"
    refresh_quote = False
    open_line = next((line for line in baseline_risk.baseline.lines_by_urgency if line.ready.open_conditions), None)

    def add_keep_option(status: str = "within_deadline") -> None:
        controllers = baseline_risk.baseline.controlling_line_ids
        options.append({
            "id": "keep", "type": "keep", "description": "Keep the existing orders",
            "recovery_weeks_best": 0, "recovery_weeks_conservative": 0,
            "handoff_week_best": baseline_week, "handoff_week_conservative": baseline_week,
            "controlling_lines_conservative": controllers, "conditions": [], "target_status": status,
            "meets_target": target is None or target == 0, "eligible_for_recommendation": True, "incremental_cost": None,
            "cost_note": "No new recovery premium.",
        })

    if open_line is not None and (tgt is not None or deadline is not None):
        term = open_line.ready.open_conditions[0]
        recommendation = f"Confirm the existing-order condition before relying on the handoff date: {term.description} ({term.source})."
        next_call = {"party": vendors.get(open_line.line_id) or names[open_line.line_id], "why": recommendation}
    elif explicit_zero_target:
        recommendation = ("Keep the existing orders. A zero-week recovery target needs no acceleration; "
                          f"the current plan is the week-{_g(baseline_ms)} baseline.")
        add_keep_option("within_target")
        recommended_plan_id, buyer_action, next_call = "keep", "keep", None
    elif tgt is None:
        if deadline and baseline_week < deadline.value:
            controllers = baseline_risk.baseline.controlling_line_ids
            slack = deadline.value - baseline_week
            recommendation = (f"Keep the existing orders. Week {baseline_week} leaves {slack} week(s) of handoff slack "
                              f"against week {deadline.value} ({deadline.source}). No recovery premium is needed on these dates.")
            add_keep_option()
            recommended_plan_id, buyer_action, next_call = "keep", "keep", None
        elif deadline:
            controller = baseline_risk.baseline.controlling_line_ids[0]
            recommendation = f"The existing orders have zero float to the week-{deadline.value} handoff. Confirm the controlling readiness date."
            next_call = {"party": vendors.get(controller) or names[controller], "why": recommendation}
        else:
            recommendation = "Set a recovery target to compare the options against it."
    elif viable:
        best, comparison = _select_recovery_option(viable, tgt.value)
        if best is None:
            recommendation = ("Request complete quotes on a common currency basis before choosing between "
                              f"{comparison}. Each option meets the target on conservative dates with no open conditions.")
            next_call = {"party": "Procurement team", "why": recommendation}
        else:
            recommendation, buyer_action = _recommend_recovery_option(best, tgt.value if required_weeks > requested_weeks else target or tgt.value, comparison)
            recommended_plan_id = best["id"]
            if best["id"] in option_follow_ups:
                next_call = option_follow_ups[best["id"]]
            elif best["type"] == "substitute" and buyer_action == "switch":
                why = "Confirm the order, price and exact configuration before release."
                if verification_findings:
                    why += " Verify: " + "; ".join(_uniq(f.title for f in verification_findings)) + "."
                next_call = {"party": alternate_supplier, "why": why}
    elif compliance_holds and timing_hold is None:
        recommendation = "Hold the substitution pending compliance review: " + "; ".join(compliance_holds) + "."
        if spec_request:
            next_call = {"party": "Project specification owner", "why": spec_request}
        else:
            next_call = {"party": alternate_supplier, "why": compliance_holds[0]}
    else:
        recommendation = ("Request the missing alternate timing evidence. No current existing-order expedite reaches the target."
                          if timing_hold else "No option on the table reaches the target.")
        eligible = [o for o in options if o["eligible_for_recommendation"]]
        if eligible:
            closest = max(eligible, key=lambda o: o["recovery_weeks_best"])
            recommendation += f" Closest: {closest['description']} at {_g(closest['recovery_weeks_best'])} weeks."
        expired_help = [o for o in options if o["id"] in expired
                        and baseline[expired[o["id"]].line] > cutoff >= expired[o["id"]].best.week]
        if expired_help:
            refresh_quote = True
            refresh = expired_help[0]
            next_call = {"party": refresh["owner"], "why": refresh["next_action"]}
            recommendation += " A quote on a line that needs to move has expired. Ask the supplier for refreshed terms."

    selected = next((o for o in viable if o["id"] == recommended_plan_id), None)
    firm = [o for o in viable if not o["conditions"] and o["recovery_weeks_conservative"] >= target_weeks]
    best_nets = [(o.get("delay_exposure", {}).get("best") or {}).get("net_benefit") for o in firm]
    if (selected in firm and open_line is None and (deadline is None or baseline_week <= deadline.value)
            and best_nets and all(net is not None and net < 0 for net in best_nets)):
        recommendation = ("Keep the existing orders at the quoted terms. Every firm recovery option costs more "
                          "than the modeled delay exposure it avoids, even on its best dates. Revisit the purchase "
                          "if the premium drops or another documented benefit justifies it.")
        add_keep_option("commercial_hold")
        recommended_plan_id, buyer_action, next_call = "keep", "keep", None
    elif (buyer_action in {"ask", "switch"} and open_line is None and deadline is not None and baseline_week < deadline.value
            and (selected is None or selected["conditions"] or selected["incremental_cost"] is None
                 or selected["recovery_weeks_conservative"] < target_weeks
                 or ((selected.get("delay_exposure", {}).get("conservative") or {}).get("net_benefit") or 0) < 0)):
        slack = deadline.value - baseline_week
        recommendation = (f"Keep the existing orders for the required handoff. They have {slack} weeks of slack "
                          f"against week {deadline.value} ({deadline.source}). Any additional recovery is discretionary "
                          "until the proposed plan's dates, conditions and price support spending.")
        add_keep_option()
        recommended_plan_id, buyer_action, next_call = "keep", "keep", None

    if deadline and required_weeks > requested_weeks:
        recommendation += f" Week {deadline.value} is the supplied handoff deadline ({deadline.source})."
    if compliance_holds:
        conditions.extend(compliance_holds)
        if buyer_action != "keep" and not viable and open_line is None and spec_request:
            next_call = {"party": "Project specification owner", "why": spec_request}
        elif buyer_action != "keep" and not viable and next_call is None:
            next_call = {"party": alternate_supplier, "why": compliance_holds[0]}
        if answer == "yes":
            answer = "only_if"
            headline = f"The dates could recover {_g(max_rec)} weeks, but the substitute cannot be recommended as offered."
        headline += " Compliance hold: " + "; ".join(compliance_holds) + "."

    substitute_headline = headline
    if compliance_holds and not timing_hold:
        option_follow_ups["substitute"] = {
            "party": "Project specification owner" if spec_request else alternate_supplier,
            "why": spec_request or compliance_holds[0],
        }
    baseline_dates = {line.line_id: line.baseline for line in base_lines}
    baseline_option = {
        "id": "keep", "description": "Existing orders", "handoff_week_best": baseline_week,
        "handoff_week_conservative": baseline_week, "recovery_weeks_best": 0, "recovery_weeks_conservative": 0,
        "conditions": [c.description for ready in baseline_dates.values() for c in ready.open_conditions],
    }
    target_cutoff = baseline_week - requested_weeks if target is not None else None
    best_option = selected or _schedule_candidate(options, target_weeks)
    if best_option is None and (explicit_zero_target or (tgt is None and deadline is not None)):
        best_option = baseline_option

    def assess(option: dict, scenario: Scenario | None, *, baseline_view: bool = False) -> PlanAssessment:
        return _assess_plan(option, scenario, baseline_dates, names, vendors, deadline, target, target_cutoff,
                            sub_line_id, options[0]["conditions"], option_follow_ups, baseline_view=baseline_view)

    baseline_plan = assess(baseline_option, baseline_risk.baseline, baseline_view=True)
    substitute_plan = assess(options[0], option_scenarios.get("substitute"))
    best_schedule_plan = None
    if best_option is not None:
        scenario = baseline_risk.baseline if best_option is baseline_option else option_scenarios.get(best_option["id"])
        best_schedule_plan = assess(best_option, scenario)
        held = not best_option.get("eligible_for_recommendation", True)  # reported for schedule only
        if best_option is not baseline_option and not held:
            headline = _schedule_headline(best_schedule_plan, best_option)
        if held:
            pass  # the compliance hold keeps its own headline and next call
        elif buyer_action == "ask" and recommended_plan_id != "keep" and open_line is None:
            # Resolve open substitution evidence before pricing that path.
            if (selected is not None and selected["incremental_cost"] is None
                    and (selected["type"] == "expedite" or not sub_conditions)):
                quote_ids = selected.get("quote_ids", ())
                unpriced = min((q for q in live if q.id in quote_ids and q.price is None),
                               key=lambda q: q.id, default=None)
                if unpriced is not None:
                    item = names[unpriced.line]
                    next_call = {
                        "party": vendors.get(unpriced.line) or item,
                        "why": f"Request a complete quote for {item}, including the expedite premium and currency ({unpriced.best.source}).",
                    }
                elif selected["type"] in {"substitute", "combined"} and sub_parts[0] is None:
                    next_call = {
                        "party": alternate_supplier,
                        "why": f"Request a complete priced quote for the alternate {sub_name}, including currency and required delivered scope.",
                    }
                else:
                    next_call = {"party": "Procurement team", "why": selected["cost_note"]}
            elif best_schedule_plan.next_call and (next_call is None or next_call["party"] != "Procurement team"):
                if not refresh_quote:
                    next_call = best_schedule_plan.next_call
                if selected and not selected["conditions"]:
                    net = (selected.get("delay_exposure", {}).get("conservative") or {}).get("net_benefit")
                    if net is not None and net < 0:
                        next_call = {"party": next_call["party"], "why": "Request a lower premium or establish another documented benefit before spending."}
    else:
        if target is None and deadline is None:
            headline = f"Existing orders model a handoff in week {baseline_week}. Supply a recovery target or a hard handoff deadline."
        elif substitute_plan.handoff_week_best is None:
            headline = f"Existing orders model a handoff in week {baseline_week}. Available offers do not establish a dated recovery plan."
        else:
            headline = f"Existing orders model a handoff in week {baseline_week}. No documented option reaches the schedule target."
        slack = baseline_plan.hard_deadline_slack_weeks
        if slack is not None:
            headline += (f" That leaves {_g(slack)} weeks of slack to the hard handoff deadline." if slack >= 0
                         else f" That is {_g(-slack)} weeks late against the hard handoff deadline.")
        if baseline_plan.requested_target_status == "not_met":
            headline += f" The baseline does not recover the requested {_g(target)} weeks."
    if not viable and best_schedule_plan is None and buyer_action == "ask" and not open_line and substitute_plan.next_call:
        next_call = next_call or substitute_plan.next_call

    substitute_answer = answer
    substitute_recovery_weeks = milestone.max_recoverable_weeks if milestone else None
    if best_schedule_plan is not None and best_option is not None:
        if best_option is not baseline_option:
            status = (best_schedule_plan.requested_target_status if target is not None
                      else best_schedule_plan.hard_deadline_status if deadline is not None else None)
            if status == "met":
                answer = "yes"
            elif status == "conditional":
                answer = "only_if"
            elif status == "not_met":
                answer = "no_not_alone" if substitute_answer == "no_not_alone" else "no"
            elif status == "needs_data":
                answer = "needs_data"
        controllers = (best_option.get("controlling_lines_conservative")
                       if best_option is not baseline_option else baseline_risk.baseline.controlling_line_ids) or []
        controller_text = ", ".join(names[i] for i in controllers) or sub_name
        if milestone is None:
            milestone = MilestoneResult(
                name=ms_name, baseline_week=baseline_ms,
                alternate_week_best=best_schedule_plan.handoff_week_best,
                alternate_week_conservative=best_schedule_plan.handoff_week_conservative,
                max_recoverable_weeks=best_schedule_plan.recovery_weeks_best,
                conservative_recoverable_weeks=best_schedule_plan.recovery_weeks_conservative,
                weeks_earlier_alternate_ships=0.0,
                controlling_item_baseline=controller_text,
                controlling_item_alternate=controller_text,
                install_test_weeks=install_test,
            )
        else:
            milestone.max_recoverable_weeks = best_schedule_plan.recovery_weeks_best
            milestone.conservative_recoverable_weeks = best_schedule_plan.recovery_weeks_conservative
            milestone.alternate_week_best = best_schedule_plan.handoff_week_best
            milestone.alternate_week_conservative = best_schedule_plan.handoff_week_conservative
            milestone.controlling_item_alternate = controller_text or milestone.controlling_item_alternate
            if best_option is baseline_option:
                milestone.weeks_earlier_alternate_ships = 0.0
        if best_option is not baseline_option:
            quotes = best_option.get("quote_dates") or []
            if len(quotes) == 1 and quotes[0]["line_id"] in baseline:
                milestone.weeks_earlier_alternate_ships = baseline[quotes[0]["line_id"]] - quotes[0]["best"]["week"]

    if delay_hold:
        missing.append(delay_hold)
        if buyer_action in {"switch", "expedite", "switch_and_expedite"}:
            buyer_action, recommended_plan_id = "ask", None
            recommendation = delay_hold
            next_call = {"party": "Procurement team", "why": delay_hold}

    # A dated, commercially selectable substitution plan is not permission
    # to release a unit against a documented cooling limit with no usable
    # rated-load losses. Keep the schedule math and option comparison intact.
    cooling_hold = next((f for f in verification_findings if f.key == "heat:cooling"
                         and f.constraint and f.requirement_evidence), None)
    if cooling_hold and buyer_action in {"switch", "switch_and_expedite"}:
        buyer_action, recommended_plan_id = "ask", None
        recommendation = "Hold substitution release pending rated-load heat-loss verification against the documented cooling allowance."
        next_call = {"party": alternate_supplier, "why": cooling_hold.follow_up.question or recommendation}
        headline = "Hold substitution release pending cooling verification. Schedule only: " + headline

    ranking = []
    for row in baseline_risk.baseline.lines_by_urgency:
        action = row.action
        if buyer_action == "keep":
            action = "resolve_condition" if row.ready.open_conditions else "keep_order"
        elif row.line_id == sub_line_id:
            action = ("resolve_condition" if timing_hold is not None or (substitute_plan and substitute_plan.conditions)
                      else "keep_order")
        ranking.append({"line_id": row.line_id, "name": names.get(row.line_id, row.line_id),
                        "ready_week": row.ready.week, "float_to_handoff_weeks": row.float_to_handoff_weeks,
                        "margin_to_deadline_weeks": row.margin_to_deadline_weeks, "action": action,
                        "owner": vendors.get(row.line_id)})

    if verification_findings and timing_hold is None:
        conditions.extend(f"Verify before release: {title.lower()}." for title in _uniq(f.title for f in verification_findings))
        note = " Verify before release: " + "; ".join(_uniq(f.title for f in verification_findings)) + "."
        recommendation = (recommendation or "") + note

    recommended_plan = next((o for o in options if o["id"] == recommended_plan_id), None)
    recommended_option_id = (recommended_plan_id
                             if recommended_plan is not None
                             and recommended_plan["type"] in {"expedite", "combined"} else None)
    buyer_plan_id = recommended_plan_id if buyer_action != "ask" else None

    assessed = best_schedule_plan or (substitute_plan if substitute_plan.handoff_week_best is None else baseline_plan)
    fits = (assessed.hard_deadline_status, assessed.requested_target_status)
    priority: tuple[PlanFit, ...] = ("not_met", "needs_data", "conditional", "met", "not_set")
    schedule_answer = next(status for status in priority if status in fits)

    if route_holds and swap_target is not None and answer in {"yes", "only_if"}:
        held_txt = "; ".join(route_holds)
        potential_txt = (f" The modeled {_g(max_rec)} weeks is potential recovery only and is not credited"
                         " until a dated alternative route (crane, rigging or another documented path) is supplied.")
        answer = substitute_answer = "no"
        substitute_recovery_weeks = 0.0
        headline = f"No. The substitute cannot be delivered by the documented route: {held_txt}.{potential_txt}"
        substitute_headline = headline
        schedule_answer = "not_met"
        if milestone is not None:
            milestone.conservative_recoverable_weeks = 0.0

    return result(
        answer, headline, milestone=milestone, substitute_answer=substitute_answer,
        substitute_recovery_weeks=substitute_recovery_weeks, substitute_headline=substitute_headline,
        baseline_plan=baseline_plan, substitute_plan=substitute_plan, best_schedule_plan=best_schedule_plan,
        schedule_answer=schedule_answer, buyer_plan_id=buyer_plan_id, conditions=_uniq(conditions), requirements_to_hit_target=reqs, next_call=next_call,
        costs=costs, cost_note=cost_note, confidence=base_conf,
        options=options, ranking=ranking, recommendation=recommendation, recommended_option_id=recommended_option_id,
        buyer_action=buyer_action, arrival=arrival_data, stage_path=stage_path,
    )


_ELECTRICAL_FIELDS = {"electrical:impedance": "impedance_pct", "electrical:reactance": "xd_subtransient_pct"}


def _unanchored_electrical_gap(ctx: CaseContext, f: Finding) -> bool:
    """An electrical value the alternate does not state, with no specification requirement and no original
    value to compare against. It is still requested from the vendor, but as a verify-before-release item:
    there is no documented requirement it could fail and no documented value it could have changed from."""
    name = _ELECTRICAL_FIELDS.get(f.key)
    if name is None or f.topic != "electrical" or f.label != "not_stated":
        return False
    return all(ctx.f(role, name).status == "not_stated" for role in ("spec", "original", "alternate"))


def _schedule_candidate(options: list[dict], target: int) -> dict | None:
    """Surface an improving schedule path even when its purchase price is unresolved.

    The schedule-best plan answers a schedule question. When every improving option is on a compliance
    hold, the best held option is still reported as the schedule plan; the hold keeps it out of the
    buyer recommendation (eligible_for_recommendation stays False and buyer_plan_id stays empty)."""
    eligible = [o for o in options if o["eligible_for_recommendation"] and o["type"] != "keep"
                and o["recovery_weeks_best"] is not None and o["recovery_weeks_best"] > 0]
    if not eligible:
        eligible = [o for o in options if o.get("target_status") == "compliance_hold" and o["type"] != "keep"
                    and o["recovery_weeks_best"] is not None and o["recovery_weeks_best"] > 0]
    if not eligible or not target:
        return None
    return min(eligible, key=lambda o: (
        o["recovery_weeks_conservative"] < target, o["recovery_weeks_best"] < target,
        bool(o["conditions"]), -o["recovery_weeks_conservative"], -o["recovery_weeks_best"], o["id"],
    ))


def _plan_fit(cutoff: int | None, best: float | None, conservative: float | None, conditions: list[str]) -> PlanFit:
    if cutoff is None:
        return "not_set"
    if best is None or conservative is None:
        return "needs_data"
    if best > cutoff:
        return "not_met"
    return "conditional" if conservative > cutoff or conditions else "met"


def _assess_plan(
    option: dict, scenario: Scenario | None, baseline: dict[str, ReadyDate], names: dict[str, str],
    vendors: dict[str, str | None], deadline: WeekFact | None, target: float | None, target_cutoff: int | None,
    sub_line: str, substitute_conditions: list[str], follow_ups: dict[str, dict[str, str]], *, baseline_view: bool,
) -> PlanAssessment:
    oid = option["id"]
    sub = option.get("type") in {"substitute", "combined"}
    proposed_dates = {row.line_id: row.ready for row in scenario.lines_by_urgency} if scenario else dict(baseline)
    if scenario is None and sub:
        ready = baseline[sub_line]
        proposed_dates[sub_line] = ReadyDate(week=None, source=ready.source)
    deadline_week = deadline.value if deadline else None
    cutoffs = [cutoff for cutoff in (deadline_week, None if baseline_view else target_cutoff) if cutoff is not None]
    action_cutoff = min(cutoffs, default=None)
    quote_by_line = {quote["line_id"]: quote for quote in option.get("quote_dates", [])}
    rows = []
    line_calls = {}
    for line_id, ready in proposed_dates.items():
        week = ready.week
        base_week = baseline[line_id].week
        name = names[line_id]
        owner = vendors.get(line_id)
        conditions = [term.description for term in ready.open_conditions]
        special = follow_ups.get("substitute") if sub and line_id == sub_line else None
        if sub and line_id == sub_line:
            owner = special["party"] if special else option.get("owner") if oid == "substitute" else owner
            conditions.extend(substitute_conditions)
        quote = quote_by_line.get(line_id)
        date_range = (f" The quoted window is week {quote['best']['week']} to {week} ({ready.source})."
                      if quote and quote["best"]["week"] != week else "")
        late = week is not None and action_cutoff is not None and week > action_cutoff
        if conditions:
            action = "resolve_condition"
            instruction = special["why"] if special else "Resolve " + "; ".join(_uniq(conditions)) + f" ({ready.source})."
        elif week is None:
            action, instruction = "request_ready_date", f"Request a sourced on-site readiness week for {name}."
        elif late:
            action, instruction = "seek_earlier_date", f"Move {name} from week {week} to week {action_cutoff} or earlier.{date_range}"
        elif week != base_week or (action_cutoff is not None and week == action_cutoff):
            action, instruction = "confirm_date", f"Confirm {name} on site by week {week} ({ready.source})."
        else:
            action, instruction = "keep_order", f"Keep the existing week-{week} readiness date."
        if special and action in {"resolve_condition", "request_ready_date"}:
            owner, instruction = special["party"], special["why"]
        if action != "keep_order":
            priority = (week is not None, not late, {"resolve_condition": 0, "request_ready_date": 0, "seek_earlier_date": 1, "confirm_date": 2}[action],
                        -(week or 0), line_id)
            line_calls[priority] = {"party": owner or name, "why": instruction}
        rows.append(PlanLineAction(line_id=line_id, name=name, ready_week=week, baseline_week=base_week, action=action,
                                   owner=owner, source=ready.source, instruction=instruction, conditions=_uniq(conditions),
                                   hard_deadline_margin_weeks=deadline_week - week if deadline_week is not None and week is not None else None,
                                   recovery_target_margin_weeks=target_cutoff - week if target_cutoff is not None and week is not None else None))
    conditions = _uniq(option["conditions"] + [c for row in rows for c in row.conditions])
    best, conservative = option["handoff_week_best"], option["handoff_week_conservative"]
    requested_fit = _plan_fit(target_cutoff, best, conservative, conditions)
    if not baseline_view and target is not None and target > 0 and any(r.open_conditions for r in baseline.values()):
        requested_fit = "needs_data"
    return PlanAssessment(
        option_id=oid, description=option["description"], hard_deadline_week=deadline_week,
        hard_deadline_source=deadline.source if deadline else None, requested_recovery_weeks=target,
        handoff_week_best=best, handoff_week_conservative=conservative, conditions=conditions,
        recovery_weeks_best=option["recovery_weeks_best"], recovery_weeks_conservative=option["recovery_weeks_conservative"],
        hard_deadline_status=_plan_fit(deadline_week, best, conservative, conditions),
        requested_target_status=requested_fit,
        hard_deadline_slack_weeks=deadline_week - conservative if deadline_week is not None and conservative is not None else None,
        line_actions=rows, next_call=line_calls[min(line_calls)] if line_calls else None,
    )


def _schedule_headline(plan: PlanAssessment, option: dict) -> str:
    low, high = plan.recovery_weeks_conservative, plan.recovery_weeks_best
    recovery = f"{_g(low)}–{_g(high)}" if low != high else _g(high)
    status = ("meets the schedule target" if "met" in (plan.requested_target_status, plan.hard_deadline_status)
              else "has no confirmed schedule target")
    if "needs_data" in (plan.requested_target_status, plan.hard_deadline_status):
        status = "needs more evidence to verify the schedule target"
    elif "not_met" in (plan.requested_target_status, plan.hard_deadline_status):
        status = "does not meet all schedule targets"
    elif "conditional" in (plan.requested_target_status, plan.hard_deadline_status):
        status = "could meet the schedule target if the open items or dates are confirmed"
    kind = {"substitute": "substitution", "combined": "substitution and expedite",
            "expedite": "existing-order expedite"}[option["type"]]
    text = f"The {kind} plan {status}, with {recovery} weeks of modeled recovery."
    exposure = option.get("delay_exposure") or {}
    net = (exposure.get("best") or {}).get("net_benefit")
    if net is not None and net < 0:
        currency = exposure["term"]["currency"]
        amount = f"${-net:,.0f}" if currency == "USD" and net == int(net) else f"{-net:,.2f} {currency}"
        text += f" It costs {amount} more than the modeled delay exposure it avoids."
    return text


def _select_recovery_option(viable: list[dict], target: int) -> tuple[dict | None, str]:
    firm = [o for o in viable if not o["conditions"] and o["recovery_weeks_conservative"] >= target]
    if not firm:
        # Pick a route to investigate, with certainty ahead of surplus recovery.
        return min(viable, key=lambda o: (
            o["recovery_weeks_conservative"] < target, len(o["conditions"]),
            -o["recovery_weeks_conservative"], -o["recovery_weeks_best"], o["id"],
        )), ""

    costs = [o["incremental_cost"] for o in firm]
    if len(firm) > 1 and (any(c is None for c in costs) or len({c["currency"] for c in costs if c}) > 1):
        return None, " and ".join(o["description"].lower() for o in firm)

    best = min(firm, key=lambda o: (
        o["incremental_cost"]["amount"] if o["incremental_cost"] else 0,
        -o["recovery_weeks_conservative"], -o["recovery_weeks_best"], o["id"],
    ))
    price = best["incremental_cost"]
    faster = [o for o in viable if o["recovery_weeks_best"] > best["recovery_weeks_best"]]
    if not faster:
        return best, ""
    stretch = min(faster, key=lambda o: (
        -o["recovery_weeks_best"], -o["recovery_weeks_conservative"], len(o["conditions"]), o["id"],
    ))
    other = stretch["incremental_cost"]
    if not price or not other or other["currency"] != price["currency"]:
        cost_change = "The incremental price difference needs comparable quotes."
    else:
        delta = other["amount"] - price["amount"]
        cost_change = (f"Documented price difference: {delta:+,.2f} {price['currency']}."
                       if delta else "Documented incremental costs are equal.")
    extra_weeks = stretch["recovery_weeks_best"] - best["recovery_weeks_best"]
    conditions = len(stretch["conditions"])
    qualifier = f", with {conditions} open condition(s)" if conditions else ""
    tradeoff = f"The faster option ({stretch['description']}) could recover up to {_g(extra_weeks)} more weeks{qualifier}. {cost_change}"
    return best, tradeoff


def _recommend_recovery_option(best: dict, target: float, comparison: str) -> tuple[str, str]:
    cost = best["incremental_cost"]
    exposure = best.get("delay_exposure", {})
    net_best = (exposure.get("best") or {}).get("net_benefit")
    net_conservative = (exposure.get("conservative") or {}).get("net_benefit")
    buyer_action = "ask"
    if (cost is None and best["type"] == "substitute" and not best["conditions"]
            and best["recovery_weeks_conservative"] >= target):
        action = "Switch, subject to confirming the order price and exact configuration"
        buyer_action = "switch"
    elif cost is None:
        action = "Request a complete quote before choosing this option"
    elif best["conditions"]:
        action = "Confirm outstanding conditions before choosing this option"
    elif best["recovery_weeks_conservative"] < target:
        action = "Confirm a binding delivery date before choosing this option"
    elif net_conservative is not None and net_conservative < 0:
        action = "Seek a lower premium or document another benefit before spending"
    else:
        action = "Recommended for buyer review"
        buyer_action = {"substitute": "switch", "expedite": "expedite", "combined": "switch_and_expedite"}[best["type"]]

    recovery = _g(best["recovery_weeks_best"])
    conservative = _g(best["recovery_weeks_conservative"])
    measured_recovery = f"{conservative} to {recovery}" if conservative != recovery else recovery
    recommendation = (f"{action}: {best['description']}. Modeled recovery is {measured_recovery} weeks against a "
                      f"{_g(target)}-week target.")
    if best["conditions"]:
        recommendation += f" {len(best['conditions'])} open condition(s)."
    if cost:
        recommendation += f" Documented extra cost {cost['amount']:,.2f} {cost['currency']} ({'; '.join(cost['sources'])})."
    else:
        recommendation += " " + best["cost_note"]
    if net_best is not None and net_best < 0:
        recommendation += " Even in the best modeled case the avoided delay exposure alone does not pay for this option."
    elif net_conservative is not None and net_conservative < 0:
        recommendation += " On conservative dates the avoided delay exposure alone does not pay for this option."
    if comparison:
        recommendation += " " + comparison
    return recommendation, buyer_action
