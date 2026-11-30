"""decide_and_ask: compare baseline and alternate at the same project milestone.

Answers the buyer's recovery target: yes / only_if / no_not_alone / no / needs_data. Dates are
compared at the milestone (not lead time against lead time), approvals and remediation are
included only when documented, and costs are reported only when a quote or documented estimate
backs them.
"""
from __future__ import annotations

from typing import Any, Optional

import math

from .checks import ComparableObservation, ProductionRange, WeekFact, estimate_arrival
from .context import CaseContext
from .exposure import add_delay_exposure
from .schedule import OpenCondition, PurchaseOrderLine, ReadyDate, assess_delivery_risk
from .schemas import (
    SubmittalCheck,
    CostItem,
    DecisionResult,
    Finding,
    MilestoneResult,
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


def _ceil(x: Any) -> int:
    """Whole weeks, rounding part weeks up (the cautious direction for a delivery date)."""
    return max(0, int(math.ceil(float(x) - 1e-9)))


def _src(evs: list) -> str:
    if not evs:
        return ""
    e = evs[0]
    return f"{e.document}{', rev ' + e.revision if e.revision else ''} p.{e.page}: {e.quote}"[:400]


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
    findings = screen_res.findings
    settled = [f.key for f in findings if f.label in {"conclusive", "cleared"}]
    open_keys = [f.key for f in findings if f.label not in {"conclusive", "cleared"}]
    vendor_q, eng_q, copy_q = _collect_questions(findings)
    checks = compliance.requirements if compliance else []
    unfilled = [r.label for r in checks if r.basis == "unfilled project rating"]
    compliance_holds = [f"{r.label}: {r.verdict} (required: {r.basis}; offered: {r.submittal_value})"
                        for r in checks if r.verdict != "complies" and r.basis != "unfilled project rating"]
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
    confs = [f.confidence for f in findings if f.confidence > 0]
    base_conf = min(confs, default=0.0)
    if compliance_holds:
        base_conf = min(base_conf, min((r.confidence for r in checks), default=0.0))

    def result(answer: str, headline: str, **kw: Any) -> DecisionResult:
        return DecisionResult(
            case_id=ctx.case_id, version=0, inputs_hash=ctx.inputs_hash, target_weeks=target, answer=answer,  # type: ignore[arg-type]
            headline=headline, settled=settled, open=open_keys, findings=findings, requirement_checks=checks,
            vendor_questions=_uniq(vendor_q), engineer_questions=_uniq(eng_q), readable_copy_requests=_uniq(copy_q),
            missing_project_facts=_uniq(missing), documents=refs, **kw,
        )

    # ---- needs data: lead time of the alternate
    if lt.status != "documented":
        if lt.status == "could_not_read":
            copy_q.append(f"The quoted lead time could not be read (page(s) {lt.unreadable_pages}). Please send a text-based copy or state the lead time and its start condition.")
            why = "The alternate's quoted lead time could not be read."
        elif lt.status == "conflicting":
            vendor_q.append("The submittal gives conflicting lead times. Please confirm one lead time and whether it counts from order placement or from approved drawings.")
            why = "The alternate's submittal gives conflicting lead times."
        else:
            vendor_q.append("Please state the quoted lead time and whether it counts from order placement or from approved drawings.")
            why = "The alternate's quoted lead time is not stated."
        return result("needs_data", f"Cannot say how many weeks this swap recovers. {why}", conditions=[],
                      cost_note="", confidence=0.3)

    # ---- needs data: schedule
    items = (sched or {}).get("items") if isinstance(sched, dict) else None
    if not sched or not isinstance(items, list) or not items:
        missing.append("project schedule: baseline arrival week of the substituted item and the arrival weeks of the other items the milestone needs")
        return result(
            "needs_data",
            "Milestone dates and controlling items are needed to say how many weeks this swap can recover. "
            "Provide the baseline arrival week of the substituted item and the arrival weeks of the other items the milestone depends on.",
            conditions=[], cost_note="", confidence=0.3,
        )
    sub_id = sched.get("substituted_item")
    sub = next((i for i in items if i.get("id") == sub_id), None) or next((i for i in items if i.get("role") == "substitution"), None)
    base_sub = _num((sub or {}).get("baseline_arrival_week", (sub or {}).get("arrival_week")))
    if sub is None or base_sub is None:
        missing.append("baseline arrival week of the substituted item")
        return result("needs_data", "The schedule does not give the baseline arrival week of the substituted item.", conditions=[], cost_note="", confidence=0.3)

    sub_name = str(sched.get("substituted_item_label") or sub.get("name") or "substituted item")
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
            conditions=[], cost_note="", confidence=0.3,
        )
    ms_cfg = sched.get("milestone") or {}
    ms_name = str(ms_cfg.get("name") or "Milestone")
    install_test = _num(ms_cfg.get("install_test_weeks"))

    # ---- alternate arrival window, through the deterministic estimate_arrival
    order_wk = _num(sched.get("order_release_week"))
    appr = _num(sched.get("submittal_approval_weeks"))
    transit = _num(sched.get("transit_weeks"))
    lt_min = float((lt.detail or {}).get("min", lt.value))
    lt_max = float((lt.detail or {}).get("max", lt.value))
    start = st.value if st.status == "documented" else None
    conditions: list[str] = []
    short: list[str] = []
    lt_src = _src(lt.evidence)
    pr = ProductionRange(minimum=_ceil(lt_min), maximum=_ceil(lt_max), source=lt_src)  # part weeks round up
    tw = WeekFact(value=_ceil(transit or 0), source="schedule: transit_weeks" if transit is not None else "quoted delivery terms; no separate transit duration supplied")
    ow = WeekFact(value=_ceil(order_wk), source="schedule: order_release_week") if order_wk is not None else None
    obs_raw = (ctx.facts.get("arrival_observations") or (sched or {}).get("arrival_observations") or [])
    observations = [ComparableObservation(quoted_weeks=_ceil(o["quoted_weeks"]), actual_weeks=_ceil(o["actual_weeks"]), source=str(o.get("source") or "observation")) for o in obs_raw if isinstance(o, dict) and o.get("quoted_weeks") and o.get("actual_weeks") is not None]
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
        question = "Confirm the lead-time start event and its calendar date before estimating milestone recovery."
        vendor_q.append(question)
        arrival_data = relative.model_dump(mode="json")
        if start is None:
            arrival_data.update(start=None, weeks_after_approval=None, onsite_week_range=None,
                                reference_onsite_week_range=None, status="needs_start_event", reason=question,
                                confidence=0.0, confidence_basis="The event that starts the quoted duration is unconfirmed.")
        return result("needs_data", question, conditions=conditions, cost_note="", confidence=0.0,
                      arrival=arrival_data, recommendation="Request the missing timing evidence; no dated recovery is established.")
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

    # ---- route and remediation
    blockers = [f for f in findings if f.label == "conclusive"]
    phys_blockers = [f for f in blockers if f.topic == "physical"]
    routes = [r for r in (sched.get("alternate_routes") or []) if _num(r.get("ready_week")) is not None]

    def route_for(f: Finding) -> Optional[float]:
        ready = [float(r["ready_week"]) for r in routes if f.topic == "physical" and (not r.get("resolves") or f.key in r["resolves"])]
        return min(ready) if ready else None

    route_ready = max((route_for(f) or 0.0 for f in phys_blockers if route_for(f) is not None), default=None)
    rem_weeks = 0.0
    costs: list[CostItem] = []
    for r in sched.get("remediation") or []:
        w = _num(r.get("weeks"))
        if w and r.get("affects") in (None, "substituted_item", sub.get("id")):
            rem_weeks += w
        c = r.get("cost")
        if isinstance(c, dict) and _num(c.get("amount")) is not None and c.get("source"):
            costs.append(CostItem(item=str(r.get("description", "remediation")), amount=float(c["amount"]), currency=str(c.get("currency", "")), source=str(c["source"])))
    unresolved = [f for f in blockers if not (f.topic == "physical" and route_for(f) is not None)]
    open_findings = [f for f in findings if f.label not in {"conclusive", "cleared"}]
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

    # ---- the shared schedule engine: baseline ranking and the substitution scenario, best and conservative
    sched_src = ctx.docs["schedule"].name if "schedule" in ctx.docs else "project facts: schedule"
    base_lines: list[PurchaseOrderLine] = []
    for it in items:
        if it.get("requires") is False:
            continue
        w = _num(it.get("arrival_week", it.get("baseline_arrival_week")))
        base_lines.append(PurchaseOrderLine(line_id=str(it.get("id") or it.get("name")), baseline=ReadyDate(week=_ceil(w or 0), source=f"{sched_src}, item {it.get('id') or it.get('name')}")))
    sub_line_id = str(sub.get("id") or sub.get("name"))
    post = WeekFact(value=_ceil(install_test or 0), source=f"{sched_src}: milestone install_test_weeks" if install_test is not None else "not provided; taken as 0 (only differences between scenarios are meaningful)")
    tgt = WeekFact(value=_ceil(target), source="requested recovery target") if target is not None and target > 0 else None
    conds = [OpenCondition(description=f.title, source=_src(f.supplier_evidence or f.requirement_evidence) or f.key) for f in (unresolved + open_findings)]
    if start is None:
        conds.append(OpenCondition(description="Confirm whether the quote starts at order release or drawing approval", source=lt_src))

    def run_engine(week: int, lines_override: Optional[dict[str, ReadyDate]] = None):
        lines = []
        for ln in base_lines:
            prop = None
            if ln.line_id == sub_line_id:
                prop = ReadyDate(week=week, source=lt_src, open_conditions=conds)
            elif lines_override and ln.line_id in lines_override:
                prop = lines_override[ln.line_id]
            lines.append(PurchaseOrderLine(line_id=ln.line_id, baseline=ln.baseline, proposed=prop))
        return assess_delivery_risk(lines, post, recovery_target_weeks=tgt)

    eng_best = run_engine(alt_ready_best)
    eng_cons = run_engine(alt_ready_cons)
    baseline_ms = float(eng_best.baseline.handoff_week)
    alt_ms_best = float(eng_best.proposed.handoff_week)
    alt_ms_cons = float(eng_cons.proposed.handoff_week)
    max_rec = float(eng_best.potential_recovery_weeks)
    cons_rec = float(eng_cons.potential_recovery_weeks)
    base_sub = float(next(l.baseline.week for l in base_lines if l.line_id == sub_line_id))
    ships_earlier = float(base_sub - _ceil(arr_best))
    names = {str(it.get("id") or it.get("name")): str(it.get("name") or it.get("id")) for it in items}
    vendors = {str(it.get("id") or it.get("name")): it.get("vendor") for it in items}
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
    ranking = [
        {"line_id": r.line_id, "name": names.get(r.line_id, r.line_id), "ready_week": r.ready.week, "float_to_handoff_weeks": r.float_to_handoff_weeks,
         "margin_to_deadline_weeks": r.margin_to_deadline_weeks, "action": r.action, "owner": vendors.get(r.line_id)}
        for r in eng_best.baseline.lines_by_urgency
    ]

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

    reqs: list[Requirement] = []
    answer: str
    headline: str
    if target is None or target <= 0:
        ctrl_txt = f" {ctrl_alt} (week {_g(ctrl_alt_item[1])}) controls the {ms_name.lower()} milestone." if (ctrl_alt_item and ctrl_alt != sub_name) else ""
        answer = "no_target"
        headline = (f"Against the week-{_g(baseline_ms)} baseline, {rec_txt}, assuming {assump}.{ctrl_txt}{potential} "
                    "Set a recovery target to get a yes or no.")
    else:
        needed = baseline_ms - target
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
                headline = f"Only if {need_txt}. {rec_txt[0].upper() + rec_txt[1:]}, against a {_g(target)}-week target.{potential}"
            else:
                answer = "yes"
                headline = (f"Yes. {ships_txt} and the {ms_name.lower()} milestone can move {_g(max_rec)} weeks earlier, "
                            f"meeting the {_g(target)}-week target, assuming {assump}.")
        elif alt_ok and reqs:
            answer = "no_not_alone"
            req_txt = " and ".join(f"{r.item} must also be ready by week {_g(r.must_be_ready_by_week)}" for r in reqs)
            headline = (f"No, not from the {sub_name} swap alone. {ships_txt}, but {ctrl_alt} is still due in week {_g(ctrl_alt_item[1]) if ctrl_alt_item else _g(alt_ready_best)}. "
                        f"Against the week-{_g(baseline_ms)} baseline, {rec_txt}, assuming {assump}. "
                        f"To recover {_g(target)} weeks, {req_txt}.{potential}")
        elif needed < 0:
            answer = "no"
            headline = f"No. A {_g(target)}-week recovery is longer than the whole baseline (week {_g(baseline_ms)}), so it cannot be reached by any substitution."
        else:
            answer = "no"
            headline = (f"No. Even in the best case the alternate is ready in week {_g(alt_ready_best)}; a {_g(target)}-week recovery needs it by week {_g(needed)}.{potential}")

    next_call: Optional[dict[str, str]] = None
    if reqs:
        r = reqs[0]
        next_call = {"party": r.owner or r.item, "why": f"{r.item} must be ready by week {_g(r.must_be_ready_by_week)} to reach the {_g(target or 0)}-week target"}
    elif unresolved:
        next_call = {"party": f"{sub_name} vendor", "why": unresolved[0].follow_up.question or unresolved[0].title}
    elif eng_q:
        next_call = {"party": "Engineer of record", "why": "open electrical review questions (see engineer questions)"}

    # ---- recovery options compared at the same milestone: substitute, priced expedites, and the combination
    def meets(res) -> Optional[bool]:
        st = res.recovery_target_status
        return None if st is None else (True if st in {"met_on_stated_dates", "conditional_on_open_items"} else False if st == "not_met" else None)

    def priced_part(part: Any) -> Optional[dict]:
        if not isinstance(part, dict):
            return None
        amount = _num(part.get("amount"))
        currency, source = part.get("currency"), part.get("source")
        if amount is None or not math.isfinite(amount) or not isinstance(currency, str) or not isinstance(source, str):
            return None
        if not currency.strip() or not source.strip():
            return None
        return {"amount": amount, "currency": currency.strip().upper(), "source": source.strip()}

    def cost_of(parts: list[Optional[dict]]) -> dict:
        known = [p for p in parts if p is not None]
        total = None
        if known and len(known) == len(parts) and len({p['currency'] for p in known}) == 1:
            total = {"amount": sum(p['amount'] for p in known), "currency": known[0]['currency'],
                     "sources": [p['source'] for p in known]}
        note = "Sum of documented quotes." if total else "Total unknown; request a quote on a common currency basis. No price is assumed."
        if known and total is None:
            note += " Known: " + "; ".join(f"{p['amount']:,.2f} {p['currency']} ({p['source']})" for p in known) + "."
        return {"incremental_cost": total, "known_cost_components": known, "cost_note": note}

    sub_parts = [priced_part(sched.get("substitution_cost"))]
    sub_parts.extend(priced_part(r.get("cost")) for r in sched.get("remediation") or [])
    if unresolved and not sched.get("remediation"):
        sub_parts.append(None)  # The cost of addressing an uncovered blocker is unknown.

    sub_conditions = [c.description for c in conds]
    sub_next = (unresolved[0].follow_up.question if unresolved and unresolved[0].follow_up.question else
                (open_findings[0].follow_up.question if open_findings and open_findings[0].follow_up.question else None))
    option_follow_ups: dict[str, dict[str, str]] = {}
    options: list[dict[str, Any]] = [{
        "id": "substitute", "type": "substitute", "description": f"Take the alternate {sub_name}", "line": sub_line_id,
        "ready_week": alt_ready_best, "recovery_weeks_best": max_rec, "recovery_weeks_conservative": cons_rec,
        "target_status": eng_best.recovery_target_status, "meets_target": meets(eng_best), "conditions": sub_conditions,
        **cost_of(sub_parts),
        "owner": f"{sub_name} vendor", "next_action": sub_next,
    }]
    expedites = [o for o in (sched.get("options") or []) if isinstance(o, dict) and o.get("type") == "expedite" and str(o.get("line")) in names and _num(o.get("new_week")) is not None]

    def ready_for(o: dict) -> ReadyDate:
        return ReadyDate(
            week=_ceil(o["new_week"]), source=str(o.get("source") or f"{sched_src}, option {o.get('id')}"),
            open_conditions=[OpenCondition(description=str(c.get("description", "condition")), source=str(c.get("source") or "option")) for c in (o.get("conditions") or []) if isinstance(c, dict)],
        )

    for o in expedites:
        line_id = str(o["line"])
        option_id = str(o.get("id") or f"expedite-{line_id}")
        ready = ready_for(o)
        eng = assess_delivery_risk([PurchaseOrderLine(line_id=l.line_id, baseline=l.baseline, proposed=ready if l.line_id == line_id else None) for l in base_lines], post, recovery_target_weeks=tgt)
        pricing = cost_of([priced_part(o.get("premium"))])
        owner = vendors.get(line_id) or names[line_id]
        next_action = f"Confirm {names[line_id]} on site in week {ready.week} ({ready.source})"
        if ready.open_conditions:
            next_action += ". Resolve " + "; ".join(f"{c.description} ({c.source})" for c in ready.open_conditions)
        if pricing["incremental_cost"] is None:
            next_action += ". Request the expedite premium"
        option_follow_ups[option_id] = {"party": owner, "why": next_action}
        options.append({
            "id": option_id, "type": "expedite", "description": str(o.get("description") or f"Expedite {names[line_id]}"),
            "line": line_id, "ready_week": ready.week, "recovery_weeks_best": float(eng.potential_recovery_weeks), "recovery_weeks_conservative": float(eng.potential_recovery_weeks),
            "target_status": eng.recovery_target_status, "meets_target": meets(eng), "conditions": [c.description for c in ready.open_conditions],
            **pricing, "owner": owner, "next_action": next_action,
        })
    # A quote to expedite the original cannot also expedite its replacement.
    # Multiple mutually exclusive quotes for the same line cannot be summed.
    compatible = [o for o in expedites if str(o["line"]) != sub_line_id]
    if compatible and len({str(o['line']) for o in compatible}) == len(compatible):
        over = {str(o["line"]): ready_for(o) for o in compatible}
        eb, ec = run_engine(alt_ready_best, over), run_engine(alt_ready_cons, over)
        pricing = cost_of(sub_parts + [priced_part(o.get("premium")) for o in compatible])
        # When the substitution has no open conditions, route a combined plan's
        # follow-up to its first conditional supplier, latest quoted week first.
        combined_call = None
        if not sub_conditions:
            ordered = sorted(compatible, key=lambda o: (
                not over[str(o["line"])].open_conditions, -over[str(o["line"])].week, str(o["line"])))
            first = ordered[0]
            combined_call = option_follow_ups[str(first.get("id") or f"expedite-{first['line']}")]
            option_follow_ups["substitute+expedite"] = combined_call
        options.append({
            "id": "substitute+expedite", "type": "combined", "description": f"Take the alternate {sub_name} and expedite " + ", ".join(names[k] for k in over),
            "line": sub_line_id, "ready_week": alt_ready_best, "recovery_weeks_best": float(eb.potential_recovery_weeks), "recovery_weeks_conservative": float(ec.potential_recovery_weeks),
            "target_status": eb.recovery_target_status, "meets_target": meets(eb), "conditions": sub_conditions + [c.description for ex in over.values() for c in ex.open_conditions],
            **pricing, "owner": "several parties", "next_action": combined_call["why"] if combined_call else sub_next,
        })
    for option in options:
        if option["type"] in {"substitute", "combined"} and compliance_holds:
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
    add_delay_exposure(options, ctx.facts.get("delay_cost_per_week", sched.get("delay_cost_per_week")),
                       ms_cfg.get("name"), eng_best.baseline.milestone_week, install_test is not None and install_test >= 0)
    viable = [o for o in options if o["meets_target"] and o["eligible_for_recommendation"]]
    recommendation: Optional[str] = None
    recommended_option_id = None
    buyer_action = "ask"
    if tgt is None:
        recommendation = "Set a recovery target to compare the options against it."
    elif viable:
        best, comparison = _select_recovery_option(viable, tgt.value)
        if best is None:
            recommendation = ("Request complete quotes on a common currency basis before choosing between "
                              f"{comparison}. Each option meets the target on conservative dates with no open conditions.")
            next_call = {"party": "Procurement team", "why": recommendation}
        else:
            recommendation, buyer_action = _recommend_recovery_option(best, target, comparison)
            recommended_option_id = best["id"]
            if best["id"] in option_follow_ups:
                next_call = option_follow_ups[best["id"]]
    elif compliance_holds:
        recommendation = "Hold the substitution pending compliance review: " + "; ".join(compliance_holds) + "."
    else:
        recommendation = "No option on the table reaches the target. " + (f"Closest: {sorted(options, key=lambda o: -o['recovery_weeks_best'])[0]['description']} at {_g(sorted(options, key=lambda o: -o['recovery_weeks_best'])[0]['recovery_weeks_best'])} weeks." if options else "")

    if compliance_holds:
        conditions.extend(compliance_holds)
        if not viable and spec_request:
            next_call = {"party": "Project specification owner", "why": spec_request}
        elif not viable and next_call is None:
            next_call = {"party": f"{sub_name} vendor", "why": compliance_holds[0]}
        if answer == "yes":
            answer = "only_if"
            headline = f"The dates could recover {_g(max_rec)} weeks, but the substitute cannot be recommended as offered."
        headline += " Compliance hold: " + "; ".join(compliance_holds) + "."

    return result(
        answer, headline, milestone=milestone, conditions=_uniq(conditions), requirements_to_hit_target=reqs, next_call=next_call,
        costs=costs, cost_note=cost_note, confidence=base_conf,
        options=options, ranking=ranking, recommendation=recommendation, recommended_option_id=recommended_option_id,
        buyer_action=buyer_action, arrival=arrival_data,
    )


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
    tradeoffs = []
    for option in viable:
        extra_weeks = option["recovery_weeks_best"] - best["recovery_weeks_best"]
        if extra_weeks <= 0:
            continue
        other = option["incremental_cost"]
        if not price or not other or other["currency"] != price["currency"]:
            cost_change = "The incremental price difference needs comparable quotes."
        else:
            delta = other["amount"] - price["amount"]
            cost_change = (f"Documented price difference: {delta:+,.2f} {price['currency']}."
                           if delta else "Documented incremental costs are equal.")
        conditions = len(option["conditions"])
        qualifier = f", with {conditions} open condition(s)" if conditions else ""
        tradeoffs.append(f"The faster option ({option['description'].lower()}) could recover up to {_g(extra_weeks)} more weeks{qualifier}. {cost_change}")
    return best, " ".join(tradeoffs)


def _recommend_recovery_option(best: dict, target: float, comparison: str) -> tuple[str, str]:
    cost = best["incremental_cost"]
    exposure = best.get("delay_exposure", {})
    net_best = (exposure.get("best") or {}).get("net_benefit")
    net_conservative = (exposure.get("conservative") or {}).get("net_benefit")
    buyer_action = "ask"
    if cost is None:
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
