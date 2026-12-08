"""compare_substitution: what changed between spec, original equipment and the alternate."""
from __future__ import annotations

import re

from typing import Any, Optional

from . import standards as STD
from . import units as U
from .context import CaseContext
from .units import NUM
from .extract import (
    AXIS_QUANTITY_FIELDS,
    BIL_LABEL,
    FIELD_LABELS,
    MAX_DEFAULT_QUANTITY_FIELDS,
    MIN_DEFAULT_QUANTITY_FIELDS,
    QUANTITY_FIELDS,
    RISE_LABEL,
    SPEC_DIRECTIVE,
    SPEC_OBLIGATION,
    TAP_LABEL,
    _is_heading,
    classify_obligation,
    classify_obligations,
    extract_document,
    rating_clauses,
    spec_clause_view,
)
from .ingest import ParsedDocument
from .input_guards import require_submittal_documents
from .multilingual import extract_multilingual_terms
from .schemas import SubmittalCheck, CompareResult, Difference, FieldComparison, FieldValue, RequirementCheck, SupplierGap
from . import requirement_coverage as _RC
from .requirement_coverage import preserve_footnote_review
from .revision_coverage import revision_reviewer
from .spec_reference_coverage import has_spec_reference, preserve_reference_review

COMMON_FIELDS = [
    "manufacturer",
    "model",
    "rated_kva",
    "primary_voltage_v",
    "secondary_voltage_v",
    "winding_config",
    "dimensions_mm",
    "heaviest_transport_weight_kg",
    "shipping_total_weight_kg",
    "total_weight_kg",
    "heat_loss_kw",
    "lead_time_weeks",
    "lead_time_start",
]
REQUIRED_FROM_SUPPLIER = {
    "rated_kva",
    "primary_voltage_v",
    "secondary_voltage_v",
    "winding_config",
    "dimensions_mm",
    "heaviest_transport_weight_kg",
    "total_weight_kg",
    "heat_loss_kw",
    "lead_time_weeks",
    "lead_time_start",
}
IDENTITY_FIELDS = {"manufacturer", "model"}
# capability fields: a spec value with no qualifier ("short-circuit rating 40 kA") is read as a minimum
CAPABILITY_FIELDS = {"continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv"}
SWITCHGEAR_FIELDS = ["manufacturer", "model", "rated_voltage_kv", "continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv",
                     "nema_type", "frequency_hz", "dimensions_mm", "heaviest_transport_weight_kg", "shipping_total_weight_kg",
                     "total_weight_kg", "lead_time_weeks", "lead_time_start"]
OPTIONAL_FIELDS = ["rated_voltage_kv", "continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv", "nema_type", "frequency_hz"]
LABELLED_REQUIREMENTS = {"bil_kv": BIL_LABEL, "tap_configuration": TAP_LABEL, "temperature_rise_c": RISE_LABEL}


def _stated_quantities(ctx: CaseContext) -> list[str]:
    """Quantity fields the buyer states. System voltage class is a transformer's primary/secondary check, not its own row."""
    return [
        f for f in QUANTITY_FIELDS
        if ctx.fields.get("spec", {}).get(f) and ctx.fields["spec"][f].status in {"documented", "conflicting"}
        and not (f == "system_voltage" and ctx.equipment_type in {"transformer", "switchgear"})
    ]


def applicable_fields(ctx: CaseContext) -> list[str]:
    if ctx.equipment_type == "switchgear":
        return [*SWITCHGEAR_FIELDS, *_stated_quantities(ctx)]
    extra = [
        f for f in OPTIONAL_FIELDS
        if any(ctx.fields.get(r, {}).get(f) and ctx.fields[r][f].status == "documented" for r in ("spec", "original", "alternate"))
    ]
    # A limit the buyer states (width, tank volume, sound level, efficiency, run time...) is always evaluated.
    stated = _stated_quantities(ctx)
    spec_f = ctx.fields.get("spec", {})
    extra += [f for f in LABELLED_REQUIREMENTS if f not in extra
              and spec_f.get(f) and spec_f[f].status in {"documented", "conflicting"}]
    if "system_voltage" in stated and "rated_voltage_kv" in extra and spec_f.get("rated_voltage_kv"):
        # One 'Voltage: ...' line is one requirement, not a system-voltage row plus a rated-voltage row. A plain value is
        # the rated voltage; a wye class ("480Y/277") keeps its own row so the line-to-neutral value is compared too.
        if {e.quote for e in spec_f["rated_voltage_kv"].evidence} <= {e.quote for e in spec_f["system_voltage"].evidence}:
            wye = "Y/" in str(spec_f["system_voltage"].value)
            (extra if wye else stated).remove("rated_voltage_kv" if wye else "system_voltage")
    extra += stated
    reactance = {
        "transformer": ["impedance_pct"],
        "generator": ["xd_subtransient_pct"],
    }.get(ctx.equipment_type)
    if reactance is None:
        found = [
            f
            for f in ("impedance_pct", "xd_subtransient_pct")
            if any(ctx.fields.get(r, {}).get(f) and ctx.fields[r][f].status == "documented" for r in ("spec", "original", "alternate"))
        ]
        reactance = found or ["impedance_pct"]
    fields = list(COMMON_FIELDS)
    idx = fields.index("winding_config")
    return fields[:idx] + reactance + fields[idx:-2] + extra + fields[-2:]


def _same(a: FieldValue, b: FieldValue) -> Optional[bool]:
    if a.status != "documented" or b.status != "documented":
        return None
    if a.field == "dimensions_mm":
        if "unordered" not in a.value and "unordered" not in b.value:
            return all(U.same_number(a.value[k], b.value[k], rel=5e-3) for k in ("length", "width", "height"))
        va = sorted(a.value["unordered"] if "unordered" in a.value else a.value.values())
        vb = sorted(b.value["unordered"] if "unordered" in b.value else b.value.values())
        return all(U.same_number(x, y, rel=5e-3) for x, y in zip(va, vb))
    if isinstance(a.value, (int, float)) and isinstance(b.value, (int, float)):
        return U.same_number(float(a.value), float(b.value), rel=1e-3)
    return str(a.value).strip().lower() == str(b.value).strip().lower()


def _voltage_class_deviation(required: str, offered: str) -> Optional[bool]:
    """Compare system voltage classes such as '480Y/277' or '4160'. A different line-to-line or line-to-neutral value deviates."""
    def parts(text: str) -> tuple[float, Optional[float]]:
        ll, _, ln = text.partition("Y/")
        return float(ll), (float(ln) if ln else None)
    try:
        (rl, rn), (ol, on) = parts(required), parts(offered)
    except ValueError:
        return None
    if not U.same_number(rl, ol, rel=1e-3):
        return True
    if rn is None:
        return False
    if on is None:
        return None  # a wye (four-wire) service was required and the offer names only the line-to-line value
    return not U.same_number(rn, on, rel=1e-3)


def _doe_deviation(required: str, offered: str) -> Optional[bool]:
    if offered.startswith("non-"):
        return True
    if required.startswith("non-"):
        return None
    ry, oy = re.search(r"(\d{4})", required), re.search(r"(\d{4})", offered)
    if ry is None or (oy and oy[1] == ry[1]):
        return False
    return True if oy and int(oy[1]) < int(ry[1]) else None  # an older rule year deviates; an unstated or newer year needs a person


_VOLTAGE_BASIS_FIELDS = {"primary_voltage_v", "secondary_voltage_v"}
_SQRT3 = 3 ** 0.5
_BASIS_TOLERANCE = 5e-3  # nominal classes are rounded (7620 V x sqrt(3) = 13,198 V is the 13.2 kV class)


