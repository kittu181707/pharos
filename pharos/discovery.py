"""find_alternatives: evidence-linked candidates from a supplied or opt-in public library.

Every candidate comes from a library document (a datasheet, or a row of a CSV catalogue) and is checked
against the buyer's requirements with the same logic as check_submittal, citing both sides. Nothing is
generated: an empty library, or one with no model that meets the requirements, returns none_supported.
"""
from __future__ import annotations

import csv
import io
import math
from decimal import Decimal
import re
from typing import Any, Optional

from .compare import applicable_fields, preserve_footnote_review_unless_restated, requirement_checks, unassessed_requirements
from .revision_coverage import revision_reviewer
from .spec_reference_coverage import preserve_reference_review
from .context import CaseContext
from .extract import (
    _IEC_GROUP, _MAN_RE, _MODEL_STRONG, _WORD_FAMILIES, FIELD_UNITS, _iec_family, extract_document, scan_identity,
)
from .ingest import ParsedDocument
from .public_equivalents import product_catalogue, review_scope
from .schemas import AlternativesResult, Candidate, Evidence, FieldValue, PublicCatalogueSearch
from .tables import model_tables

CSV_NUMERIC = {
    "rated_kva", "primary_voltage_v", "secondary_voltage_v", "impedance_pct", "xd_subtransient_pct", "total_weight_kg",
    "heaviest_transport_weight_kg", "shipping_total_weight_kg", "heat_loss_kw", "lead_time_weeks", "rated_voltage_kv",
    "continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv", "frequency_hz",
}
CSV_TEXT = {"manufacturer", "model", "winding_config", "nema_type"}


def _csv_candidates(doc: ParsedDocument) -> list[tuple[str, dict[str, FieldValue], str]]:
    text = doc.pages[0].text if doc.pages else ""
    rows = csv.reader(io.StringIO(text, newline=""))
    header = [h.strip() for h in next(rows, [])]
    if not header or len(set(header)) != len(header):
        return []
    raw_lines = text.splitlines(keepends=True)
    out = []
    end = rows.line_num
    for i, row in enumerate(rows, start=1):
        line = "".join(raw_lines[end:rows.line_num])
        end = rows.line_num
        if not any(c.strip() for c in row) or len(row) != len(header):
            continue
        rec = dict(zip(header, row))
        ev = Evidence(document=doc.name, role="library", revision=doc.effective_revision, sha256=doc.sha256, page=i, quote=line.strip(), verified=True)
        fields: dict[str, FieldValue] = {}
        for name in CSV_NUMERIC | CSV_TEXT:
            raw = (rec.get(name) or "").strip()
            if not raw:
                fields[name] = FieldValue(field=name, status="not_stated", unit=FIELD_UNITS.get(name), confidence=0.85, notes=["the catalogue row leaves this blank"])
            elif name in CSV_NUMERIC:
                try:
                    value = float(raw.replace(",", ""))
                    if not math.isfinite(value):
                        raise ValueError("catalogue number must be finite")
                    decimal_text = raw if name == "impedance_pct" and re.fullmatch(r"\d{1,3}(?:\.\d{1,8})?", raw) else None
                    fields[name] = FieldValue(
                        field=name, status="documented", value=value, unit=FIELD_UNITS.get(name),
                        evidence=[ev], confidence=0.9,
                        detail={"catalogue_impedance_pct_text": decimal_text} if decimal_text else None,
                    )
                except ValueError:
                    fields[name] = FieldValue(field=name, status="could_not_read", unit=FIELD_UNITS.get(name), evidence=[ev], notes=[f"'{raw}' is not a number"])
            else:
                val = raw
                if name == "winding_config":
                    g = _IEC_GROUP.search(raw)
                    val = (_iec_family(g.group(1)) if g else None) or next((fam for rx, fam in _WORD_FAMILIES if rx.search(raw)), raw)
                if name == "nema_type":
                    val = re.sub(r"^(?:NEMA|type|enclosure)[\s:=-]*", "", raw, flags=re.I).strip() or raw
                fields[name] = FieldValue(field=name, status="documented", value=val, evidence=[ev], confidence=0.9)
        out.append((f"row {i}", fields, rec.get("model", "").strip()))
    return out


