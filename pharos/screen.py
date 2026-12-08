"""screen_consequences: link each documented change to a specific project constraint.

Labels: conclusive / cleared (one constraint only) / needs_engineer / not_stated / could_not_read.
No electrical clearance is issued: an impedance change always returns "engineer review needed".
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Optional

from decimal import Decimal

from . import units as U
from .compare import applicable_fields, spec_deviation
from .context import CaseContext
from .extract import FIELD_LABELS, _evidence
from .schemas import Evidence, Finding, FollowUp, FieldValue, ScreenResult


def _lc(text: str) -> str:
    """Lower-case only the first letter so '(%Z)' and 'kVA' keep their case."""
    return text[:1].lower() + text[1:]


def _raw(fv: FieldValue) -> str:
    return str((fv.detail or {}).get("raw") or fv.value)


def _clock(fv: FieldValue) -> Optional[int]:
    import re

    m = re.search(r"(\d{1,2})$", str((fv.detail or {}).get("raw") or "").strip())
    return int(m.group(1)) if m else None


def _unit_name(ctx: CaseContext) -> str:
    model = ctx.f("alternate", "model")
    if model.status == "documented":
        return f"the alternate ({model.value})"
    return "the alternate unit"


def _min_conf(*fvs: FieldValue) -> float:
    vals = [fv.confidence for fv in fvs if fv.status == "documented"]
    return round(min(vals), 2) if vals else 0.0


def _page_ref(ev: list[Evidence]) -> str:
    if not ev:
        return "the submittal"
    e = ev[0]
    rev = f", rev {e.revision}" if e.revision else ""
    return f"{e.document} p.{e.page}{rev}"


def _gap_finding(ctx: CaseContext, key: str, topic: str, fv: FieldValue, what: str, ask: str) -> Finding:
    if fv.status == "could_not_read":
        pages = fv.unreadable_pages
        doc = next((e.document for e in fv.evidence), None) or ctx.docs["alternate"].name
        if fv.evidence and not pages:
            e = fv.evidence[0]
            return Finding(
                key=key,
                topic=topic,  # type: ignore[arg-type]
                label="could_not_read",
                title=f"{what}: could not read",
                summary=f"A line on p.{e.page} mentions {_lc(what)} but its value could not be read reliably: \"{e.quote}\". Not treated as stated.",
                supplier_evidence=fv.evidence,
                follow_up=FollowUp(
                    kind="readable_copy",
                    question=f"{what} on p.{e.page} of {doc} could not be read reliably (\"{e.quote}\"). Please confirm the value or send a clearer text-based copy.",
                ),
                confidence=0.0,
            )
        return Finding(
            key=key,
            topic=topic,  # type: ignore[arg-type]
            label="could_not_read",
            title=f"{what}: could not read",
            summary=f"{what} was not found on the readable pages, and page(s) {pages} of the submittal could not be read, so it may be stated there.",
            supplier_evidence=fv.evidence,
            follow_up=FollowUp(
                kind="readable_copy",
                question=f"Page(s) {pages} of {doc} could not be read (scanned or image-only). Please send a text-based copy so {_lc(what)} can be checked, or confirm it by hand.",
            ),
            confidence=0.0,
        )
    if fv.status == "conflicting":
        cands = (fv.detail or {}).get("candidates", [])
        txt = "; ".join(f"{c.get('value')} (p.{c.get('page')})" for c in cands)
        return Finding(
            key=key,
            topic=topic,  # type: ignore[arg-type]
            label="not_stated",
            title=f"{what}: conflicting values",
            summary=f"The submittal gives conflicting values for {_lc(what)}: {txt}. Treated as not reliably stated.",
            supplier_evidence=fv.evidence,
            follow_up=FollowUp(kind="vendor", question=f"The submittal gives conflicting values for {_lc(what)} ({txt}). Please confirm the correct value and reissue the page."),
            confidence=0.0,
        )
    ambiguous = any("ambiguous" in n for n in fv.notes)
    return Finding(
        key=key,
        topic=topic,  # type: ignore[arg-type]
        label="not_stated",
        title=f"{what}: not stated",
        summary=(f"A weight in 'ton(s)' was found but its unit is ambiguous; {_lc(what)} is treated as not stated." if ambiguous
                 else f"The readable submittal does not state {_lc(what)}."),
        supplier_evidence=fv.evidence,
        follow_up=FollowUp(
            kind="vendor",
            question=(ask + " The submittal gives the weight in 'tons'; please restate it in kg or lb (a short ton and a tonne differ by about 10%).") if ambiguous else ask,
        ),
        confidence=fv.confidence,
    )


def _missing(base: str, *fvs: FieldValue) -> str:
    if any(fv.status == "conflicting" for fv in fvs):
        return f"{base} (conflicting sourced limits; confirm which applies)"
    bad = [fv for fv in fvs if fv.status == "could_not_read"]
    if bad:
        q = bad[0].evidence[0].quote if bad[0].evidence else ""
        return f"{base} (a line mentions it but it could not be read reliably{': ' + chr(34) + q + chr(34) if q else ''})"
    return base


def _constraint_dict(name: str, fv: FieldValue) -> dict[str, Any]:
    return {"name": FIELD_LABELS.get(name, name), "field": name, "value": fv.value, "unit": fv.unit}


# ----------------------------------------------------------------------- physical
def _native_mass(value: float) -> Decimal:
    mass = Decimal(str(value))
    if not mass.is_finite() or mass < 0:
        raise ValueError("Document-derived masses must be finite and nonnegative.")
    return mass


_SECTIONAL_HINT = re.compile(r"\b(?:section\w*|split\w*|modular|knock\w*|disassembl\w*|segment\w*|in\s+parts|in\s+pieces|"
                             r"shipping\s+(?:group|unit|piece)s?|ships?\s+in\s+\d+|multi-?piece)\b", re.I)
_LIFT_HEADROOM_SPLIT = Decimal("0.2")  # a sectional shipment is mentioned: keep more margin for rigging
_LIFT_HEADROOM = Decimal("0.1")  # single-piece unit: rigging and pallet are small next to the whole-unit weight
_WHOLE_INSTALLATION = re.compile(r"\b(?:install\w*|in-service|in\s+service|operating|net|total|filled|complete|with\s+oil|incl\w*\.?\s+oil)\b", re.I)


def _above_mass(load: Decimal, limit: Decimal) -> bool:
    # Native unit conversion uses floats. Ignore binary roundoff, not a reporting
    # increment or an engineering allowance on the documented limit.
    return load - limit > max(abs(load), abs(limit)) * Decimal("1e-15")


# ---------------------------------------------------------------- free-text dimensions and door openings
_DIM_UNIT = r"(?:mm|cm|m|inches|inch|in|feet|ft|\"|')"
_AXIS_WORD = r"(?:length|width|height|depth|long|wide|high|deep|tall|L|W|H|D)"
_DIM_TRIPLE = re.compile(
    rf"\b(?:overall(?:\s+(?:size|dimensions?))?|dimensions?|size)\b\s*(?:\(\s*[LWHD]\s*[x×]\s*[LWHD]\s*[x×]\s*[LWHD]\s*\))?\s*[:=-]?\s*"
    rf"(?P<a>{U.NUM})\s*(?P<ua>{_DIM_UNIT})?(?:\s*(?P<la>{_AXIS_WORD})\b)?\s*[x×]\s*"
    rf"(?P<b>{U.NUM})\s*(?P<ub>{_DIM_UNIT})?(?:\s*(?P<lb>{_AXIS_WORD})\b)?\s*[x×]\s*"
    rf"(?P<c>{U.NUM})\s*(?P<uc>{_DIM_UNIT})(?:\s*(?P<lc>{_AXIS_WORD})\b)?(?![\w²³/])", re.I)
_AXIS_KIND = {"l": "length", "length": "length", "long": "length", "w": "width", "width": "width", "wide": "width",
              "d": "width", "depth": "width", "deep": "width", "h": "height", "height": "height", "high": "height",
              "tall": "height"}
_DOOR_PAIR = re.compile(
    rf"\b(?:door(?:way)?|landing\s+door|delivery\s+door)(?:\s+(?:opening|clear\s+opening|clear))?\s*[:=-]?\s*"
    rf"(?P<a>{U.NUM})\s*(?P<ua>{_DIM_UNIT})?\s*[x×]\s*(?P<b>{U.NUM})\s*(?P<ub>{_DIM_UNIT})(?![\w²³/])", re.I)


def _unit_mm(number: str, unit: str) -> Optional[float]:
    n = U.parse_number(number)
    return U.length_to_mm(n, unit) if n is not None else None


def _doc_lines(doc: Any):
    for page in doc.pages:
        if page.status == "ok":
            for line in page.text.splitlines():
                yield page.number, line


def _free_text_dimensions(ctx: CaseContext) -> Optional[FieldValue]:
    """Overall L x W x H written as 'Overall 80 in L x 64 in W x 74 in H' or 'Overall 1.70 m x 1.40 m x 2.10 m'.

    Read only when the structured extractor found nothing. Letters or words after the numbers order the axes; without
    them the three values stay unordered, and the checks below then use their conservative unordered rules."""
    doc = ctx.docs.get("alternate")
    if doc is None:
        return None
    found: list[tuple[dict[str, float] | list[float], bool, int, str]] = []
    for page, line in _doc_lines(doc):
        for m in _DIM_TRIPLE.finditer(line):
            unit_c = m["uc"]
            mm = [_unit_mm(m[k], m[f"u{k}"] or unit_c) for k in ("a", "b", "c")]
            if any(v is None or v <= 0 for v in mm):
                return None
            kinds = [_AXIS_KIND.get((m[f"l{k}"] or "").casefold()) for k in ("a", "b", "c")]
            if sorted(k for k in kinds if k) == ["height", "length", "width"]:
                value: Any = {kind: v for kind, v in zip(kinds, mm)}
                found.append((value, True, page, m.group(0)))
            else:
                found.append(({"unordered": sorted(mm)}, False, page, m.group(0)))
    if not found:
        return None
    ref = sorted(found[0][0]["unordered"] if "unordered" in found[0][0] else found[0][0].values())
    for value, _, _, _ in found[1:]:
        other = sorted(value["unordered"] if "unordered" in value else value.values())
        if any(not U.same_number(a, b, rel=5e-3) for a, b in zip(ref, other)):
            return None
    value, ordered, page, quote = found[0]
    ev = _evidence(doc, page, quote)
    if not ev.verified:
        return None
    return FieldValue(field="dimensions_mm", status="documented", value=value, unit="mm",
                      detail={"ordered": ordered, "sorted_mm": ref}, evidence=[ev], confidence=0.7,
                      notes=["read from a free-text dimension line with unit conversion"]
                      + ([] if ordered else ["dimension order (length / width / height) is not labelled"]))


def _free_text_door(ctx: CaseContext) -> Optional[tuple[FieldValue, FieldValue]]:
    """A door opening written as a bare pair ('Door 2,400 mm x 2,600 mm') is read as width x height, the smaller
    figure taken as the width, which is the conservative reading for a unit that must pass upright."""
    doc = ctx.docs.get("logistics")
    if doc is None:
        return None
    pairs = []
    for page, line in _doc_lines(doc):
        for m in _DOOR_PAIR.finditer(line):
            a, b = _unit_mm(m["a"], m["ua"] or m["ub"]), _unit_mm(m["b"], m["ub"])
            if a is None or b is None or a <= 0 or b <= 0:
                return None
            pairs.append((sorted((a, b)), page, m.group(0)))
    if not pairs or any(any(not U.same_number(x, y, rel=5e-3) for x, y in zip(pairs[0][0], other[0])) for other in pairs[1:]):
        return None
    (width, height), page, quote = pairs[0]
    ev = _evidence(doc, page, quote)
    if not ev.verified:
        return None
    note = ["a bare 'A x B' door opening is read as width x height with the smaller figure as the width"]
    return (FieldValue(field="door_width_mm", status="documented", value=round(width, 1), unit="mm", evidence=[ev], confidence=0.7, notes=note),
            FieldValue(field="door_height_mm", status="documented", value=round(height, 1), unit="mm", evidence=[ev], confidence=0.7, notes=note))


def _with_free_text_readings(ctx: CaseContext) -> CaseContext:
    """Fill a constraint or dimension the structured extractor could not read, only from an explicit, unambiguous line."""
    fields = {**ctx.fields}
    constraints = dict(ctx.constraints)
    if ctx.has("alternate") and ctx.f("alternate", "dimensions_mm").status == "not_stated":
        if (dims := _free_text_dimensions(ctx)) is not None:
            fields["alternate"] = {**fields.get("alternate", {}), "dimensions_mm": dims}
    if ctx.has("logistics") and all(constraints[k].status in {"not_stated", "could_not_read"}
                                    for k in ("door_width_mm", "door_height_mm")):
        if (door := _free_text_door(ctx)) is not None:
            constraints["door_width_mm"], constraints["door_height_mm"] = door
    return replace(ctx, fields=fields, constraints=constraints)


# ---------------------------------------------------------------- free-text weights
_WT_UNIT = r"(?:kgs?|lbs?|pounds?|tonnes?|metric\s+tons?|t)"
_WT_TOKEN = re.compile(rf"({U.NUM})\s*({_WT_UNIT})(?![A-Za-z0-9/])", re.I)
_WT_LINE = re.compile(r"\b(?:weigh\w*|wt\.?|mass|ships?\s+at|shipped\s+at)(?![A-Za-z])", re.I)
_WT_PARTIAL = re.compile(
    r"\b(?:section|heaviest|per\s+lift|per\s+section|limit|capacity|rating|crane|rigging|handling|elevator|floor|slab|core|coil|"
    r"tank|radiators?|conservator|cover|bushings?|accessor\w*|oil\s+only|oil\s+weight|weight\s+of\s+oil|volume|"
    r"lifting|jacking|pallet|skid|per\s+axle|per\s+m)\b", re.I)
_WT_SHIPPING = re.compile(r"\b(?:ship\w*|transport\w*|crat\w*|freight|gross)\b", re.I)
_WT_INSTALLED = re.compile(r"\b(?:install\w*|in-service|in\s+service|operating|net|total|filled|complete|with\s+oil|incl\w*\.?\s+oil|"
                           r"including\s+oil|weigh\w*|wt)\b", re.I)


def _free_text_weight(ctx: CaseContext, name: str) -> Optional[FieldValue]:
    """Shipping or installed weight read from a free-text line of the supplier document, with unit conversion.

    Used only when the structured extractor did not document the field. A line quoting the same weight in two units
    ("7,850 lb (3,560 kg)") must agree within 1%; disagreeing tokens or lines are not read (no guess)."""
    doc = ctx.docs.get("alternate")
    if doc is None or name not in {"shipping_total_weight_kg", "total_weight_kg"}:
        return None
    shipping = name == "shipping_total_weight_kg"
    found: list[tuple[float, int, str]] = []
    for page in doc.pages:
        if page.status != "ok":
            continue
        for line in page.text.splitlines():
            if not _WT_LINE.search(line) or _WT_PARTIAL.search(line):
                continue
            if bool(_WT_SHIPPING.search(line)) != shipping:
                continue
            if not shipping and not _WT_INSTALLED.search(line):
                continue
            kgs = []
            for m in _WT_TOKEN.finditer(line):
                num = U.parse_number(m.group(1))
                kg = U.weight_to_kg(num, m.group(2).lower()) if num is not None else None
                if kg is not None and kg > 0:
                    kgs.append(kg)
            if not kgs:
                continue
            if max(kgs) - min(kgs) > 0.01 * max(kgs):
                return None
            found.append((kgs[0], page.number, line.strip()))
    if not found:
        return None
    if max(v for v, _, _ in found) - min(v for v, _, _ in found) > 0.01 * max(v for v, _, _ in found):
        return None
    value, page_no, quote = found[0]
    ev = Evidence(document=doc.name, role="alternate", revision=doc.revision or doc.text_revision, sha256=doc.sha256,
                  page=page_no, quote=quote)
    return FieldValue(field=name, status="documented", value=round(value, 3), unit="kg", evidence=[ev], confidence=0.7,
                      notes=["read from a free-text weight line with unit conversion"])


def _weight_field(ctx: CaseContext, name: str) -> FieldValue:
    fv = ctx.f("alternate", name)
    if fv.status == "documented" and name in {"shipping_total_weight_kg", "total_weight_kg"}:
        for ev in fv.evidence:
            kgs = [kg for m in _WT_TOKEN.finditer(ev.quote)
                   for kg in [U.weight_to_kg(U.parse_number(m.group(1)) or 0.0, m.group(2).lower())] if kg]
            if len(kgs) > 1 and max(kgs) - min(kgs) > 0.01 * max(kgs):
                # One line states the weight in two units that disagree: neither reading is reliable.
                return fv.model_copy(update={
                    "status": "conflicting", "value": None,
                    "detail": {"candidates": [{"value": round(k, 1), "page": ev.page} for k in kgs]},
                    "notes": [*fv.notes, "the units quoted on one line disagree"]})
    if fv.status in {"not_stated", "could_not_read"}:
        alt = _free_text_weight(ctx, name)
        if alt is not None:
            return alt
    return fv


def disposition_for(findings: list[Finding], missing: list[str], needs_human: list[str]) -> tuple[str, list[str]]:
    """Overall screen disposition. "clear" needs every finding cleared with cited requirement and supplier evidence."""
    if any(f.label == "conclusive" for f in findings):
        return "not_clear", []
    cited = [f.key for f in findings if f.label == "cleared" and f.requirement_evidence and f.supplier_evidence]
    if findings and not missing and not needs_human and len(cited) == len(findings):
        return "clear", cited
    return "needs_review", cited


def _sectional_shipment_hint(ctx: CaseContext) -> bool:
    """True when the supplier document mentions shipping sections, splits or modules (so a total may not be one lift)."""
    doc = ctx.docs.get("alternate")
    if doc is None:
        return False
    return any(_SECTIONAL_HINT.search(page.text) for page in doc.pages if page.status == "ok")


def _elevator(ctx: CaseContext, missing: list[str]) -> Optional[Finding]:
    """A section under the elevator limit clears only when gross load is known and consistent."""
    cap = ctx.constraints["elevator_capacity_kg"]
    if cap.status != "documented":
        missing.append(_missing("freight elevator capacity (needed to check the heaviest transported section)", cap))
        return None
    hv = ctx.f("alternate", "heaviest_transport_weight_kg")
    ship_total = _weight_field(ctx, "shipping_total_weight_kg")
    total = _weight_field(ctx, "total_weight_kg")
    handling, gross = ctx.constraints["handling_load_kg"], ctx.constraints["gross_lift_kg"]
    cap_kg = float(cap.value)
    native_limit = _native_mass(cap_kg)
    cdict = _constraint_dict("elevator_capacity_kg", cap)
    ask_gross = (f"Please state the complete gross weight of each lift, including rigging, pallets and handling equipment (or the weight of all additional payload). "
                 f"The freight elevator limit is {U.fmt(cap_kg)} kg.")
    bounded = False
    headroom_share = _LIFT_HEADROOM_SPLIT
    section = hv
    if hv.status != "documented":
        bound = ship_total if ship_total.status == "documented" else total if total.status == "documented" else None
        if bound is None:
            return _gap_finding(ctx, "weight:elevator", "physical", hv, "Heaviest shipping section",
                                f"Please state the shipping sections and the weight of each. The freight elevator limit is {U.fmt(cap_kg)} kg.")
        # A bare "Weight: N kg" on a datasheet with no mention of sections or splits is the weight of the single unit.
        # A figure labelled "total"/"installed"/"filled" is a whole-installation weight that may ship in pieces.
        single_piece = (bound is total and not _sectional_shipment_hint(ctx)
                        and not any(_WHOLE_INSTALLATION.search(ev.quote) for ev in bound.evidence))
        if _above_mass(_native_mass(bound.value), native_limit) and (bound is ship_total or single_piece):
            excess = float(_native_mass(bound.value) - native_limit)
            return Finding(
                key="weight:elevator", topic="physical", label="conclusive",
                title="Shipping weight exceeds the freight elevator limit",
                summary=(f"The submittal states a {'shipping' if bound is ship_total else 'whole-unit'} weight of {U.fmt(float(bound.value))} kg ({_page_ref(bound.evidence)}) and no lighter "
                         f"shipping sections or split; the freight elevator is limited to {U.fmt(cap_kg)} kg, {U.fmt(excess)} kg less, before any rigging. "
                         f"As described it cannot use this elevator; only a documented split into lighter lifts or another route changes that."),
                constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=bound.evidence,
                formula=f"{U.fmt(float(bound.value))} kg > {U.fmt(cap_kg)} kg",
                computed={"total_kg": float(bound.value), "limit_kg": cap_kg, "excess_kg": excess},
                follow_up=FollowUp(kind="route", question=f"The unit ships at {U.fmt(float(bound.value))} kg but the freight elevator limit is {U.fmt(cap_kg)} kg. Can it ship in lifts no heavier than {U.fmt(cap_kg)} kg gross, or is another documented route (crane, hatch) available?"),
                confidence=bound.confidence)
        if _above_mass(_native_mass(bound.value), native_limit):
            return Finding(
                key="weight:elevator", topic="physical", label="not_stated",
                title="Shipping split not stated; total weight exceeds the elevator limit",
                summary=f"The submittal states a total of {U.fmt(float(bound.value))} kg ({_page_ref(bound.evidence)}) but no shipping sections. If it ships whole it exceeds the {U.fmt(cap_kg)} kg elevator limit; if it ships in lighter sections it may not.",
                constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=bound.evidence,
                computed={"total_kg": float(bound.value), "limit_kg": cap_kg},
                follow_up=FollowUp(kind="vendor", question=f"Please state the shipping sections and the weight of each. The freight elevator limit is {U.fmt(cap_kg)} kg and the stated total is {U.fmt(float(bound.value))} kg."),
                confidence=bound.confidence)
        section, bounded = bound, True
        headroom_share = _LIFT_HEADROOM if single_piece else _LIFT_HEADROOM_SPLIT
    ev = section.evidence + handling.evidence + gross.evidence
    conf = _min_conf(section, cap)
    native_section = _native_mass(section.value)
    if native_section == 0 or native_limit == 0:
        raise ValueError("Section mass and elevator limit must both be positive.")
    summed_gross = native_section + _native_mass(handling.value) if handling.status == "documented" else None
    declared_gross = _native_mass(gross.value) if gross.status == "documented" else None
    native_gross = None
    # Compare document-derived quantities before reporting precision or the
    # standalone API's three-decimal validation can affect reconciliation.
    if declared_gross is not None and (
        _above_mass(native_section, declared_gross)
        or (summed_gross is not None and _above_mass(max(summed_gross, declared_gross), min(summed_gross, declared_gross)))
    ):
        status = "needs_review"
    else:
        stated_loads = [mass for mass in (summed_gross, declared_gross) if mass is not None]
        if stated_loads:
            native_gross = max(stated_loads)
        load = native_section if native_gross is None else max(native_section, native_gross)
        if _above_mass(load, native_limit):
            status = "exceeds_limit"
        else:
            status = "needs_data" if native_gross is None else "within_weight_limit"
    comp = {"section_kg": float(native_section), "limit_kg": cap_kg, "gross_kg": float(native_gross) if native_gross is not None else None, "bounded_by_total": bounded}
    scope = "Clears the weight on this one lift only: the route, turns and installation are checked separately."
    if bounded and status == "needs_data" and native_section <= native_limit * (1 - headroom_share):
        headroom = float(native_limit - native_section)
        return Finding(
            key="weight:elevator", topic="physical", label="cleared",
            title="Whole-unit weight leaves ample headroom under the freight elevator limit",
            summary=(f"The whole unit weighs {U.fmt(float(section.value))} kg ({_page_ref(ev)}), so no section can be heavier; the limit is {U.fmt(cap_kg)} kg, "
                     f"leaving {U.fmt(headroom)} kg ({headroom / cap_kg:.0%}) for rigging and handling equipment, which are not documented."),
            constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=ev,
            formula=f"{U.fmt(float(section.value))} kg ≤ {U.fmt(cap_kg)} kg × {1 - headroom_share:.0%}", computed=comp,
            scope_note=scope + f" Cleared on a headroom basis: the whole-unit weight is within {1 - headroom_share:.0%} of the limit, with no gross lift stated.",
            confidence=min(conf, 0.7))
    if status == "exceeds_limit":
        load_txt = U.fmt(float(load))
        limit_txt = U.fmt(cap_kg)
        section_txt = U.fmt(float(native_section))
        if load_txt == limit_txt:
            load_txt = format(load.normalize(), ",f")
            limit_txt = format(native_limit.normalize(), ",f")
            if _above_mass(native_section, native_limit):
                section_txt = format(native_section.normalize(), ",f")
        gross_txt = f" With rigging and handling the gross lift is {load_txt} kg." if native_gross is not None and not _above_mass(native_section, native_limit) else ""
        return Finding(
            key="weight:elevator", topic="physical", label="conclusive",
            title="Transported weight exceeds the freight elevator limit",
            summary=f"The heaviest shipping section is {section_txt} kg ({_page_ref(section.evidence)}); the freight elevator is limited to {limit_txt} kg.{gross_txt} The elevator route fails.",
            constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=ev,
            formula=f"{load_txt} kg > {limit_txt} kg",
            computed={**comp, "excess_kg": float(load - native_limit)},
            follow_up=FollowUp(kind="route", question=f"The lift weighs {load_txt} kg but the freight elevator limit is {limit_txt} kg. Can the unit ship in lifts no heavier than {limit_txt} kg gross, or is another documented route available?"),
            confidence=conf)
    if status == "within_weight_limit":
        note = scope + (" Bounded by the stated total weight, not by a stated shipping split." if bounded else "")
        return Finding(
            key="weight:elevator", topic="physical", label="cleared",
            title="Gross lift is within the freight elevator limit",
            summary=f"Section {U.fmt(float(section.value))} kg plus handling gives a gross lift of {U.fmt(float(native_gross))} kg ({_page_ref(ev)}); the limit is {U.fmt(cap_kg)} kg.",
            constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=ev,
            formula=f"{U.fmt(float(native_gross))} kg ≤ {U.fmt(cap_kg)} kg", computed=comp, scope_note=note,
            confidence=min(conf, 0.8 if bounded else 0.95))
    if status == "needs_review":
        return Finding(
            key="weight:elevator", topic="physical", label="not_stated",
            title="Weight records for the lift disagree",
            summary="The documented gross weight does not reconcile with the section weight and the stated additional payload.",
            constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=ev,
            computed={**comp, "declared_gross_kg": float(declared_gross),
                      "section_plus_payload_kg": float(summed_gross) if summed_gross is not None else None},
            follow_up=FollowUp(kind="vendor", question="Please reconcile the gross weight of the lift with the section weight and the weight of rigging and handling equipment."),
            confidence=0.0)
    return Finding(
        key="weight:elevator", topic="physical", label="not_stated",
        title="Section is under the elevator limit, but the gross lift is not known",
        summary=f"The section is {U.fmt(float(section.value))} kg ({_page_ref(section.evidence)}), under the {U.fmt(cap_kg)} kg limit, but a section alone cannot clear a lift: rigging, pallets and handling equipment are not documented.",
        constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=ev, computed=comp,
        follow_up=FollowUp(kind="vendor", question=ask_gross), confidence=conf)


def _footprint_bounds(dims: FieldValue) -> Optional[tuple[float, float, bool]]:
    """(min_area_m2, max_area_m2, ordered)."""
    v = dims.value
    if dims.status != "documented":
        return None
    if "unordered" in v:
        d = sorted(v["unordered"])
        return (d[0] * d[1] / 1e6, d[1] * d[2] / 1e6, False)
    a = v["length"] * v["width"] / 1e6
    return (a, a, True)


def _slab(ctx: CaseContext, missing: list[str]) -> Optional[Finding]:
    lim = ctx.constraints["slab_limit_kg_m2"]
    if lim.status != "documented":
        if lim.status == "not_stated":
            return None  # no floor limit was supplied: weight per area was not requested (reported as a limitation)
        missing.append(_missing("floor loading limit (needed to check weight per area)", lim))
        return None
    total = _weight_field(ctx, "total_weight_kg")
    dims = ctx.f("alternate", "dimensions_mm")
    cdict = _constraint_dict("slab_limit_kg_m2", lim)
    if total.status != "documented":
        return _gap_finding(ctx, "weight:slab", "physical", total, "Total weight",
                            f"Please state the total in-service weight (including oil/coolant) so it can be checked against the {U.fmt(float(lim.value))} kg/m² floor limit.")
    fb = _footprint_bounds(dims)
    if fb is None:
        return _gap_finding(ctx, "weight:slab", "physical", dims, "Overall dimensions",
                            "Please state the overall length and width (footprint) so floor loading can be checked.")
    w, limit = float(total.value), float(lim.value)
    lo_area, hi_area, ordered = fb
    p_hi = w / lo_area  # highest possible average pressure
    p_lo = w / hi_area
    conf = _min_conf(total, dims, lim)
    ev = total.evidence + dims.evidence
    if p_lo > limit:
        return Finding(
            key="weight:slab", topic="physical", label="conclusive",
            title="Average floor pressure exceeds the floor loading limit",
            summary=f"{U.fmt(w)} kg over the stated footprint gives about {U.fmt(p_lo, 0)} kg/m², above the {U.fmt(limit)} kg/m² limit. Concentrated loads under skids would be higher still.",
            constraint=cdict, requirement_evidence=lim.evidence, supplier_evidence=ev,
            formula=f"{U.fmt(w)} kg / {U.fmt(hi_area, 2)} m² = {U.fmt(p_lo, 0)} kg/m² > {U.fmt(limit)} kg/m²",
            computed={"pressure_kg_m2": round(p_lo, 1), "limit_kg_m2": limit},
            follow_up=FollowUp(kind="vendor", question=f"The unit's average floor pressure is about {U.fmt(p_lo, 0)} kg/m² against a {U.fmt(limit)} kg/m² limit. Please confirm whether a spreader frame or alternative support is documented."),
            confidence=conf,
        )
    if p_hi <= limit:
        return Finding(
            key="weight:slab", topic="physical", label="cleared",
            title="Average floor pressure is within the floor loading limit",
            summary=f"{U.fmt(w)} kg over the stated footprint is at most about {U.fmt(p_hi, 0)} kg/m², within the {U.fmt(limit)} kg/m² limit.",
            constraint=cdict, requirement_evidence=lim.evidence, supplier_evidence=ev,
            formula=f"{U.fmt(w)} kg / {U.fmt(lo_area, 2)} m² = {U.fmt(p_hi, 0)} kg/m² ≤ {U.fmt(limit)} kg/m²",
            computed={"pressure_kg_m2": round(p_hi, 1), "limit_kg_m2": limit},
            scope_note="Clears the average floor pressure only. Concentrated loads under skids or rails are not assessed.",
            confidence=conf,
        )
    return Finding(
        key="weight:slab", topic="physical", label="not_stated",
        title="Dimension order not labelled; floor pressure cannot be concluded",
        summary="The overall dimensions are not labelled length / width / height, and the floor result depends on which two form the footprint.",
        constraint=cdict, requirement_evidence=lim.evidence, supplier_evidence=ev,
        follow_up=FollowUp(kind="vendor", question="Please label the overall dimensions as length, width and height (or give the footprint) so floor loading can be checked."),
        confidence=conf,
    )


def _door(ctx: CaseContext, missing: list[str]) -> Optional[Finding]:
    dw, dh = ctx.constraints["door_width_mm"], ctx.constraints["door_height_mm"]
    if dw.status != "documented" or dh.status != "documented":
        missing.append(_missing("door clear width and height (needed to check overall dimensions)", dw, dh))
        return None
    dims = ctx.f("alternate", "dimensions_mm")
    cdict = {"name": "Door opening (width × height)", "field": "door_width_mm/door_height_mm", "value": [dw.value, dh.value], "unit": "mm"}
    if dims.status != "documented":
        return _gap_finding(ctx, "dims:door", "physical", dims, "Overall dimensions",
                            f"Please state the overall length, width and height. The delivery door opening is {U.fmt(float(dw.value))} × {U.fmt(float(dh.value))} mm.")
    W, H = float(dw.value), float(dh.value)
    v = dims.value
    conf = _min_conf(dims, dw, dh)
    ev = dw.evidence + dh.evidence
    if "unordered" in v:
        a, b, c = sorted(v["unordered"])
        fits_any = (a <= min(W, H)) and (b <= max(W, H))
        if not fits_any:
            return Finding(
                key="dims:door", topic="physical", label="conclusive",
                title="Overall dimensions cannot pass the door opening in any orientation",
                summary=f"The two smallest dimensions are {U.fmt(a)} × {U.fmt(b)} mm; the door opening is {U.fmt(W)} × {U.fmt(H)} mm.",
                constraint=cdict, requirement_evidence=ev, supplier_evidence=dims.evidence,
                formula=f"{U.fmt(a)} × {U.fmt(b)} mm does not fit {U.fmt(W)} × {U.fmt(H)} mm",
                computed={"smallest_cross_section_mm": [a, b], "door_mm": [W, H]},
                follow_up=FollowUp(kind="vendor", question=f"The unit's smallest cross-section is {U.fmt(a)} × {U.fmt(b)} mm against a {U.fmt(W)} × {U.fmt(H)} mm door. Can it ship in sections that pass?"),
                confidence=conf,
            )
        return Finding(
            key="dims:door", topic="physical", label="cleared",
            title="Overall dimensions can pass the door opening",
            summary=f"Its two smallest dimensions ({U.fmt(a)} × {U.fmt(b)} mm) fit the {U.fmt(W)} × {U.fmt(H)} mm door opening in some orientation.",
            constraint=cdict, requirement_evidence=ev, supplier_evidence=dims.evidence,
            computed={"smallest_cross_section_mm": [a, b], "door_mm": [W, H]},
            scope_note="Clears this door only, and only if the unit may be moved in the orientation that fits (dimension order is not labelled). Turns, corridors and installation are not assessed.",
            confidence=min(conf, 0.7),
        )
    cw, ch = min(v["length"], v["width"]), v["height"]
    if cw <= W and ch <= H:
        return Finding(
            key="dims:door", topic="physical", label="cleared",
            title="Overall dimensions pass the door opening upright",
            summary=f"Upright cross-section {U.fmt(cw)} × {U.fmt(ch)} mm fits the {U.fmt(W)} × {U.fmt(H)} mm door opening.",
            constraint=cdict, requirement_evidence=ev, supplier_evidence=dims.evidence,
            formula=f"{U.fmt(cw)} ≤ {U.fmt(W)} and {U.fmt(ch)} ≤ {U.fmt(H)}", computed={"cross_section_mm": [cw, ch], "door_mm": [W, H]},
            scope_note="Clears this door only. Turns, corridors and installation are not assessed.", confidence=conf,
        )
    tilt_ok = sorted([v["length"], v["width"], v["height"]])
    could_tilt = tilt_ok[0] <= min(W, H) and tilt_ok[1] <= max(W, H)
    extra = " It would pass only if laid on its side, which the submittal does not state is permitted." if could_tilt else ""
    return Finding(
        key="dims:door", topic="physical", label="conclusive",
        title="Overall dimensions do not pass the door opening upright",
        summary=f"Upright cross-section {U.fmt(cw)} × {U.fmt(ch)} mm does not fit the {U.fmt(W)} × {U.fmt(H)} mm door opening.{extra}",
        constraint=cdict, requirement_evidence=ev, supplier_evidence=dims.evidence,
        formula=f"{U.fmt(cw)} × {U.fmt(ch)} mm vs {U.fmt(W)} × {U.fmt(H)} mm", computed={"cross_section_mm": [cw, ch], "door_mm": [W, H], "passes_if_tilted": could_tilt},
        follow_up=FollowUp(kind="vendor", question=f"The unit's upright cross-section is {U.fmt(cw)} × {U.fmt(ch)} mm against a {U.fmt(W)} × {U.fmt(H)} mm door. Can it be tilted or shipped in sections that pass?"),
        confidence=conf,
    )


def _ceiling(ctx: CaseContext, missing: list[str]) -> Optional[Finding]:
    cl = ctx.constraints["ceiling_clearance_mm"]
    if cl.status != "documented":
        if cl.status == "conflicting":
            missing.append(_missing("overhead clearance (needed to check height)", cl))
        return None  # optional constraint unless there is evidence of a conflict
    dims = ctx.f("alternate", "dimensions_mm")
    cdict = _constraint_dict("ceiling_clearance_mm", cl)
    if dims.status != "documented":
        return _gap_finding(ctx, "dims:ceiling", "physical", dims, "Overall dimensions",
                            f"Please state the overall height. The room's overhead clearance is {U.fmt(float(cl.value))} mm.")
    v = dims.value
    limit = float(cl.value)
    conf = _min_conf(dims, cl)
    if "unordered" in v:
        mx = max(v["unordered"])
        if mx <= limit:
            return Finding(key="dims:ceiling", topic="physical", label="cleared", title="Largest dimension is within the overhead clearance",
                           summary=f"Even the largest dimension ({U.fmt(mx)} mm) is within the {U.fmt(limit)} mm overhead clearance.",
                           constraint=cdict, requirement_evidence=cl.evidence, supplier_evidence=dims.evidence,
                           scope_note="Clears overhead clearance only.", confidence=conf)
        return Finding(key="dims:ceiling", topic="physical", label="not_stated", title="Height not labelled; overhead clearance cannot be concluded",
                       summary="The dimensions are not labelled, and the largest dimension exceeds the overhead clearance.",
                       constraint=cdict, requirement_evidence=cl.evidence, supplier_evidence=dims.evidence,
                       follow_up=FollowUp(kind="vendor", question="Please label the overall dimensions (length, width, height)."), confidence=conf)
    h = float(v["height"])
    if h > limit:
        return Finding(key="dims:ceiling", topic="physical", label="conclusive", title="Unit height exceeds the overhead clearance",
                       summary=f"Unit height {U.fmt(h)} mm exceeds the {U.fmt(limit)} mm overhead clearance.",
                       constraint=cdict, requirement_evidence=cl.evidence, supplier_evidence=dims.evidence,
                       formula=f"{U.fmt(h)} mm > {U.fmt(limit)} mm", computed={"height_mm": h, "limit_mm": limit},
                       follow_up=FollowUp(kind="vendor", question=f"The unit is {U.fmt(h)} mm tall against {U.fmt(limit)} mm overhead clearance. Can the height be reduced or the unit shipped differently?"),
                       confidence=conf)
    return Finding(key="dims:ceiling", topic="physical", label="cleared", title="Unit height is within the overhead clearance",
                   summary=f"Unit height {U.fmt(h)} mm is within the {U.fmt(limit)} mm overhead clearance.",
                   constraint=cdict, requirement_evidence=cl.evidence, supplier_evidence=dims.evidence,
                   formula=f"{U.fmt(h)} mm ≤ {U.fmt(limit)} mm", scope_note="Clears overhead clearance only.", confidence=conf)


def _heat(ctx: CaseContext, missing: list[str]) -> Optional[Finding]:
    cap = ctx.constraints["cooling_capacity_kw"]
    heat = ctx.f("alternate", "heat_loss_kw")
    if cap.status != "documented":
        if heat.status == "documented":
            missing.append(_missing("room cooling capacity (needed to check the alternate's heat loss)", cap))
        return None
    cdict = _constraint_dict("cooling_capacity_kw", cap)
    if heat.status != "documented":
        gap = _gap_finding(ctx, "heat:cooling", "physical", heat, "Heat loss",
                           f"Please state the total heat loss / heat rejection at rated load. The documented cooling allowance is {U.fmt(float(cap.value))} kW.")
        return gap.model_copy(update={"constraint": cdict, "requirement_evidence": cap.evidence})
    h, c = float(heat.value), float(cap.value)
    conf = _min_conf(heat, cap)
    if h > c:
        return Finding(key="heat:cooling", topic="physical", label="conclusive", title="Heat loss exceeds the documented cooling allowance",
                       summary=f"The alternate's heat loss is {U.fmt(h)} kW ({_page_ref(heat.evidence)}); the documented cooling allowance is {U.fmt(c)} kW.",
                       constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=heat.evidence,
                       formula=f"{U.fmt(h)} kW > {U.fmt(c)} kW",
                       follow_up=FollowUp(kind="vendor", question=f"The alternate rejects {U.fmt(h)} kW against a {U.fmt(c)} kW cooling allowance. Is a lower-loss option available?"),
                       confidence=conf)
    return Finding(key="heat:cooling", topic="physical", label="cleared", title="Heat loss is within the documented cooling allowance",
                   summary=f"The alternate's heat loss is {U.fmt(h)} kW; the documented cooling allowance is {U.fmt(c)} kW.",
                   constraint=cdict, requirement_evidence=cap.evidence, supplier_evidence=heat.evidence,
                   formula=f"{U.fmt(h)} kW ≤ {U.fmt(c)} kW", scope_note="Clears the documented allowance only; other heat sources in the room are not assessed.", confidence=conf)


# ----------------------------------------------------------------------- electrical / specification
def _baseline_evidence(ref, spec) -> list:
    """The baseline's own citation, plus the buyer specification's when it also documents that quantity: the buyer's
    requirement and the original equipment are independent sources and a reviewer needs to see both."""
    out = list(ref.evidence)
    if spec is not ref and spec.status == "documented":
        seen = {(e.document, e.page, e.quote) for e in out}
        out += [e for e in spec.evidence if (e.document, e.page, e.quote) not in seen]
    return out


def _reactance(ctx: CaseContext) -> Optional[Finding]:
    if ctx.equipment_type == "switchgear":
        return None
    gen = ctx.equipment_type == "generator"
    name = "xd_subtransient_pct" if gen else "impedance_pct"
    what = "Subtransient reactance Xd''" if gen else "Impedance (%Z)"
    key = "electrical:reactance" if gen else "electrical:impedance"
    spec, orig, alt = ctx.f("spec", name), ctx.f("original", name), ctx.f("alternate", name)
    if alt.status != "documented":
        if alt.status == "not_stated":
            unresolved_refs = [(role, ref) for role, ref in (("spec", spec), ("original", orig))
                               if ref.status in {"conflicting", "could_not_read"}]
            if unresolved_refs:
                issues = "; ".join(
                    f"{ctx.docs[role].name}: {'conflicting values' if ref.status == 'conflicting' else 'could not read the value'}"
                    for role, ref in unresolved_refs
                )
                return Finding(
                    key=key, topic="electrical", label="needs_engineer",
                    title=f"{what}: reference evidence needs review",
                    summary=f"The alternate does not state {_lc(what)}, and the reference could not be established ({issues}).",
                    requirement_evidence=[e for _, ref in unresolved_refs for e in ref.evidence],
                    follow_up=FollowUp(
                        kind="engineer",
                        question=f"Resolve the reference {_lc(what)} ({issues}) and obtain the alternate's cited value before selecting it.",
                    ),
                    confidence=0.0,
                )
        if ctx.equipment_type == "unknown" and spec.status != "documented" and orig.status != "documented":
            return None
        ref_txt = ""
        ref = orig if orig.status == "documented" else spec
        if ref.status == "documented":
            ref_txt = f" The baseline is {U.fmt(float(ref.value))}%."
        return _gap_finding(
            ctx, key, "electrical", alt, what,
            f"Please state the {_lc(what)} of the alternate at rated kVA and reference temperature, with the page it appears on.{ref_txt}",
        )
    ref, ref_src = (orig, "original equipment") if orig.status == "documented" else (spec, "specification")
    a = float(alt.value)
    if ref.status != "documented":
        return Finding(
            key=key, topic="electrical", label="needs_engineer",
            title=f"{what} stated; no baseline to compare",
            summary=f"The alternate states {U.fmt(a)}% ({_page_ref(alt.evidence)}), but neither the specification nor the original equipment documents give a baseline. Engineer review needed.",
            supplier_evidence=alt.evidence,
            follow_up=FollowUp(kind="engineer", question=f"The alternate's {_lc(what)} is {U.fmt(a)}% ({_page_ref(alt.evidence)}). No baseline value was provided. Please confirm it against the impedance used in the short-circuit, coordination and arc-flash studies."),
            confidence=alt.confidence,
        )
    r = float(ref.value)
    if U.same_number(a, r, rel=1e-3):
        tol0 = (spec.detail or {}).get("tolerance_pct") if isinstance(spec.detail, dict) and spec.status == "documented" else None
        if tol0 is not None and ref is orig and not gen:
            s0 = float(spec.value)
            if not (s0 * (1 - tol0 / 100) - 1e-9 <= a <= s0 * (1 + tol0 / 100) + 1e-9):
                return Finding(
                    key=key, topic="electrical", label="needs_engineer",
                    title=f"{what} matches the original but is outside the specification's band: engineer review needed",
                    summary=f"The alternate's {_lc(what)} ({U.fmt(a)}%) equals the original equipment's, but the specification asks for {U.fmt(s0)}% ±{U.fmt(tol0)}%.",
                    requirement_evidence=spec.evidence, supplier_evidence=alt.evidence,
                    follow_up=FollowUp(kind="engineer", question=f"The alternate's {_lc(what)} ({U.fmt(a)}%) is outside the specified {U.fmt(s0)}% ±{U.fmt(tol0)}% band, as is the original's. Please confirm this is accepted."),
                    confidence=_min_conf(alt, spec))
        return None
    direction = "lower" if a < r else "higher"
    tol = (spec.detail or {}).get("tolerance_pct") if isinstance(spec.detail, dict) and spec.status == "documented" else None
    band = ""
    if tol is not None and spec.status == "documented":
        s = float(spec.value)
        within = s * (1 - tol / 100) <= a <= s * (1 + tol / 100)
        band = f" The alternate is {'within' if within else 'outside'} the specification's ±{U.fmt(tol)}% band around {U.fmt(s)}%."
    effects = (
        "Available fault current at the transformer secondary rises and downstream interrupting ratings may need re-checking; arc-flash clearing times may change."
        if (a < r and not gen)
        else "Available fault current at the transformer secondary falls, but protective-device clearing time (and so arc-flash energy) can still increase."
        if not gen
        else "Generator fault contribution and coordination inputs change."
    )
    return Finding(
        key=key, topic="electrical", label="needs_engineer",
        title=f"{what} changed: engineer review needed",
        summary=f"{what} changed from {U.fmt(r)}% ({ref_src}) to {U.fmt(a)}% ({_page_ref(alt.evidence)}), a {direction} value.{band} {effects} Pharos issues no electrical clearance.",
        requirement_evidence=_baseline_evidence(ref, spec), supplier_evidence=alt.evidence,
        formula="I_sc (infinite source, at the secondary) ∝ 1 / %Z" if not gen else None,
        computed={"baseline_pct": r, "alternate_pct": a, "ratio_alternate_to_baseline": round(a / r, 4), "direction": direction},
        follow_up=FollowUp(
            kind="engineer",
            question=(
                f"The alternate {'generator' if gen else 'transformer'}'s {_lc(what)} changed from {U.fmt(r)}% ({ref_src}) to {U.fmt(a)}% ({_page_ref(alt.evidence)}). "
                f"Please confirm whether the protection-coordination, short-circuit and arc-flash studies must be re-run, and which downstream buses need their equipment ratings re-checked."
            ),
        ),
        confidence=_min_conf(alt, ref),
    )


def _spec_findings(ctx: CaseContext) -> list[Finding]:
    out: list[Finding] = []
    spec_present = ctx.has("spec")
    if not spec_present:
        return out
    # rated kVA
    s, a = ctx.f("spec", "rated_kva"), ctx.f("alternate", "rated_kva")
    if s.status == "documented":
        if a.status != "documented":
            out.append(_gap_finding(ctx, "spec:kva", "specification", a, "Rated power (kVA)", f"Please state the rated kVA of the alternate. The specification requires {U.fmt(float(s.value))} kVA."))
        else:
            sv, av = float(s.value), float(a.value)
            if spec_deviation(s, a):
                below = av < sv
                if below or s.qualifier == "max":
                    out.append(Finding(
                        key="spec:kva", topic="specification", label="conclusive",
                        title="Alternate rating breaks the specified kVA",
                        summary=f"The alternate is rated {U.fmt(av)} kVA ({_page_ref(a.evidence)}); the specification requires {'at least ' if s.qualifier == 'min' else ''}{U.fmt(sv)} kVA ({_page_ref(s.evidence)}).",
                        requirement_evidence=s.evidence, supplier_evidence=a.evidence,
                        formula=f"{U.fmt(av)} kVA vs {U.fmt(sv)} kVA", computed={"specified_kva": sv, "alternate_kva": av},
                        follow_up=FollowUp(kind="vendor", question=f"The specification requires {U.fmt(sv)} kVA but the alternate is rated {U.fmt(av)} kVA. Please confirm the offered rating or withdraw the alternate."),
                        confidence=_min_conf(s, a)))
                else:
                    out.append(Finding(
                        key="spec:kva", topic="specification", label="needs_engineer",
                        title="Alternate rating differs from the specified kVA",
                        summary=f"The alternate is rated {U.fmt(av)} kVA; the specification states {U.fmt(sv)} kVA. A different rating changes the study inputs.",
                        requirement_evidence=s.evidence, supplier_evidence=a.evidence, computed={"specified_kva": sv, "alternate_kva": av},
                        follow_up=FollowUp(kind="engineer", question=f"The alternate is rated {U.fmt(av)} kVA against a specified {U.fmt(sv)} kVA. Please confirm whether it is acceptable and which studies it affects."),
                        confidence=_min_conf(s, a)))
    # voltages
    for fname, label_txt in (("primary_voltage_v", "primary"), ("secondary_voltage_v", "secondary")):
        s, a = ctx.f("spec", fname), ctx.f("alternate", fname)
        if s.status != "documented":
            continue
        if a.status != "documented":
            out.append(_gap_finding(ctx, f"spec:{label_txt}_voltage", "specification", a, f"{label_txt.capitalize()} voltage",
                                    f"Please state the alternate's {label_txt} voltage. The specification requires {U.fmt(float(s.value))} V."))
        elif not U.same_number(float(s.value), float(a.value), rel=1e-3):
            out.append(Finding(
                key=f"spec:{label_txt}_voltage", topic="specification", label="conclusive",
                title=f"Alternate {label_txt} voltage differs from the specification",
                summary=f"The alternate's {label_txt} voltage is {U.fmt(float(a.value))} V ({_page_ref(a.evidence)}); the specification requires {U.fmt(float(s.value))} V ({_page_ref(s.evidence)}).",
                requirement_evidence=s.evidence, supplier_evidence=a.evidence,
                formula=f"{U.fmt(float(a.value))} V ≠ {U.fmt(float(s.value))} V",
                follow_up=FollowUp(kind="vendor", question=f"The specification requires {U.fmt(float(s.value))} V {label_txt} but the alternate is {U.fmt(float(a.value))} V. Please confirm."),
                confidence=_min_conf(s, a)))
    # winding configuration
    ref = ctx.f("original", "winding_config")
    ref_src = "original equipment"
    if ref.status != "documented":
        ref, ref_src = ctx.f("spec", "winding_config"), "specification"
    a = ctx.f("alternate", "winding_config")
    if ref.status == "documented":
        if a.status != "documented":
            out.append(_gap_finding(ctx, "spec:winding", "specification", a, "Winding configuration",
                                    f"Please state the alternate's winding configuration / vector group. The baseline is {ref.value}."))
        elif str(ref.value) == str(a.value) and _clock(ref) is not None and _clock(a) is not None and _clock(ref) != _clock(a):
            out.append(Finding(
                key="spec:winding", topic="specification", label="needs_engineer",
                title="Vector group clock position changed: engineer review needed",
                summary=f"The vector group changed from {_raw(ref)} to {_raw(a)} ({_page_ref(a.evidence)}): same winding family, different phase displacement ({_clock(ref) * 30} deg to {_clock(a) * 30} deg). Paralleling and protection assumptions may change.",
                requirement_evidence=ref.evidence, supplier_evidence=a.evidence,
                follow_up=FollowUp(kind="engineer", question=f"The alternate's vector group is {_raw(a)} against {_raw(ref)} ({ref_src}). Please confirm the phase displacement is acceptable for paralleling, protection and downstream equipment."),
                confidence=_min_conf(ref, a)))
        elif str(ref.value) != str(a.value):
            out.append(Finding(
                key="spec:winding", topic="specification", label="needs_engineer",
                title="Winding configuration changed: engineer review needed",
                summary=f"The winding configuration changed from {ref.value} ({ref_src}) to {a.value} ({_page_ref(a.evidence)}). Grounding, protection and paralleling assumptions may change.",
                requirement_evidence=ref.evidence, supplier_evidence=a.evidence,
                follow_up=FollowUp(kind="engineer", question=f"The alternate's winding configuration is {a.value} against {ref.value} ({ref_src}). Please confirm grounding, protection and paralleling are unaffected."),
                confidence=_min_conf(ref, a)))
    return out


def _unanchored_reactance_gap(ctx: CaseContext, finding: Finding) -> bool:
    if finding.key not in {"electrical:impedance", "electrical:reactance"} or finding.label != "not_stated":
        return False
    name = "xd_subtransient_pct" if finding.key == "electrical:reactance" else "impedance_pct"
    return all(ctx.f(role, name).status == "not_stated" for role in ("spec", "original"))


_RATING_FIELDS = {"spec:kva": "rated_kva", "spec:primary_voltage": "primary_voltage_v", "spec:secondary_voltage": "secondary_voltage_v"}


def _unanchored_rating_gap(ctx: CaseContext, finding: Finding) -> bool:
    """A specified rating that neither the alternate nor the approved original datasheet states: no change is visible."""
    name = _RATING_FIELDS.get(finding.key)
    if name is None or finding.label != "not_stated" or not ctx.has("original"):
        return False
    return ctx.f("original", name).status == "not_stated" and ctx.f("alternate", name).status == "not_stated"


def screen(ctx: CaseContext) -> ScreenResult:
    if not ctx.has("alternate"):
        raise ValueError("screen_consequences needs an 'alternate' (supplier submittal) document")
    ctx = _with_free_text_readings(ctx)
    missing: list[str] = []
    findings: list[Finding] = []
    for fn in (_elevator, _slab, _door, _ceiling, _heat):
        f = fn(ctx, missing)
        if f is not None:
            findings.append(f)
    for wname, wlabel in (("shipping_total_weight_kg", "shipping weight"), ("total_weight_kg", "installed weight")):
        if any("units quoted on one line disagree" in n for n in _weight_field(ctx, wname).notes):
            missing.append(f"{wlabel} (one line quotes it in units that disagree; confirm the correct value)")
    for f in (_reactance(ctx), *_spec_findings(ctx)):
        if f is not None:
            findings.append(f)
    conclusive = sum(f.label == "conclusive" for f in findings)
    cleared = sum(f.label == "cleared" for f in findings)
    open_n = len(findings) - conclusive - cleared
    summary = f"{conclusive} conclusive, {cleared} cleared (each for its own constraint only), {open_n} open."
    confidences = [f.confidence for f in findings]
    # An alternate that omits a reactance neither the specification nor the original states leaves no change to screen:
    # the gap stays a finding (a release check for the buyer) but does not by itself hold the screen.
    unanchored = [f for f in findings if _unanchored_reactance_gap(ctx, f) or _unanchored_rating_gap(ctx, f)]
    judged = [f for f in findings if f not in unanchored]
    needs_human = [f"{f.title}: {f.follow_up.question}" for f in judged if f.follow_up.question] + missing
    disposition, cleared_keys = disposition_for(judged, missing, needs_human)
    return ScreenResult(
        case_id=ctx.case_id, findings=findings, missing_project_facts=missing, summary=summary,
        disposition=disposition, cleared_constraints=cleared_keys,
        confidence=round(sum(confidences) / len(confidences), 3) if confidences else 0.0,
        confidence_basis=(
            f"Mean evidence score across {len(findings)} findings; findings at zero lack a documented value on one side."
            if findings else "No constraint finding could be evaluated from the supplied documents and facts."
        ),
        needs_human=needs_human,
        limitations=[
            *(["Floor loading was not screened: no floor limit was supplied."] if ctx.constraints["slab_limit_kg_m2"].status == "not_stated" else []),
            *(f"{f.title}: no baseline exists to compare, so it is a release check, not a screened change." for f in unanchored),
            "Checks only the named physical and electrical constraints; it does not approve a design.",
            "A cleared finding clears that one constraint only. disposition=clear means every screened constraint is "
            "satisfied with cited evidence; it does not cover constraints that were not screened.",
            "Electrical changes return a question for the engineer of record; no arc-flash or coordination number is issued.",
        ],
    )