def voltage_basis_view(spec: FieldValue, alt: FieldValue) -> tuple[FieldValue, bool]:
    """Put an offered voltage on the buyer's basis before comparing. Returns (offered value, comparable).

    V(line-to-line) = sqrt(3) x V(line-to-neutral) holds only for a balanced wye system, so a line-to-neutral figure is
    converted only when its own clause states the wye; a basis that is stated on one side only, or a line-to-neutral
    figure without a stated wye, cannot be compared and stays open for a person."""
    if spec.field not in _VOLTAGE_BASIS_FIELDS or not isinstance(alt.value, (int, float)):
        return alt, True
    sb, ab = (spec.detail or {}).get("basis"), (alt.detail or {}).get("basis")
    if sb == ab:
        return alt, True
    if "LN" not in (sb, ab):
        return alt, True  # an explicit line-to-line statement against an unstated basis is read as it always was
    if sb is None or ab is None:
        return alt, False
    side = alt if ab == "LN" else spec
    if not (side.detail or {}).get("wye"):
        return alt, False
    if ab == "LN":
        converted = float(alt.value) * _SQRT3
        note = (f"offered {alt.value:g} V is line-to-neutral on a wye system; line-to-line = sqrt(3) x {alt.value:g} = "
                f"{converted:.1f} V")
        return alt.model_copy(update={"value": converted, "notes": [*alt.notes, note]}), True
    # The buyer states line-to-neutral and the offer line-to-line: convert the buyer's figure for the comparison only.
    converted = float(spec.value) * _SQRT3
    return alt.model_copy(update={"notes": [*alt.notes, f"buyer's line-to-neutral {spec.value:g} V is {converted:.1f} V line-to-line"],
                                   "detail": {**(alt.detail or {}), "compare_spec_value": converted}}), True


def _bil_sides(fv: FieldValue) -> dict:
    if isinstance(fv.value, dict):
        return dict(fv.value)
    return {(fv.detail or {}).get("side"): fv.value}


def _sided_bil_deviation(spec: FieldValue, alt: FieldValue) -> Optional[bool]:
    """Compare BIL per winding side. A figure is judged only against the same side's offered figure; a side that cannot
    be bound stays open, but a proven shortfall on any side is still a deviation."""
    required, offered = _bil_sides(spec), _bil_sides(alt)
    if len(required) == 1 and len(offered) == 1:
        (rs, rv), (os_, ov) = next(iter(required.items())), next(iter(offered.items()))
        if rs and os_ and rs != os_:
            return None  # a primary requirement against a secondary figure
        required, offered = {None: rv}, {None: ov}
    open_side = False
    for side, figure in required.items():
        if side not in offered:
            open_side = True
            continue
        got = offered[side]
        if not isinstance(figure, (int, float)) or not isinstance(got, (int, float)):
            open_side = True
            continue
        if spec.qualifier == "max":
            if got > figure and not U.same_number(got, figure, rel=1e-3):
                return True
        elif got < figure and not U.same_number(got, figure, rel=1e-3):
            return True
    return None if open_side else False


def spec_deviation(spec: FieldValue, alt: FieldValue) -> Optional[bool]:
    """True when the alternate breaks a documented spec requirement; None when it cannot be judged."""
    if spec.status != "documented" or alt.status != "documented":
        return None
    alt, comparable = voltage_basis_view(spec, alt)
    if not comparable:
        return None
    if isinstance(alt.detail, dict) and "compare_spec_value" in alt.detail:
        spec = spec.model_copy(update={"value": alt.detail["compare_spec_value"]})
    if spec.field in _VOLTAGE_BASIS_FIELDS and (alt.detail or {}).get("basis") != (spec.detail or {}).get("basis"):
        if isinstance(spec.value, (int, float)) and U.same_number(float(alt.value), float(spec.value), rel=_BASIS_TOLERANCE):
            alt = alt.model_copy(update={"value": spec.value})  # a converted figure within rounding of a nominal class
    if spec.field in IDENTITY_FIELDS or spec.field == "lead_time_start":
        return None
    if spec.field == "dimensions_mm":
        axes = ("length", "width", "height")
        if not all(axis in spec.value and axis in alt.value for axis in axes):
            return None  # Sorting dimensions would silently allow the wrong orientation.
        for axis in axes:
            required, offered = spec.value[axis], alt.value[axis]
            if not U.same_number(required, offered, rel=1e-3):
                if spec.qualifier == "max" and offered < required:
                    continue
                if spec.qualifier == "min" and offered > required:
                    continue
                return True
        return False
    s, a = spec.value, alt.value
    if spec.field == "temperature_rise_c":
        sa, aa = (spec.detail or {}).get("ambient_c"), (alt.detail or {}).get("ambient_c")
        if sa is not None and aa is not None and not U.same_number(sa, aa, rel=1e-3):
            return None  # a rise over one ambient is not the rise over another
    if spec.field == "bil_kv" and (isinstance(s, dict) or isinstance(a, dict) or (spec.detail or {}).get("side") or (alt.detail or {}).get("side")):
        return _sided_bil_deviation(spec, alt)
    if spec.field == "tap_configuration":
        required_mode = (spec.detail or {}).get("mode")
        offered_mode = (alt.detail or {}).get("mode")
        if required_mode and offered_mode and required_mode != offered_mode:
            return True
        for direction in ("above", "below"):
            if a[direction] < s[direction] or (spec.qualifier != "min" and a[direction] != s[direction]):
                return True
        steps = [key for key in ("above_step_pct", "below_step_pct") if key in s]
        if any(key in a and not U.same_number(a[key], s[key], rel=1e-3) for key in steps):
            return True
        return None if (required_mode and not offered_mode) or any(key not in a for key in steps) else False
    if spec.field == "system_voltage":
        return _voltage_class_deviation(str(s), str(a))
    if spec.field == "doe_efficiency_compliance":
        return _doe_deviation(str(s), str(a))
    if spec.field == "seismic_qualification":
        return str(a).lower() != "qualified" if str(s).lower() == "qualified" else str(s).lower() != str(a).lower()
    if spec.field == "sound_level_dba":
        sd, ad = spec.detail or {}, alt.detail or {}
        if (sd.get("indeterminate_distance") or ad.get("indeterminate_distance")
                or sd.get("weighting") != ad.get("weighting")):
            return None
        for key in ("basis", "distance_m"):
            if sd.get(key) is not None and ad.get(key) is not None and sd[key] != ad[key]:
                return None  # sound pressure at another distance, or sound power: not the same quantity
    if spec.field in AXIS_QUANTITY_FIELDS and spec.qualifier is None and isinstance(s, (int, float)) and isinstance(a, (int, float)):
        return None if not U.same_number(a, s, rel=1e-3) else False  # an unqualified dimension may be a nominal, not a limit
    if isinstance(s, (int, float)) and isinstance(a, (int, float)):
        rng = (spec.detail or {}).get("range") if isinstance(spec.detail, dict) else None
        if rng and len(rng) == 2:
            lo, hi = min(rng), max(rng)
            return not (lo - 1e-9 <= a <= hi + 1e-9)
        if spec.qualifier == "min" or (spec.qualifier is None and (spec.field in CAPABILITY_FIELDS or spec.field in MIN_DEFAULT_QUANTITY_FIELDS)):
            return a < s and not U.same_number(a, s, rel=1e-3)
        if spec.qualifier == "max" or (spec.qualifier is None and
                                      (spec.field in MAX_DEFAULT_QUANTITY_FIELDS or spec.field == "temperature_rise_c")):
            return a > s and not U.same_number(a, s, rel=1e-3)
        if spec.field == "impedance_pct":
            pts = (spec.detail or {}).get("tolerance_pts") if isinstance(spec.detail, dict) else None
            if pts is not None:
                return not (s - pts - 1e-9 <= a <= s + pts + 1e-9)
            tol = (spec.detail or {}).get("tolerance_pct") if isinstance(spec.detail, dict) else None
            if tol is not None:
                return not (s * (1 - tol / 100.0) - 1e-9 <= a <= s * (1 + tol / 100.0) + 1e-9)
        return not U.same_number(a, s, rel=1e-3)
    return str(s).lower() != str(a).lower()


def _display(fv: FieldValue) -> Any:
    if fv.status != "documented":
        return None
    if fv.field == "dimensions_mm":
        v = fv.value
        return v if "unordered" not in v else {"unordered": v["unordered"]}
    return fv.value