def _split_model_sections(doc: ParsedDocument) -> list[tuple[str, ParsedDocument, str]]:
    """Split a multi-page or multi-model catalogue into one record per labelled model, each with only its own lines.

    A catalogue that gives each model its own datasheet page, or its own ``Model:`` block, must never let one
    model's rating answer for another. Lines before the first model label are shared headings. Page numbers are
    kept so a citation still points at the page the model's own value sits on. Fewer than two distinct models
    means this is a single datasheet and nothing is split.
    """
    if not doc.pages or any(p.status != "ok" for p in doc.pages):
        return []
    shared: list[tuple[int, str]] = []
    sections: list[dict[str, Any]] = []
    for page in doc.pages:
        for raw in page.text.splitlines():
            line = raw.strip().lstrip("• ")
            match = _MODEL_STRONG.match(line)
            if match is not None:
                model = " ".join(match.group(1).split())
                if sections and _norm_model(sections[-1]["model"]) == _norm_model(model):
                    sections[-1]["lines"].append((page.number, raw))
                    continue
                lines: list[tuple[int, str]] = []
                tail = shared if not sections else sections[-1]["lines"]
                if tail and tail[-1][0] == page.number and _MAN_RE.match(tail[-1][1].strip().lstrip("• ")):
                    lines.append(tail.pop())  # the maker line printed just above the model label belongs to it
                lines.append((page.number, raw))
                sections.append({"model": model, "page": page.number, "lines": lines})
            elif sections:
                sections[-1]["lines"].append((page.number, raw))
            else:
                shared.append((page.number, raw))
    if len({_norm_model(section["model"]) for section in sections}) < 2:
        return []
    out = []
    for section in sections:
        keep = [*shared, *section["lines"]]
        pages = []
        for page in doc.pages:
            text = chr(10).join(line for number, line in keep if number == page.number)
            if text.strip():
                pages.append(page.model_copy(update={"text": text, "raw_text": None, "aligned_cells": {}, "ruled_tables": []}))
        out.append((f"p.{section['page']}, model '{section['model']}'",
                    doc.model_copy(update={"pages": pages}), section["model"]))
    return out


def _doc_candidates(doc: ParsedDocument) -> list[tuple[str, dict[str, FieldValue], Optional[str]]]:
    """One candidate per model column of a multi-model table, else one for the whole datasheet."""
    models: list[tuple[int, list[str]]] = []
    for p in doc.pages:
        if p.status == "ok":
            models.extend((t.page, t.models) for t in model_tables(p) if t.models)
    out: list[tuple[str, dict[str, FieldValue], Optional[str]]] = []
    if models:
        first_seen: dict[str, tuple[int, str]] = {}
        for page, names in models:
            for model in names:
                # A numerical rating column, by itself, is not an orderable model number.
                if model.isdecimal():
                    continue
                first_seen.setdefault(model.casefold(), (page, model))
        for page, model in first_seen.values():
            out.append((f"p.{page}, model '{model}'", extract_document(doc, model), model))
        if out:
            return out
        return [("model unspecified", extract_document(doc, None), None)]
    if (sections := _split_model_sections(doc)):
        return [(ref, extract_document(part, model), model) for ref, part, model in sections]
    _mans, mods = scan_identity(doc)
    values = {str(c.value) for c in mods}
    model = values.pop() if len(values) == 1 else None
    if not model:
        first_page = [line.strip() for p in doc.pages[:1] if p.status == "ok"
                      for line in p.text.splitlines() if line.strip()]
        if any(re.search(r"\b(?:product data sheet|product datasheet|technical data sheet)\b", line, re.I)
               for line in first_page[:4]):
            standalone = {line for line in first_page[:12]
                          if _STANDALONE_ORDER_CODE.fullmatch(line)}
            model = next(iter(standalone)) if len(standalone) == 1 else None
        if not model:  # a datasheet title often carries the designation: 'DATASHEET - Maker IV-1000'
            tok = _MODEL_TOKEN.findall(" ".join(first_page[:3]))
            model = tok[0] if len(set(tok)) == 1 else None
    return [("whole document", extract_document(doc, None), model)]


_ORIG_LINE = re.compile(r"(?:original\s+model|basis\s+of\s+design|baseline\s+model|specified\s+model)[^:\n]*:\s*(?P<v>[^\n]+)", re.I)
_STANDALONE_ORDER_CODE = re.compile(r"(?=[A-Z0-9/-]*\d)[A-Z]{2}[A-Z0-9/-]{4,39}")
_MODEL_TOKEN = re.compile(r"\b[A-Z]{1,6}-?\d{2,5}[A-Z]{0,3}(?:[-/][A-Z0-9]+)*\b")


def _norm_model(m: str) -> str:
    return re.sub(r"[^a-z0-9]", "", m.lower())


