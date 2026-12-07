"""compare_substitution: what changed between spec, original equipment and the alternate."""
from __future__ import annotations

import re

from typing import Any, Optional

from . import standards as STD
from . import units as U
from .context import CaseContext
from .extract import (
    EQUIPMENT_FIELDS,
    FIELD_LABELS,
    SPEC_DIRECTIVE,
    SPEC_OBLIGATION,
    classify_obligation,
    classify_obligations,
    extract_document,
    spec_clause_view,
)
from .ingest import ParsedDocument
from .schemas import SubmittalCheck, CompareResult, Difference, Evidence, FieldComparison, FieldValue, RequirementCheck, SupplierGap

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


def applicable_fields(ctx: CaseContext) -> list[str]:
    if ctx.equipment_type == "switchgear":
        return list(SWITCHGEAR_FIELDS)
    extra = [
        f for f in OPTIONAL_FIELDS
        if any(ctx.fields.get(r, {}).get(f) and ctx.fields[r][f].status == "documented" for r in ("spec", "original", "alternate"))
    ]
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


def spec_deviation(spec: FieldValue, alt: FieldValue) -> Optional[bool]:
    """True when the alternate breaks a documented spec requirement; None when it cannot be judged."""
    if spec.status != "documented" or alt.status != "documented":
        return None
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
    if isinstance(s, (int, float)) and isinstance(a, (int, float)):
        rng = (spec.detail or {}).get("range") if isinstance(spec.detail, dict) else None
        if rng and len(rng) == 2:
            lo, hi = min(rng), max(rng)
            return not (lo - 1e-9 <= a <= hi + 1e-9)
        if spec.qualifier == "min" or (spec.qualifier is None and spec.field in CAPABILITY_FIELDS):
            return a < s and not U.same_number(a, s, rel=1e-3)
        if spec.qualifier == "max":
            return a > s and not U.same_number(a, s, rel=1e-3)
        if spec.field == "impedance_pct":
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
    rng = (spec.detail or {}).get("range") if isinstance(spec.detail, dict) else None
    if rng and len(rng) == 2:
        lo, hi = sorted(rng)
        return f"{U.fmt(lo)}–{U.fmt(hi)} {u} (range)".strip()
    val = f"{U.fmt(v) if isinstance(v, (int, float)) else v} {u}".strip()
    if spec.qualifier == "min":
        return f"at least {val}"
    if spec.qualifier == "max":
        return f"at most {val}"
    if spec.field in CAPABILITY_FIELDS:
        return f"at least {val} (an unqualified capability requirement is read as a minimum)"
    tol = (spec.detail or {}).get("tolerance_pct") if isinstance(spec.detail, dict) else None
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
            reqs.append(RequirementCheck(field=name, label=label, basis="the specification states conflicting values", verdict="conflicting",
                                         requirement_evidence=sp.evidence, notes=["the buyer's own specification is ambiguous; resolve it first"]))
            continue
        if sp.status != "documented":
            continue
        base = dict(field=name, label=label, requirement=_display(sp), unit=sp.unit, basis=_basis(sp), requirement_evidence=sp.evidence)
        if al.status == "documented":
            dev = spec_deviation(sp, al)
            verdict = "needs_review" if dev is None else ("deviates" if dev else "complies")
            reqs.append(RequirementCheck(**base, submittal_value=_display(al), verdict=verdict,
                                         submittal_evidence=al.evidence, confidence=min(sp.confidence, al.confidence) if dev is not None else 0.0,
                                         notes=al.notes if dev is not None else ["Cannot compare these values on a common basis; confirm the labelled axes."]))
        elif al.status == "conflicting":
            reqs.append(RequirementCheck(**base, verdict="conflicting", submittal_evidence=al.evidence, notes=al.notes or ["the document states conflicting values"]))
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


def _coverage_clauses(spec_doc):
    from .extract import _lines

    requirement_section = False
    for page, line in _lines(spec_doc):
        if _REQUIREMENTS_HEADER.fullmatch(line) or _TABLE_REQUIREMENTS_HEADER.fullmatch(line):
            requirement_section = True
            continue
        if _SECTION_HEADER.fullmatch(line) or _NUMBERED_HEADER.fullmatch(line):
            requirement_section = False
        for raw in re.split(r";|(?<=[.!?])\s+", line):
            candidate = _LIST_PREFIX.sub("", raw.strip())
            if (SPEC_OBLIGATION.search(candidate) or SPEC_DIRECTIVE.match(candidate) or _REQUIREMENT_LABEL.search(candidate)
                    or _BARE_INSULATION_CLASS.fullmatch(candidate)
                    or (requirement_section and _LABELLED_VALUE.search(candidate))):
                yield page, raw.strip()