def _gap_reason(fv: FieldValue, label: str) -> str:
    if fv.status == "could_not_read":
        return f"{label} was not found on readable pages; page(s) {fv.unreadable_pages} could not be read, so it may be there"
    if fv.status == "conflicting":
        return f"{label}: the submittal gives conflicting values"
    if any("ambiguous" in n for n in fv.notes):
        return f"{label}: a value was found but its unit is ambiguous"
    return f"the readable submittal does not state {label}"


def compare(ctx: CaseContext) -> CompareResult:
    if not ctx.has("alternate"):
        raise ValueError("compare_substitution needs an 'alternate' (supplier submittal) document")
    comps: list[FieldComparison] = []
    diffs: list[Difference] = []
    gaps: list[SupplierGap] = []
    for name in applicable_fields(ctx):
        spec, orig, alt = ctx.f("spec", name), ctx.f("original", name), ctx.f("alternate", name)
        changed = _same(orig, alt)
        changed_vs_orig = None if changed is None else (not changed)
        dev = spec_deviation(spec, alt)
        comps.append(
            FieldComparison(
                field=name,
                label=FIELD_LABELS.get(name, name),
                spec=spec,
                original=orig,
                alternate=alt,
                changed_vs_original=changed_vs_orig,
                deviates_from_spec=dev,
            )
        )
        if changed_vs_orig:
            diffs.append(
                Difference(
                    field=name,
                    label=FIELD_LABELS.get(name, name),
                    kind="changed_vs_original",
                    from_value=_display(orig),
                    to_value=_display(alt),
                    unit=alt.unit,
                    evidence=orig.evidence + alt.evidence,
                )
            )
        if dev:
            diffs.append(
                Difference(
                    field=name,
                    label=FIELD_LABELS.get(name, name),
                    kind="deviates_from_spec",
                    from_value=_display(spec),
                    to_value=_display(alt),
                    unit=alt.unit,
                    evidence=spec.evidence + alt.evidence,
                )
            )
        needed = (
            name in REQUIRED_FROM_SUPPLIER
            or name in {"impedance_pct", "xd_subtransient_pct"}
            or spec.status == "documented"
            or orig.status == "documented"
        )
        if needed and name not in IDENTITY_FIELDS and alt.status != "documented":
            gaps.append(
                SupplierGap(
                    field=name,
                    label=FIELD_LABELS.get(name, name),
                    status=alt.status,
                    reason=_gap_reason(alt, FIELD_LABELS.get(name, name)),
                    unreadable_pages=alt.unreadable_pages,
                )
            )
    n_doc = sum(1 for c in comps if c.alternate.status == "documented")
    summary = (
        f"{len(diffs)} documented difference(s) across {len(comps)} fields; "
        f"{n_doc} fields documented in the alternate submittal, {len(gaps)} not supplied or unreadable."
    )
    return CompareResult(
        case_id=ctx.case_id,
        equipment_type=ctx.equipment_type,
        documents=[d.ref() for d in ctx.docs.values()],
        fields=comps,
        differences=diffs,
        supplier_gaps=gaps,
        summary=summary,
        confidence=round(n_doc / len(comps), 3) if comps else 0.0,
        confidence_basis=(
            f"{n_doc}/{len(comps)} compared fields are documented in the alternate submittal; "
            "this is evidence coverage, not engineering acceptance."
        ),
        needs_human=[f"{gap.label}: {gap.reason}" for gap in gaps],
        limitations=[
            "Only parser-recognized transformer and generator fields are compared.",
            "A documented difference is a question for the engineer of record, not an approval or rejection.",
        ],
    )


def _basis(spec: FieldValue) -> str:
    v, u = spec.value, spec.unit or ""
    if spec.field == "tap_configuration":
        directions = []
        for direction in ("above", "below"):
            step = v.get(f"{direction}_step_pct")
            directions.append(f"{v[direction]}" + (f" at {U.fmt(step)}%" if step is not None else "") + f" {direction}")
        return ("At least " if spec.qualifier == "min" else "") + " and ".join(directions) + " nominal"
    if spec.field == "bil_kv" and isinstance(v, dict):
        names = {"primary": "primary (HV)", "secondary": "secondary (LV)", "line": "line", "neutral": "neutral"}
        return ("; ".join(f"{U.fmt(figure)} {u} {names.get(side, side)}" for side, figure in v.items())
                + " (each side is compared with the offered figure for that side; read as minimums)")
    rng = (spec.detail or {}).get("range") if isinstance(spec.detail, dict) else None
    if rng and len(rng) == 2:
        lo, hi = sorted(rng)
        return f"{U.fmt(lo)}–{U.fmt(hi)} {u} (range)".strip()
    val = f"{U.fmt(v) if isinstance(v, (int, float)) else v} {u}".strip()
    if spec.qualifier == "min" or (spec.qualifier is None and spec.field in MIN_DEFAULT_QUANTITY_FIELDS):
        return f"at least {val}"
    if spec.qualifier == "max" or (spec.qualifier is None and
                                  (spec.field in MAX_DEFAULT_QUANTITY_FIELDS or spec.field == "temperature_rise_c")):
        return f"at most {val}"
    if spec.field in CAPABILITY_FIELDS:
        return f"at least {val} (an unqualified capability requirement is read as a minimum)"
    tol = (spec.detail or {}).get("tolerance_pct") if isinstance(spec.detail, dict) else None
    pts = (spec.detail or {}).get("tolerance_pts") if isinstance(spec.detail, dict) else None
    if pts is not None:
        return f"{val} within +/-{U.fmt(pts)} percentage points ({U.fmt(v - pts)}-{U.fmt(v + pts)} %)"
    if tol is not None and isinstance(v, (int, float)):
        return f"{val} within +/-{U.fmt(tol)} % of the value ({U.fmt(v * (1 - tol / 100))}-{U.fmt(v * (1 + tol / 100))} {u})".replace("  ", " ")
    return f"{val}" + (f" within +/-{U.fmt(tol)} %" if tol is not None else " (exact)")


def _searched(doc, label: str) -> dict:
    return {
        "document": doc.name,
        "looking_for": label,
        "readable_pages": [p.number for p in doc.pages if p.status == "ok"],
        "unreadable_pages": [p.number for p in doc.pages if p.status != "ok"],
    }