def _original_models(ctx: CaseContext) -> set[str]:
    """Models the buyer already has (named by the original document or by the specification), never offered back as alternatives."""
    out: set[str] = set()
    if ctx.has("original"):
        om = ctx.f("original", "model")
        if om.status == "documented":
            out.add(_norm_model(str(om.value)))
    spec = ctx.docs.get("spec")
    for p in (spec.pages if spec else []):
        for m in _ORIG_LINE.finditer(p.text if p.status == "ok" else ""):
            toks = _MODEL_TOKEN.findall(m.group("v"))
            out.update(_norm_model(t) for t in toks)
    return out


_IMPEDANCE_READING = re.compile(
    r"^\s*(?:impedance(?:\s*\(%[zZ]\))?|%\s*[zZ])\s*[:=]\s*"
    r"(\d{1,3}(?:\.\d{1,8})?)\s*(?:%|percent)\s*\.?\s*$", re.I,
)


def _impedance_rounding_overlaps(spec: FieldValue | None, offered: FieldValue | None) -> bool:
    """Flag a possible near-boundary quote; never clear an engineering requirement."""
    if (spec is None or offered is None or spec.field != "impedance_pct"
            or offered.field != spec.field or spec.unit != "%" or offered.unit != "%"
            or spec.status != "documented" or offered.status != "documented"
            or not isinstance(spec.detail, dict) or not offered.evidence
            or not all(e.verified for e in offered.evidence) or offered.qualifier is not None):
        return False
    keys: set[str] = set()
    if isinstance(offered.detail, dict) and (token := offered.detail.get("catalogue_impedance_pct_text")):
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,8})?", str(token)):
            keys.add(token)
    else:
        for ev in offered.evidence:
            if (match := _IMPEDANCE_READING.fullmatch(ev.quote)) is not None:
                keys.add(match[1])
            else:
                return False
    if len(keys) != 1:
        return False
    token = next(iter(keys))
    if not isinstance(offered.value, (int, float)) or not isinstance(spec.value, (int, float)):
        return False
    observed, nominal = Decimal(token), Decimal(str(spec.value))
    if observed != Decimal(str(offered.value)):
        return False
    bounds = spec.detail.get("range")
    tol = spec.detail.get("tolerance_pct")
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in bounds):
        lower, upper = sorted(Decimal(str(v)) for v in bounds)
    elif isinstance(tol, (int, float)) and math.isfinite(tol) and 0 <= tol < 100 and nominal.is_finite():
        band = nominal * Decimal(str(tol)) / 100
        lower, upper = nominal - band, nominal + band
    else:
        return False
    half_increment = Decimal("0.5") * Decimal(10) ** observed.as_tuple().exponent
    return (observed < lower <= observed + half_increment or observed - half_increment <= upper < observed)