_SUBSTITUTION_PROCEDURE = re.compile(
    r"^(?:requests? for substitution|substitution requests?) (?:shall|must) (?:state|list|disclose) (?:all |any )?(?:deviations|exceptions)(?: from the (?:specified |listed )?values(?: above)?)?[.]?$",
    re.I,
)


def unassessed_requirements(spec_doc, assessed: list) -> list:
    """Cite explicit obligations that the structured equipment checks cannot account for."""
    from .extract import _evidence, norm_ws
    from .schemas import RequirementCheck

    coverage: dict[int, set[str]] = {}
    for result in assessed:
        for ev in result.requirement_evidence:
            if ev.verified and ev.sha256 == spec_doc.sha256:
                coverage.setdefault(ev.page, set()).update(norm_ws(part).casefold() for part in ev.quote.split(" | "))
    unresolved = []
    seen = set()
    view = spec_clause_view(spec_doc)
    for page, clause in _coverage_clauses(view):
        native_quote = norm_ws(view.quote_map.get(clause, clause))
        key = (page, native_quote.casefold())
        if key in seen or key[1] in coverage.get(page, set()):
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


def check_standards_compliance(spec_doc: ParsedDocument, alt_doc: ParsedDocument) -> tuple[list[RequirementCheck], list[str]]:
    """Compare referenced standards between spec and submittal; surface version mismatches and IEEE/IEC cross-references."""
    spec_stds = STD.extract_standards(spec_doc)
    alt_stds = STD.extract_standards(alt_doc)
    findings = STD.compare_standards(spec_stds, alt_stds)
    checks: list[RequirementCheck] = []
    warnings: list[str] = []
    for f in findings:
        if f.kind not in {"version_mismatch", "cross_reference_family"}:
            continue
        req_ev = [
            Evidence(
                document=spec_doc.name,
                role=spec_doc.role,
                revision=spec_doc.effective_revision,
                sha256=spec_doc.sha256,
                page=f.spec_standard.page,
                quote=f.spec_standard.quote,
            )
        ] if f.spec_standard else []
        sub_ev = [
            Evidence(
                document=alt_doc.name,
                role=alt_doc.role,
                revision=alt_doc.effective_revision,
                sha256=alt_doc.sha256,
                page=f.submittal_standard.page,
                quote=f.submittal_standard.quote,
            )
        ] if f.submittal_standard else []
        verdict = "deviates" if f.kind == "version_mismatch" else "needs_review"
        checks.append(RequirementCheck(
            field=f"standard:{f.canonical_id}",
            label=f"Standard {f.canonical_id}",
            requirement=f.spec_standard.raw if f.spec_standard else f.canonical_id,
            basis=f.message,
            submittal_value=f.submittal_standard.raw if f.submittal_standard else None,
            verdict=verdict,
            requirement_evidence=req_ev,
            submittal_evidence=sub_ev,
            confidence=0.9 if verdict == "deviates" else 0.5,
            notes=[f.message],
        ))
        warnings.append(f.message)
    return checks, warnings


def check_submittal(ctx: CaseContext) -> SubmittalCheck:

    if not ctx.has("alternate"):
        raise ValueError("check_submittal needs an 'alternate' (supplier submittal) document")
    if not ctx.has("spec"):
        raise ValueError("check_submittal needs a 'spec' (buyer specification) document")
    reqs = requirement_checks(applicable_fields(ctx), ctx.fields.get("spec", {}), ctx.fields.get("alternate", {}), ctx.docs["alternate"])
    reqs.extend(unassessed_requirements(ctx.docs["spec"], reqs))
    std_checks, std_warnings = check_standards_compliance(ctx.docs["spec"], ctx.docs["alternate"])
    reqs.extend(std_checks)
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
        if fa.status != "documented" and fb.status == "documented":
            kind = "added"
        elif fa.status == "documented" and fb.status != "documented":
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
    cand_pages = {p.number: p.text for p in cand_doc.pages if p.status == "ok"}

    for req in reqs:
        spec_pages = sorted({ev.page for ev in req.requirement_evidence if ev.page > 0})
        cand_ev_pages = sorted({ev.page for ev in req.submittal_evidence if ev.page > 0})
        if cand_ev_pages:
            links.append({
                "field": req.field,
                "label": req.label,
                "spec_pages": spec_pages,
                "candidate_pages": cand_ev_pages,
                "link_type": "direct_field",
                "matched_terms": [req.field],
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