def requirement_checks(fields: list[str], spec_f: dict, cand_f: dict, cand_doc) -> list:
    """Evaluate each buyer requirement against one candidate document. Shared by check_submittal and find_alternatives."""
    from .schemas import RequirementCheck

    def get(d: dict, name: str) -> FieldValue:
        return d.get(name) or FieldValue(field=name, status="not_stated", unit=None, confidence=0.0)

    reqs = []
    for name in fields:
        if name in IDENTITY_FIELDS or name == "lead_time_start":
            continue
        sp, al = get(spec_f, name), get(cand_f, name)
        label = FIELD_LABELS.get(name, name)
        if (sp.detail or {}).get("unfilled_requirement"):
            reqs.append(RequirementCheck(field=name, label=label, basis="unfilled project rating", verdict="needs_review",
                                         requirement_evidence=sp.evidence, notes=sp.notes))
            continue
        if sp.status == "conflicting":
            unresolved_dimensions = (sp.detail or {}).get("unresolved_dimension_input")
            basis = "Buyer dimension values or units require review" if unresolved_dimensions else "the specification states conflicting values"
            notes = sp.notes if unresolved_dimensions else ["the buyer's own specification is ambiguous; resolve it first"]
            reqs.append(RequirementCheck(field=name, label=label, basis=basis, verdict="conflicting",
                                         requirement_evidence=sp.evidence, notes=notes))
            continue
        if sp.status != "documented":
            continue
        base = dict(field=name, label=label, requirement=_display(sp), unit=sp.unit, basis=_basis(sp), requirement_evidence=sp.evidence)
        axis = {"overall_width_mm": "width", "overall_length_mm": "length", "overall_height_mm": "height"}.get(name)
        dims = cand_f.get("dimensions_mm")
        if (axis and al.status != "documented" and dims is not None and dims.status == "documented"
                and isinstance(dims.value, dict) and isinstance(dims.value.get(axis), (int, float))):
            # A separately labelled single axis limit is judged against the same axis of the stated L x W x H.
            al = FieldValue(field=name, status="documented", value=dims.value[axis], unit="mm",
                            evidence=dims.evidence, confidence=dims.confidence,
                            notes=[f"read from the stated overall dimensions ({axis})"])
        shipping = cand_f.get("shipping_total_weight_kg")
        if (name == "total_weight_kg" and al.status != "documented" and shipping is not None
                and shipping.status == "documented"):
            # A stated shipping weight is a lower bound on the total: over a maximum it proves a deviation,
            # under it proves nothing, so it never produces a compliance.
            dev = spec_deviation(sp, shipping) if sp.qualifier != "min" else None
            if dev:
                reqs.append(RequirementCheck(**base, submittal_value=_display(shipping), verdict="deviates",
                                             submittal_evidence=shipping.evidence, confidence=min(sp.confidence, shipping.confidence),
                                             notes=["only a shipping weight is stated; the total weight is at least this much"]))
            else:
                reqs.append(RequirementCheck(**base, submittal_value=_display(shipping), verdict="needs_review",
                                             submittal_evidence=shipping.evidence,
                                             notes=["only a shipping weight is stated; confirm the total weight against the requirement"]))
            continue
        if al.status == "documented":
            dev = spec_deviation(sp, al)
            verdict = "needs_review" if dev is None else ("deviates" if dev else "complies")
            basis_open = not voltage_basis_view(sp, al)[1]
            al, _ = voltage_basis_view(sp, al)
            reqs.append(RequirementCheck(**base, submittal_value=_display(al), verdict=verdict,
                                         submittal_evidence=al.evidence, confidence=min(sp.confidence, al.confidence) if dev is not None else 0.0,
                                         notes=al.notes if dev is not None else [
                                             "The voltage basis (line-to-line or line-to-neutral, and the wye connection) is not "
                                             "stated on both sides; confirm the basis before comparing."
                                             if basis_open else
                                             "Confirm the offered tap step size in each required direction."
                                             if name == "tap_configuration" else
                                             "Cannot compare these values on a common basis; confirm the labelled axes."
                                         ]))
        elif al.status == "conflicting":
            verdict = "needs_review" if (al.detail or {}).get("unresolved_basis") else "conflicting"
            reqs.append(RequirementCheck(**base, verdict=verdict, submittal_evidence=al.evidence,
                                         notes=al.notes or ["the document states conflicting values"]))
        elif al.status == "could_not_read":
            reqs.append(RequirementCheck(**base, verdict="unreadable", submittal_evidence=al.evidence, searched=_searched(cand_doc, label), notes=al.notes))
        else:
            reqs.append(RequirementCheck(**base, verdict="missing", searched=_searched(cand_doc, label), notes=al.notes))
    return reqs


_REQUIREMENT_LABEL = re.compile(
    r"^(?:acoustic(?: performance| limit)?|(?:maximum )?(?:noise|sound)(?: pressure| power)?(?: level| limit)?|"
    r"(?:minimum )?warranty(?: period| coverage)?|seismic(?: qualification| certification| rating)?|"
    r"(?:thermal )?insulation (?:class|system)|enclosure (?:protection|rating)|ingress protection|"
    r"(?:factory|site) acceptance test(?:ing)?|(?:maximum )?ambient temperature|"
    r"fire (?:rating|resistance)|corrosion (?:protection|class)|altitude(?: limit)?|"
    r"(?:(?:coil|winding) )?conductor material|auxiliary winding)"
    r"\s*(?::|[=≤≥]|[–—]|\s+(?=\d|class\b|type\b|IP\d|IEEE\b|IEC\b|required\b))\s*\S",
    re.I,
)
_BARE_INSULATION_CLASS = re.compile(r"^(?:thermal )?insulation class\s+(?:[ABEFH]|[0-9]{2,3}\s*(?:°\s*)?C)\s*\.?$", re.I)
_REQUIREMENTS_HEADER = re.compile(
    r"^(?:[\d.]+\s+)?(?:technical|performance|project|equipment|minimum|mandatory) requirements\s*:?$", re.I,
)
_TABLE_REQUIREMENTS_HEADER = re.compile(
    r"^(?:parameter|characteristic|property|criterion|item)\s+(?:(?:unit|units)\s+)?"
    r"(?:requirement|required value|minimum requirement)(?:\s+.*)?$", re.I,
)
_SECTION_HEADER = re.compile(r"^(?:[\d.]+\s+)?(?:notes|examples|references|definitions|scope|general|products|execution)\s*:?$", re.I)
_NUMBERED_HEADER = re.compile(r"^\d+(?:\.\d+)+\s+[^:=]+$")
_LABELLED_VALUE = re.compile(r"^[A-Za-z][\w /()&,-]{2,55}?(?:[:=≤≥]|\s{2,}|\t)\s*\S")
_LIST_PREFIX = re.compile(r"^(?:[•*–-]\s+|[A-Z]\.\s+|\d+(?:\.\d+)*[.)]\s+)")


_LIMIT_STATEMENT = re.compile(
    r"\b(?:maximum|minimum|max\.?|min\.?|at\s+least|at\s+most|not\s+less\s+than|not\s+more\s+than|"
    r"not\s+(?:to\s+)?exceed(?:ing)?|no\s+(?:more|less|greater)\s+than)\b|[≤≥]",
    re.I,
)


# Rating units by the kind of quantity they state. A buyer line that states any of these is a requirement, and every
# kind it states must be evaluated by a row that cites it, or the line is held for review (never silently dropped).
_RATING_KINDS = (
    ("power", re.compile(rf"(?<![\w.]){NUM}\s*(?:kW|MW|hp)e?\b(?!h)", re.I)),
    ("apparent power", re.compile(rf"(?<![\w.]){NUM}\s*(?:kVA|MVA|VA)\b")),
    ("voltage", re.compile(rf"(?<![\w.]){NUM}\s*(?:[YΔD]\s*/\s*{NUM}\s*)?(?:kV|V|volts?)(?:ac|dc|AC|DC)?\b(?!A)")),
    ("current", re.compile(rf"(?<![\w.]){NUM}\s*(?:kA|A|amps?|amperes?)\b")),
    ("frequency", re.compile(rf"(?<![\w.]){NUM}\s*Hz\b", re.I)),
    ("percentage", re.compile(rf"(?<![\w.]){NUM}\s*(?:%|percent\b|per\s+cent\b)", re.I)),
    ("dimension", re.compile(rf"(?<![\w.]){NUM}\s*(?:mm|cm|m|in|inch(?:es)?|ft|feet|[\"'])(?![\w²³/])", re.I)),
    ("weight", re.compile(rf"(?<![\w.]){NUM}\s*(?:kg|kgs|lbs?|pounds?|tonnes?)\b", re.I)),
    ("volume", re.compile(rf"(?<![\w.]){NUM}\s*(?:L|litres?|liters?|gal(?:lons?)?|m3|m³)\b", re.I)),
    ("sound level", re.compile(rf"(?<![\w.]){NUM}\s*(?:dBA|dB\s*\(\s*A\s*\)|dB)\b", re.I)),
    ("duration", re.compile(rf"(?<![\w.]){NUM}\s*(?:minutes?|mins?|hours?|hrs?)\b", re.I)),
)
_FIELD_KIND = {
    "rated_kva": "apparent power", "primary_voltage_v": "voltage", "secondary_voltage_v": "voltage", "rated_voltage_kv": "voltage",
    "system_voltage": "voltage", "bil_kv": "bil_kv", "tap_configuration": "tap_configuration",
    "temperature_rise_c": "temperature_rise_c", "continuous_current_a": "current", "main_bus_a": "current",
    "short_circuit_ka": "current", "frequency_hz": "frequency", "impedance_pct": "percentage", "xd_subtransient_pct": "percentage",
    "efficiency_pct": "percentage", "thd_pct": "percentage", "voltage_dip_pct": "percentage", "dimensions_mm": "dimension", "overall_width_mm": "dimension",
    "overall_length_mm": "dimension", "overall_depth_mm": "dimension", "overall_height_mm": "dimension",
    "total_weight_kg": "weight", "heaviest_transport_weight_kg": "weight", "shipping_total_weight_kg": "weight",
    "heat_loss_kw": "power", "standby_kw": "power", "prime_kw": "power", "continuous_kw": "power", "rated_kw": "power",
    "fuel_tank_l": "volume", "sound_level_dba": "sound level", "autonomy_min": "duration",
    "insulation_level_pct": "percentage",
}
_NUMERIC_LABEL = re.compile(r"^\s*[A-Za-z][\w /()&,.'-]{1,60}?\s*(?::|=|≤|≥|\t|\s{2,})\s*\S")
_TOLERANCE_OR_LOAD_POINT = re.compile(
    r"(?:±|\+/-)\s*" + NUM + r"\s*%?|(?:\bat\b|@)\s*" + NUM
    + r"\s*(?:%|m|ft|feet|metres?|meters?)(?![\w²³/])", re.I)