def find_alternatives(ctx: CaseContext, max_candidates: int = 10, *,
                      public_catalogue: PublicCatalogueSearch | None = None) -> AlternativesResult:
    if not ctx.has("spec"):
        raise ValueError("find_alternatives needs a 'spec' (buyer requirements) document")
    lib = [d for k, d in ctx.docs.items() if k.startswith("library:")]
    spec_f = ctx.fields.get("spec", {})
    fields = applicable_fields(ctx)
    originals = _original_models(ctx)
    used = [f for f in fields if spec_f.get(f) is not None and spec_f[f].status in {"documented", "conflicting"} and f not in {"manufacturer", "model", "lead_time_start"}]
    cands: list[Candidate] = []
    sources = [(doc, _csv_candidates(doc) if doc.kind == "csv" else _doc_candidates(doc), False) for doc in lib]
    limits = ["Searches only the library supplied by the caller; it is not an open-market search."]
    catalogue_review = []
    if public_catalogue is not None:
        limits = ["Public search covers indexed manufacturer datasheet excerpts (dry-type/liquid transformers, UPS, diesel generators). Confirm the full exact-model submittal."]
        if ctx.equipment_type in {"transformer", "ups", "generator"}:
            catalogue_review = review_scope(ctx.docs["spec"], spec_f, equipment_type=ctx.equipment_type)
            original = ctx.f("original", "manufacturer")
            excluded = [name for name in (public_catalogue.exclude_manufacturer, original.value)
                        if isinstance(name, str) and name.strip()]
            sources.extend((doc, entries, True) for doc, entries in product_catalogue(ctx.equipment_type, excluded, spec=ctx.docs["spec"]))
        else:
            limits.append("The public index has no records for the requested equipment type.")
    for doc, entries, indexed in sources:
        review_revisions = revision_reviewer(ctx.docs["spec"], doc) if not indexed else None
        for ref, f, model in entries:
            if model and _norm_model(model) in originals:
                continue
            reqs = requirement_checks(fields, spec_f, f, doc)
            for row in reqs:
                if row.field == "impedance_pct" and row.verdict == "deviates" and _impedance_rounding_overlaps(
                    spec_f.get(row.field), f.get(row.field),
                ):
                    # The quoted nominal is outside the band, but at its stated precision the
                    # value could fall on either side of the limit. Neither a hard shortfall nor
                    # compliance is supportable: hand the decision to a person.
                    row.verdict = "needs_review"
                    row.notes = [*row.notes, "Reported rounding may overlap the limit; confirm exact guaranteed impedance."]
            reqs.extend(unassessed_requirements(ctx.docs["spec"], reqs))
            reqs = preserve_footnote_review_unless_restated(ctx.docs["spec"], reqs)
            reqs = preserve_reference_review(ctx.docs["spec"], reqs)
            if review_revisions is not None:
                reqs = review_revisions(reqs)
            man = f.get("manufacturer")
            lt = f.get("lead_time_weeks")
            pclass = f.get("_product_class")
            matches_list = [f"{r.label}: {r.submittal_value} ({r.basis})" for r in reqs if r.verdict == "complies"]
            shortfalls = [f"{r.label}: {r.submittal_value} against {r.basis}" for r in reqs if r.verdict == "deviates"]
            open_pts = [f"{r.label}: {r.verdict}" for r in reqs if r.verdict not in {"complies", "deviates"}]
            if not reqs:
                open_pts.append("No supported buyer requirements could be evaluated. Request the requirements before proposing an equivalent.")
            if indexed:
                open_pts.extend(catalogue_review)
                if ctx.equipment_type == "transformer" and not {"rated_kva", "frequency_hz"}.issubset(used):
                    open_pts.append("Provide the required kVA and frequency before shortlisting an indexed transformer.")
            notes: list[str] = []
            if not model:
                notes.append("the datasheet does not state a model designation; it cannot be ordered from this document alone")
            if any(re.search(r"\boption(al|s)?\b", p.text, re.I) for p in doc.pages if p.status == "ok"):
                notes.append("the document mentions options: confirm the exact configuration offered")
            verdict = "falls_short" if shortfalls else "needs_confirmation" if (open_pts or not model) else "supported"
            cands.append(Candidate(
                confidence=min((r.confidence for r in reqs), default=0.0) if model else 0.0,
                confidence_basis="Lowest requirement evidence score; zero without an identified model and evaluated requirements.",
                manufacturer=str(man.value) if man and man.status == "documented" else None, model=model or None,
                product_class=str(pclass.value) if pclass and pclass.status == "documented" else None,
                verdict=verdict,
                library_document=doc.name, library_ref=ref, requirements=reqs, matched=len(matches_list),
                matches=matches_list, shortfalls=shortfalls, open_points=open_pts, unknown=list(open_pts),
                lead_time_weeks=float(lt.value) if lt and lt.status == "documented" else None, notes=notes,
            ))
    order = {"supported": 0, "needs_confirmation": 1, "falls_short": 2}
    cands.sort(key=lambda c: (order[c.verdict], -c.matched, len(c.shortfalls), c.manufacturer or "", c.model or ""))
    shown = cands[:max_candidates]
    mans = sorted({c.manufacturer for c in cands if c.manufacturer})
    n_s, n_c, n_f = (sum(1 for c in cands if c.verdict == v) for v in order)
    documents = list(dict.fromkeys(doc.name for doc, _, _ in sources))
    if documents:
        summary = (f"{len(cands)} model(s) found in {len(documents)} library document(s): "
                   f"{n_s} supported, {n_c} need confirmation, {n_f} fall short.")
    elif public_catalogue is not None:
        summary = "No candidate documents were available for this search."
    else:
        summary = "No library was supplied, so no candidate can be proposed."
    return AlternativesResult(
        case_id=ctx.case_id, equipment_type=ctx.equipment_type, requirements_used=used, library_documents=documents,
        confidence=max((c.confidence for c in cands if c.verdict == "supported"), default=0.0),
        confidence_basis="Best supported candidate's weakest requirement evidence; applies only to this library and the evaluated fields.",
        needs_human=[
            f"{c.manufacturer or 'Candidate'} {c.model or ''}: "
            + ("request a submittal for the exact configuration." if c.verdict == "supported"
               else "; ".join(c.shortfalls + c.open_points) or "confirm the unstated requirement.")
            for c in shown
        ][:20],
        limitations=[*limits,
            "A library listing is not stock, an offer, a price or a certified equivalent.",
            "Every proposal needs a supplier submittal checked with check_submittal.",
        ],
        manufacturers_considered=mans, candidates=shown, none_supported=n_s == 0,
        summary=summary,
    )