_CONTEXT_QUANTITY = re.compile(
    rf"(?:\b(?:at|on|for|per|based\s+on|referred\s+to|with|and)\s+(?:an?\s+|the\s+)?(?:rated\s+|nominal\s+|system\s+)?{NUM}\s*(?:kV|V|kVA|MVA)\b"
    rf"(?:\s+(?:base|system(?:\s+voltage)?|class|winding|unit|primary|secondary|rating|load))?"
    rf"|\(\s*{NUM}\s*(?:kV|V)\s*(?:class|system)?\s*\)"
    rf"|[,(]\s*{NUM}\s*(?:kV|V|kVA|MVA)\s+(?:unit|transformer|class|system|winding|base)\b)", re.I)


def _rating_kinds(clause: str) -> set[str]:
    """Kinds of rated quantity a buyer clause states (a numeric requirement), ignoring tolerances and load points."""
    from .extract import _LOADPCT_RE, _SOUND_DISTANCE

    def kinds_of(text: str) -> set[str]:
        return {kind for kind, pattern in _RATING_KINDS if pattern.search(text)}

    # A tolerance or load point is not itself a requirement, unless it is all the line states ("Voltage regulation: +/- 0.5 %").
    context_free = _LOADPCT_RE.sub(" ", clause)
    # "3200 A, drawout, 100 percent rated": a rating descriptor of the device, not a separate percentage requirement.
    context_free = re.sub(rf"(?<![\w.]){NUM}\s*(?:%|percent\b)\s+rated\b", " ", context_free, flags=re.I)
    if re.search(r"\bdB(?:A|\s*\(\s*A\s*\))?(?!\w)", clause, re.I):
        context_free = _SOUND_DISTANCE.sub(" ", context_free)
    kinds = kinds_of(_TOLERANCE_OR_LOAD_POINT.sub(" ", context_free)) or (
        kinds_of(clause) if re.search(r"±|\+/-", clause) else set())
    if _is_heading(clause):
        return kinds  # a title names a topic; it states no quantity that needs evaluating
    if BIL_LABEL.search(clause):
        if not re.search(r"\b(?:primary|secondary|rated|system|operating|nominal)\s+voltage\b", clause, re.I):
            kinds.discard("voltage")
        kinds.add("bil_kv")
    if TAP_LABEL.search(clause):
        kinds.discard("percentage")
        kinds.add("tap_configuration")
        # A parenthetical voltage on a tap clause names the nominal the percentages refer to, not a voltage rating.
        if "voltage" in kinds and not kinds_of(re.sub(r"\([^)]*\)", " ", clause)) & {"voltage"}:
            kinds.discard("voltage")
    if RISE_LABEL.search(clause):
        kinds.add("temperature_rise_c")
    return kinds


def _states_rating(clause: str) -> bool:
    """A labelled line such as 'Standby rating: 1500 kW' sets a numeric requirement with or without 'shall'."""
    return bool(_NUMERIC_LABEL.match(clause) and _rating_kinds(clause))


def _states_limit(clause: str) -> bool:
    """A buyer clause that sets a numeric limit is a requirement, with or without 'shall'."""
    from .extract import _SPEC_QUANTITY

    return bool(_LIMIT_STATEMENT.search(clause) and _SPEC_QUANTITY.search(clause))


def _coverage_clauses(spec_doc):
    from .extract import _lines

    requirement_section = False
    for page, line in _lines(spec_doc):
        if _REQUIREMENTS_HEADER.fullmatch(line) or _TABLE_REQUIREMENTS_HEADER.fullmatch(line):
            requirement_section = True
            continue
        if _SECTION_HEADER.fullmatch(line) or _NUMBERED_HEADER.fullmatch(line):
            requirement_section = False
        for raw in rating_clauses(line):
            candidate = _LIST_PREFIX.sub("", raw.strip())
            if (SPEC_OBLIGATION.search(candidate) or SPEC_DIRECTIVE.match(candidate) or _REQUIREMENT_LABEL.search(candidate)
                    or has_spec_reference(candidate)
                    or _states_limit(candidate)
                    or _BARE_INSULATION_CLASS.fullmatch(candidate)
                    or (requirement_section and _LABELLED_VALUE.search(candidate))):
                yield page, raw.strip(), False
            elif _states_rating(candidate) or any(label.search(candidate) for label in LABELLED_REQUIREMENTS.values()):
                yield page, raw.strip(), True  # held only when a stated quantity is not evaluated


_SUBSTITUTION_PROCEDURE = re.compile(
    r"^(?:requests? for substitution|substitution requests?) (?:shall|must) (?:state|list|disclose) (?:all |any )?(?:deviations|exceptions)(?: from the (?:specified |listed )?values(?: above)?)?[.]?$",
    re.I,
)


def unassessed_requirements(spec_doc, assessed: list) -> list:
    """Cite explicit obligations that the structured equipment checks cannot account for."""
    from .extract import _evidence, norm_ws
    from .schemas import RequirementCheck

    coverage: dict[int, set[str]] = {}
    evaluated_limits: list[tuple[int, str, set[float]]] = []
    evaluated_kinds: list[tuple[int, str, str]] = []
    for result in assessed:
        figures = _numbers(str(result.requirement)) if result.requirement is not None else set()
        for ev in result.requirement_evidence:
            if ev.verified and ev.sha256 == spec_doc.sha256:
                coverage.setdefault(ev.page, set()).update(norm_ws(part).casefold() for part in ev.quote.split(" | "))
                evaluated_limits.extend((ev.page, norm_ws(part).casefold(), figures) for part in ev.quote.split(" | "))
                if result.field in _FIELD_KIND:
                    evaluated_kinds.extend((ev.page, norm_ws(part).casefold(), _FIELD_KIND[result.field]) for part in ev.quote.split(" | "))

    def kinds_unevaluated(page: int, clause: str) -> set[str]:
        """Rated quantities this clause states that no evaluated row citing it accounts for (a line that is only
        partly evaluated, e.g. frequency read from 'Voltage: 480Y/277 V, 60 Hz', is not covered)."""
        text = norm_ws(clause).casefold()
        done = {kind for p, quote, kind in evaluated_kinds if p == page and (text in quote or quote in text)}
        kinds = _rating_kinds(clause)
        if done & {"bil_kv", "temperature_rise_c", "percentage"}:
            # '5.75 % at 1500 kVA and 13.8 kV', 'BIL 95 kV (13.8 kV class)': a base or system named only to say what the
            # evaluated figure refers to is not a further requirement.
            kinds = _rating_kinds(_CONTEXT_QUANTITY.sub(" ", clause)) | (kinds - {"voltage", "apparent power"})
        return kinds - done

    def limit_already_evaluated(page: int, clause: str) -> bool:
        """A bare numeric limit sharing a line with an evaluated requirement is covered when that requirement
        evaluated this very figure; an unrelated figure on the same line is not."""
        if SPEC_OBLIGATION.search(clause) or not _states_limit(clause):
            return False
        wanted, text = _numbers(clause), norm_ws(clause).casefold().rstrip(".")
        return bool(wanted) and any(p == page and text in quote and wanted <= figures for p, quote, figures in evaluated_limits)
    unresolved = []
    seen = set()
    view = spec_clause_view(spec_doc)
    for page, clause, rating_only in _coverage_clauses(view):
        native_quote = norm_ws(view.quote_map.get(clause, clause))
        key = (page, native_quote.casefold())
        if key in seen or limit_already_evaluated(page, native_quote):
            continue
        if rating_only:
            if not kinds_unevaluated(page, native_quote):
                continue
        elif key[1] in coverage.get(page, set()) and not (_states_rating(native_quote) and kinds_unevaluated(page, native_quote)):
            continue
        seen.add(key)
        evidence = _evidence(view, page, clause)
        procedural = bool(_SUBSTITUTION_PROCEDURE.match(clause))
        obligation_level = classify_obligation(clause)
        prefix = "procedure" if procedural else "unassessed"
        notes = ["Have the specification owner verify this clause against the offer."]
        if obligation_level in {"mandatory", "conditional", "optional"}:
            notes.append(f"Obligation level: {obligation_level}.")
        unresolved.append(RequirementCheck(
            field=f"{prefix}:{page}:{len(unresolved) + 1}",
            label="Substitution documentation procedure" if procedural else "Unassessed specification obligation",
            basis="Specification requirement outside evaluated field coverage", verdict="needs_review",
            requirement_evidence=[evidence.model_copy(update={"quote": native_quote})],
            notes=notes,
        ))
    pages = [page.number for page in spec_doc.pages if page.status != "ok"]
    if pages:
        unresolved.append(RequirementCheck(
            field="unassessed:unreadable", label="Unreadable buyer specification coverage",
            basis=f"Specification pages {pages} could not be reviewed", verdict="needs_review",
            searched=_searched(spec_doc, "requirements on unreadable pages"),
            notes=["Supply a readable copy or complete a human review before relying on the assessed requirements."],
        ))
    return unresolved


_DENIAL = re.compile(
    r"\b(?:does\s+not|do\s+not|doesn't|don't|cannot|can't|unable\s+to|fails?\s+to|not\s+able\s+to)\s+(?:fully\s+)?"
    r"(?:comply|conform|meet|satisfy|achieve)\b|"
    r"\bnon[- ]?compl(?:iant|iance)\b|\bnot\s+compliant\b|"
    r"(?<!no\s)(?<!without\s)(?<!zero\s)\bexceptions?\s+(?:is\s+|are\s+)?taken\b|\btak(?:es|ing)\s+exception\b|"
    r"(?<!no\s)(?<!without\s)(?<!zero\s)\bdeviations?\b|"
    r"\bnot\s+(?:offered|available|provided|supplied|supported)\b",
    re.I,
)
_DENIAL_STOPWORDS = {
    "shall", "must", "will", "with", "that", "this", "from", "have", "unit", "units", "each", "provided", "equipment",
    "required", "minimum", "maximum", "supplier", "vendor", "buyer", "project", "transformer", "generator", "switchgear",
    "specification", "specified", "rated", "rating", "value", "type", "model", "data", "sheet", "submittal", "offered",
    "offer", "does", "comply", "complies", "compliance", "compliant", "exception", "exceptions", "taken", "deviation",
    "deviations", "available", "supplied", "frame", "level", "overall", "than", "less", "more", "least", "most", "when",
    "where", "which", "their", "into", "being", "also",
}


def _topic_tokens(text: str) -> set[str]:
    return {
        t.lower().rstrip("s") for t in re.findall(r"[A-Za-z][A-Za-z\-]{3,}", text)
        if t.lower() not in _DENIAL_STOPWORDS and t.lower().rstrip("s") not in _DENIAL_STOPWORDS
    }


def apply_explicit_denials(alt_doc: ParsedDocument, reqs: list[RequirementCheck]) -> list[RequirementCheck]:
    """A supplier who states in writing that it does not comply (or takes exception, or does not offer the item)
    has answered the requirement. Where that statement is on the line that carries the offered value, or on a line
    about the same topic as a requirement that has no other answer, the requirement deviates and the quote is cited."""
    from .extract import _evidence, _lines, norm_ws

    denials = [(page, line) for page, line in _lines(alt_doc) if _DENIAL.search(line)]
    if not denials:
        return reqs
    out = []
    for r in reqs:
        single_source = len({norm_ws(e.quote).casefold() for e in r.submittal_evidence}) == 1
        # A 'conflicting' hold on one qualified line is not two disagreeing values; the denial on that line settles it.
        answerable = r.verdict in {"complies", "needs_review", "missing", "unreadable"} or (r.verdict == "conflicting" and single_source)
        generic_hold = r.field.startswith(("unassessed:revision", "unassessed:unreadable", "multilingual:", "drawing:", "procedure:", "standard:"))
        if not answerable or generic_hold:
            out.append(r)
            continue
        offered = {norm_ws(e.quote).casefold() for e in r.submittal_evidence if e.sha256 == alt_doc.sha256}
        matches = [(p, line) for p, line in denials if norm_ws(alt_doc.quote_map.get(line, line)).casefold() in offered]
        if not matches and r.verdict not in {"complies", "conflicting"}:
            topic = _topic_tokens(" ".join(e.quote for e in r.requirement_evidence)) | _topic_tokens(r.label if not r.field.startswith("unassessed:") else "")
            matches = [(p, line) for p, line in denials if topic & _topic_tokens(line)]
        if not matches:
            out.append(r)
            continue
        evidence = [_evidence(alt_doc, p, line) for p, line in matches[:3]]
        seen = {(e.page, e.quote) for e in r.submittal_evidence}
        added = [e for e in evidence if (e.page, e.quote) not in seen]
        out.append(r.model_copy(update={
            "verdict": "deviates",
            "basis": f"Supplier states non-compliance or exception: \"{evidence[0].quote}\"",
            "submittal_evidence": [*r.submittal_evidence, *added],
            "confidence": 0.7,
            "notes": [*r.notes, "The supplier's own document denies compliance, takes exception, or does not offer this item."],
        }))
    return out


def check_standards_compliance(spec_doc: ParsedDocument, alt_doc: ParsedDocument) -> tuple[list[RequirementCheck], list[str]]:
    """Surface explicit requirements and review exceptions, never assert a certification."""
    from .extract import _evidence

    required = [
        r for r in STD.extract_standards(spec_doc)
        if classify_obligation(r.quote) == "mandatory"
    ]
    supplier = STD.extract_standards(alt_doc)
    checks: list[RequirementCheck] = []
    warnings: list[str] = []
    for finding in STD.compare_standards(required, supplier):
        req_refs = [r for r in required if r.canonical_id == finding.canonical_id]
        alt_refs = [r for r in supplier if r.canonical_id == finding.canonical_id]
        if finding.submittal_standard and finding.submittal_standard not in alt_refs:
            alt_refs.append(finding.submittal_standard)
        req_ev = [_evidence(spec_doc, r.page, r.quote) for r in req_refs]
        alt_ev = [_evidence(alt_doc, r.page, r.quote) for r in alt_refs]
        # A mere citation can describe exceptions, old tests, or background.
        # Even an exact edition discrepancy needs a person to decide applicability.
        verdict = "conflicting" if finding.kind == "version_conflict" else "needs_review"
        checks.append(RequirementCheck(
            field=f"standard:{finding.canonical_id}",
            label=f"Standard {finding.canonical_id}",
            requirement=finding.spec_standard.raw if finding.spec_standard else finding.canonical_id,
            basis=finding.message,
            submittal_value=finding.submittal_standard.raw if finding.submittal_standard else None,
            verdict=verdict,
            requirement_evidence=req_ev,
            submittal_evidence=alt_ev,
            searched=_searched(alt_doc, f"native references to {finding.canonical_id}"),
            confidence=0.0,
            notes=["Citations do not certify compliance; confirm the required edition and the applicable supplier test report."],
        ))
        warnings.append(finding.message)
    return checks, warnings


def _document_review_holds(doc: ParsedDocument) -> list[RequirementCheck]:
    """Keep unsupported engineering evidence visible without inventing verified values."""
    from .extract import _evidence

    holds: list[RequirementCheck] = []
    translated = extract_multilingual_terms(doc)
    if translated:
        evidence = [_evidence(doc, row["page"], row["original"]) for row in translated[:8]]
        holds.append(RequirementCheck(
            field=f"multilingual:{doc.role}", label=f"Multilingual {doc.role} evidence",
            basis=f"{len(translated)} technical label(s) need language and context review.",
            verdict="needs_review", confidence=0.0,
            requirement_evidence=evidence if doc.role == "spec" else [],
            submittal_evidence=evidence if doc.role == "alternate" else [],
            notes=["Label matches are review leads. Negations, qualifications, and locale-specific quantities must be confirmed from the original."],
        ))
    if doc.needs_engineering_drawing_review:
        evidence = [
            _evidence(doc, page.number, quote)
            for page in doc.pages
            if (quote := page.drawing_metadata.get("native_cue_quote"))
        ][:8]
        holds.append(RequirementCheck(
            field=f"drawing:{doc.role}", label=f"Engineering drawing in {doc.role}",
            basis="Drawing indicators detected; geometry and connections cannot be verified from text.",
            verdict="needs_review", confidence=0.0,
            requirement_evidence=evidence if doc.role == "spec" else [],
            submittal_evidence=evidence if doc.role == "alternate" else [],
            searched=_searched(doc, "engineering drawing or schematic pages"),
            notes=["Review original drawings and confirm geometry, units, revision, and connections."],
        ))
    return holds


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_QUALIFYING_WORD = re.compile(r"(?<![a-z])(?:unless|except|only|provided|if|when|where|subject|ambient|elevation|altitude|temperature)(?![a-z])", re.I)


def _numbers(text: str) -> set[float]:
    out: set[float] = set()
    for tok in _NUMBER.findall(text):
        try:
            out.add(float(tok.replace(",", "")))
        except ValueError:
            pass
    return out


def _note_only_restates(spec: ParsedDocument, item: RequirementCheck) -> bool:
    """True when every note cited by the buyer evidence is uniquely defined and only repeats the requirement's own figures."""
    quotes = [e.quote for e in item.requirement_evidence if e.verified and e.sha256 == spec.sha256]
    markers: dict[str, None] = dict.fromkeys(m for q in quotes for m in _RC._references(q))
    if not markers:
        return False
    own: set[float] = set()
    for q in quotes:
        for part in q.split(" | "):
            definition = _RC._definition(part.strip())
            body = part.strip()[definition.end():] if definition else part
            for pat in (_RC._NAMED_REFERENCE, _RC._BRACKET_REFERENCE):
                body = pat.sub(" ", body)
            own |= _numbers(body)
    defs: dict[str, list[str]] = {m: [] for m in markers}
    for _page, line in _RC._lines(spec):
        d = _RC._definition(line)
        if d is not None and d["id"].upper() in defs:
            defs[d["id"].upper()].append(line[d.end():])
    for texts in defs.values():
        if len(texts) != 1 or _QUALIFYING_WORD.search(texts[0]):
            return False
        nums = _numbers(texts[0])
        if not nums or not nums <= own:
            return False
    return True


def preserve_footnote_review_unless_restated(spec: ParsedDocument, reqs: list[RequirementCheck]) -> list[RequirementCheck]:
    """Footnote hold, except where the cited note merely repeats the requirement's own limit (it adds no condition to resolve)."""
    held = [r for r in reqs if not _note_only_restates(spec, r)]
    reviewed = iter(preserve_footnote_review(spec, held))
    return [r if _note_only_restates(spec, r) else next(reviewed) for r in reqs]


def check_submittal(ctx: CaseContext, *, require_readable: bool = True) -> SubmittalCheck:
    if require_readable or not (ctx.has("spec") and ctx.has("alternate")):
        require_submittal_documents(ctx.docs)
    reqs = requirement_checks(applicable_fields(ctx), ctx.fields.get("spec", {}), ctx.fields.get("alternate", {}), ctx.docs["alternate"])
    reqs.extend(unassessed_requirements(ctx.docs["spec"], reqs))
    reqs = preserve_footnote_review_unless_restated(ctx.docs["spec"], reqs)
    reqs = preserve_reference_review(ctx.docs["spec"], reqs)
    reqs = revision_reviewer(ctx.docs["spec"], ctx.docs["alternate"])(reqs)
    reqs = apply_explicit_denials(ctx.docs["alternate"], reqs)
    reqs = preserve_footnote_review(ctx.docs["alternate"], reqs, supplier=True)
    std_checks, std_warnings = check_standards_compliance(ctx.docs["spec"], ctx.docs["alternate"])
    reqs.extend(std_checks)
    for role in ("spec", "alternate"):
        reqs.extend(_document_review_holds(ctx.docs[role]))
    counts = {v: sum(1 for r in reqs if r.verdict == v) for v in ("complies", "deviates", "missing", "unreadable", "conflicting", "needs_review")}
    warnings = sorted({n for role in ("spec", "original", "alternate") for fv in ctx.fields.get(role, {}).values() for n in fv.notes if "table lists" in n} | set(std_warnings))
    if ctx.docs["alternate"].needs_engineering_drawing_review or ctx.docs["spec"].needs_engineering_drawing_review:
        warnings.append("Engineering drawing / SLD detected; visual review by an engineer is required.")
    assessed = counts["complies"] + counts["deviates"]
    review = [f"{r.label}: {r.verdict} ({r.basis})" for r in reqs if r.verdict != "complies"]
    return SubmittalCheck(
        case_id=ctx.case_id, equipment_type=ctx.equipment_type, offered_model=ctx.facts.get("offered_model"),
        documents=[d.ref() for d in ctx.docs.values() if d.role != "library"], requirements=reqs, counts=counts, table_warnings=warnings,
        summary=(f"{len(reqs)} requirements: " + ", ".join(f"{n} {k}" for k, n in counts.items() if n) + "."
                 if reqs else "No supported requirements could be evaluated; request a readable specification or human review."),
        confidence=round(assessed / len(reqs), 3) if reqs else 0.0,
        confidence_basis=(
            f"{assessed}/{len(reqs)} requirements have a readable buyer value and a readable alternate value; "
            "missing, unreadable, conflicting and needs-review items lower coverage."
        ) if reqs else "No requirement pairs could be evaluated.",
        needs_human=review,
        limitations=[
            "Explicit obligations outside recognized fields are held for review. Nonstandard prose and headers can still need manual review.",
            "A complies result is a document comparison, not an engineering approval or a certified equivalent.",
            "Table values stay withheld when the offered model column cannot be identified.",
        ],
    )


def compare_revisions(
    doc_a: ParsedDocument,
    doc_b: ParsedDocument,
    offered_model: Optional[str] = None,
) -> dict[str, Any]:
    """Semantic revision comparison between two versions of a specification or submittal."""
    fields_a = extract_document(doc_a, offered_model)
    fields_b = extract_document(doc_b, offered_model)
    all_fields = sorted(set(fields_a) | set(fields_b))
    field_changes: list[dict[str, Any]] = []
    for name in all_fields:
        fa = fields_a.get(name) or FieldValue(field=name, status="not_stated")
        fb = fields_b.get(name) or FieldValue(field=name, status="not_stated")
        if fa.status != "documented" and fb.status != "documented":
            continue
        if "could_not_read" in (fa.status, fb.status) or "conflicting" in (fa.status, fb.status):
            kind = "unresolved"
        elif fa.status == "not_stated" and fb.status == "documented":
            kind = "added"
        elif fa.status == "documented" and fb.status == "not_stated":
            kind = "removed"
        else:
            same = _same(fa, fb)
            if same is True and fa.qualifier == fb.qualifier:
                continue
            kind = "modified"
        field_changes.append({
            "field": name,
            "label": FIELD_LABELS.get(name, name),
            "kind": kind,
            "from_status": fa.status,
            "to_status": fb.status,
            "from_value": _display(fa),
            "to_value": _display(fb),
            "unit": fb.unit or fa.unit,
            "from_qualifier": fa.qualifier,
            "to_qualifier": fb.qualifier,
            "from_evidence": [e.model_dump() for e in fa.evidence],
            "to_evidence": [e.model_dump() for e in fb.evidence],
        })

    stds_a = {s.canonical_id: s for s in STD.extract_standards(doc_a)}
    stds_b = {s.canonical_id: s for s in STD.extract_standards(doc_b)}
    std_added = sorted(set(stds_b) - set(stds_a))
    std_removed = sorted(set(stds_a) - set(stds_b))
    std_version_changes = [
        {"canonical_id": cid, "from_year": stds_a[cid].year, "to_year": stds_b[cid].year}
        for cid in sorted(set(stds_a) & set(stds_b))
        if stds_a[cid].year != stds_b[cid].year
    ]

    obs_a = {c["quote"]: c["obligation_level"] for c in classify_obligations(doc_a)}
    obs_b = {c["quote"]: c["obligation_level"] for c in classify_obligations(doc_b)}
    clauses_added = [{"quote": q, "obligation_level": obs_b[q]} for q in sorted(set(obs_b) - set(obs_a))]
    clauses_removed = [{"quote": q, "obligation_level": obs_a[q]} for q in sorted(set(obs_a) - set(obs_b))]

    return {
        "from_document": doc_a.name,
        "to_document": doc_b.name,
        "from_revision": doc_a.effective_revision,
        "to_revision": doc_b.effective_revision,
        "field_changes": field_changes,
        "standard_changes": {
            "added": std_added,
            "removed": std_removed,
            "version_changes": std_version_changes,
        },
        "clause_changes": {
            "added": clauses_added,
            "removed": clauses_removed,
        },
        "summary": (
            f"{len(field_changes)} field change(s), "
            f"{len(std_added) + len(std_removed) + len(std_version_changes)} standard change(s), "
            f"{len(clauses_added) + len(clauses_removed)} obligation clause change(s)."
        ),
    }


_LINK_STOPWORDS = {
    "shall", "must", "with", "that", "this", "from", "have", "unit", "each", "provided",
    "equipment", "required", "minimum", "maximum", "supplier", "vendor", "buyer", "project",
}


def link_requirement_evidence(
    spec_doc: ParsedDocument,
    cand_doc: ParsedDocument,
    reqs: list[RequirementCheck],
) -> list[dict[str, Any]]:
    """Link requirements across pages of `spec_doc` and `cand_doc` via direct fields, standards, and key terms."""
    links: list[dict[str, Any]] = []
    cand_stds = STD.extract_standards(cand_doc)
    from .extract import verify_quote

    cand_pages = {p.number: p.raw_text or p.text for p in cand_doc.pages if p.status == "ok"}

    for req in reqs:
        spec_pages = sorted({ev.page for ev in req.requirement_evidence if ev.page > 0})
        cand_ev_pages = sorted({
            ev.page for ev in req.submittal_evidence
            if ev.sha256 == cand_doc.sha256 and ev.page in cand_pages
            and verify_quote(cand_pages[ev.page], ev.quote)
        })
        if cand_ev_pages:
            links.append({
                "field": req.field,
                "label": req.label,
                "spec_pages": spec_pages,
                "candidate_pages": cand_ev_pages,
                "link_type": "direct_field",
                "matched_terms": [req.field],
                "authoritative_use": False,
            })
            continue

        # Cross-page linking for unassessed / missing requirements using standards or technical keywords
        req_text = " ".join(ev.quote for ev in req.requirement_evidence)
        matched_pages: set[int] = set()
        matched_terms: set[str] = set()
        for cs in cand_stds:
            if cs.canonical_id.lower() in req_text.lower():
                matched_pages.add(cs.page)
                matched_terms.add(cs.canonical_id)
        if not matched_pages and req_text:
            tokens = [
                t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9\-]{3,}", req_text)
                if t.lower() not in _LINK_STOPWORDS
            ]
            # Use distinctive tokens (up to 6) to find candidate pages
            for tok in tokens[:6]:
                for pnum, ptext in cand_pages.items():
                    if re.search(rf"\b{re.escape(tok)}\b", ptext, re.I):
                        matched_pages.add(pnum)
                        matched_terms.add(tok)
        if matched_pages:
            links.append({
                "field": req.field,
                "label": req.label,
                "spec_pages": spec_pages,
                "candidate_pages": sorted(matched_pages),
                "link_type": "cross_page_keyword" if not any(t.isupper() for t in matched_terms) else "standard_match",
                "matched_terms": sorted(matched_terms),
                "authoritative_use": False,
            })
    return links


def coverage_gap_report(
    doc: ParsedDocument,
    fields: Optional[dict[str, FieldValue]] = None,
) -> dict[str, Any]:
    """Summarize extraction coverage, unreadable/drawing pages, and unassessed obligations for `doc`."""
    extracted = fields if fields is not None else extract_document(doc)
    documented = sorted(k for k, v in extracted.items() if v.status == "documented")
    missing = sorted(k for k, v in extracted.items() if v.status == "not_stated")
    unreadable_fields = sorted(k for k, v in extracted.items() if v.status == "could_not_read")
    conflicting = sorted(k for k, v in extracted.items() if v.status == "conflicting")

    unreadable_pages = [p.number for p in doc.pages if p.status != "ok"]
    ocr_review_pages = [p.number for p in doc.pages if p.ocr_text]
    drawing_pages = [p.number for p in doc.pages if p.drawing_detected]
    obligations = classify_obligations(doc)

    gaps: list[dict[str, Any]] = []
    if unreadable_pages:
        gaps.append({
            "kind": "unreadable_page",
            "pages": unreadable_pages,
            "detail": f"Pages {unreadable_pages} have no readable text layer.",
            "recommended_action": "Request a text-selectable PDF or complete human OCR review.",
        })
    if doc.needs_engineering_drawing_review:
        gaps.append({
            "kind": "engineering_drawing",
            "pages": drawing_pages,
            "detail": doc.drawing_metadata.get("review_reason", "Engineering drawing / SLD detected."),
            "recommended_action": "Have an engineer visually review title blocks, dimensions, and SLDs.",
        })
    for fname in conflicting:
        gaps.append({
            "kind": "conflicting_field",
            "field": fname,
            "detail": "; ".join(extracted[fname].notes) or f"{fname} has conflicting values.",
            "recommended_action": f"Confirm the authoritative value for {FIELD_LABELS.get(fname, fname)}.",
        })
    for fname in unreadable_fields:
        gaps.append({
            "kind": "unreadable_field",
            "field": fname,
            "detail": "; ".join(extracted[fname].notes) or f"{fname} could not be read.",
            "recommended_action": f"Supply a readable value for {FIELD_LABELS.get(fname, fname)}.",
        })

    total = len(extracted)
    return {
        "document": doc.name,
        "role": doc.role,
        "total_pages": len(doc.pages),
        "readable_pages": [p.number for p in doc.pages if p.status == "ok"],
        "unreadable_pages": unreadable_pages,
        "ocr_review_pages": ocr_review_pages,
        "drawing_pages": drawing_pages,
        "needs_engineering_drawing_review": doc.needs_engineering_drawing_review,
        "documented_fields": documented,
        "missing_fields": missing,
        "unreadable_fields": unreadable_fields,
        "conflicting_fields": conflicting,
        "coverage_ratio": round(len(documented) / total, 3) if total else 0.0,
        "obligations_summary": {
            "total": len(obligations),
            "mandatory": sum(1 for o in obligations if o["obligation_level"] == "mandatory"),
            "conditional": sum(1 for o in obligations if o["obligation_level"] == "conditional"),
            "optional": sum(1 for o in obligations if o["obligation_level"] == "optional"),
        },
        "gaps": gaps,
    }
