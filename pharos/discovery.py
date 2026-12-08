"""find_alternatives: evidence-linked candidates from a supplied or opt-in public library.

Every candidate comes from a library document (a datasheet, or a row of a CSV catalogue) and is checked
against the buyer's requirements with the same logic as check_submittal, citing both sides. Nothing is
generated: an empty library, or one with no model that meets the requirements, returns none_supported.
"""
from __future__ import annotations

import csv
import io
import math
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
import re
from typing import Any, Optional
import unicodedata

from .compare import (
    applicable_fields, preserve_footnote_review_unless_restated, requirement_checks, unassessed_requirements,
)
from .revision_coverage import revision_reviewer
from .spec_reference_coverage import preserve_reference_review
from .context import CaseContext
from .sentence_view import sentence_view
from .extract import (
    _IEC_GROUP, _MAN_RE, _MENTION, _MODEL_STRONG, _WORD_FAMILIES, FIELD_UNITS, _evidence, _iec_family, extract_document,
    scan_identity,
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
_VARIANT_LABELS = {
    "order_code": ("order code", "ordering code", "order number", "catalog number", "catalogue number", "part number"),
    "configuration": ("configuration", "configuration id", "configuration code", "configuration number"),
    "product_revision": ("product revision", "model revision", "hardware revision", "equipment revision"),
}
_VARIANT_LINE = re.compile(
    r"^\s*(?P<label>" + "|".join(re.escape(label) for labels in _VARIANT_LABELS.values() for label in labels)
    + r")\s*[:=]\s*(?P<token>\S.*?)\s*$", re.I,
)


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
        for axis, labels in _VARIANT_LABELS.items():
            values = [rec[header].strip() for header in rec
                      if header.casefold().replace("_", " ").replace("-", " ") in (axis.replace("_", " "), *labels)
                      and rec[header].strip()]
            if values and len({_identity_token(value) for value in values}) == 1:
                fields[axis] = FieldValue(field=axis, status="documented", value=values[0], evidence=[ev])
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
    if (rows := _row_table_candidates(doc)):
        return rows
    if (sections := _split_model_sections(doc)):
        return [(ref, _attach_deferrals(_fields_with_variant(part, model), part), model) for ref, part, model in sections]
    if (entries := _entry_line_candidates(doc)):
        return entries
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
    return [("whole document", _attach_deferrals(_fields_with_variant(doc, None, use_labels=bool(model)), doc), model)]


# --------------------------------------------------------------------------------------------------
# Libraries that list one model per row of a delimited table, or one model per line of prose.
# --------------------------------------------------------------------------------------------------
_MODEL_HEADER = re.compile(
    r"^(?:model(?:\s+(?:no\.?|number|id|code|designation))?|type|catalog(?:ue)?(?:\s+(?:no\.?|number))?|cat\.?\s*no\.?|"
    r"part(?:\s+(?:no\.?|number))?|designation|product(?:\s+(?:code|name))?|order(?:ing)?\s+code)$", re.I)
_MAKER_HEADER = re.compile(r"^(?:manufacturer|maker|brand|make|vendor|supplier)$", re.I)
_RULE_LINE = re.compile(r"^[\s|:+\-=_]+$")
_MODEL_CELL = re.compile(r"(?=[\w./-]*[A-Za-z])(?=[\w./-]*\d)[\w./-]{3,40}")
_HEADER_UNITS = {
    "kva": "kVA", "mva": "MVA", "kv": "kV", "v": "V", "kw": "kW", "w": "W", "a": "A", "ka": "kA", "hz": "Hz",
    "db": "dB", "dba": "dBA", "c": "C", "°c": "C", "%": "%", "kg": "kg", "lb": "lb", "lbs": "lb", "t": "t",
    "mm": "mm", "in": "in", "min": "min", "h": "h", "hr": "h", "l": "L", "wk": "weeks", "weeks": "weeks",
}
_COLUMN_NAMES = [
    (re.compile(r"^(?:z|%z|z%|impedance|imp\.?)$", re.I), "Impedance", "%"),
    (re.compile(r"^(?:primary|pri\.?|hv|primary voltage|hv voltage)$", re.I), "Primary voltage", ""),
    (re.compile(r"^(?:secondary|sec\.?|lv|secondary voltage|lv voltage)$", re.I), "Secondary voltage", ""),
    (re.compile(r"^(?:bil|basic impulse level)$", re.I), "BIL", "kV"),
    (re.compile(r"^(?:sound|noise|sound level|sound pressure|noise level)$", re.I), "Sound level", ""),
    (re.compile(r"^(?:rise|temp(?:erature)? rise|winding rise)$", re.I), "Temperature rise", ""),
    (re.compile(r"^(?:weight|mass|total weight|total mass)$", re.I), "Total weight", ""),
    (re.compile(r"^(?:loss|losses|total losses)$", re.I), "Total losses", ""),
    (re.compile(r"^(?:winding|connection|vector group|vector)$", re.I), "Winding connection", ""),
    (re.compile(r"^(?:rating|capacity|power|rated power|kva rating)$", re.I), "Rated power", ""),
    (re.compile(r"^(?:efficiency|eff\.?)$", re.I), "Efficiency", ""),
    (re.compile(r"^(?:autonomy|runtime|run time|backup time)$", re.I), "Autonomy", ""),
    (re.compile(r"^(?:thdi|input thdi|thd)$", re.I), "Input THDi", ""),
]
_DEFERRAL = re.compile(
    r"\b(?:(?:contact|call|ask|consult|refer to)\s+(?:the\s+)?(?:factory|manufacturer|supplier|vendor|maker)|"
    r"(?:available\s+)?(?:on|upon)\s+request|to\s+be\s+(?:confirmed|determined|advised|announced)|tbd|tbc)\b",
    re.I)
_PLAIN_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _split_cells(line: str) -> list[str]:
    text = line.strip()
    if "|" in text:
        return [c.strip() for c in text.strip("|").split("|")]
    if "\t" in text:
        return [c.strip() for c in text.split("\t")]
    return [c.strip() for c in re.split(r"\s{2,}", text)]


def _column(cell: str) -> tuple[str, str]:
    """A header cell becomes (label, unit): 'BIL kV' -> ('BIL', 'kV'), 'Z %' -> ('Impedance', '%'), 'kVA' -> ('Rated power', 'kVA')."""
    tokens = cell.replace("(", " ").replace(")", " ").split()
    unit = ""
    while tokens and tokens[-1].casefold() in _HEADER_UNITS and (len(tokens) > 1 or tokens[-1].casefold() in {"kva", "mva"}):
        unit = unit or _HEADER_UNITS[tokens.pop().casefold()]
    label = " ".join(tokens)
    if not label and unit in {"kVA", "MVA"}:
        return "Rated power", unit
    for rx, canonical, default_unit in _COLUMN_NAMES:
        if rx.fullmatch(label):
            return canonical, unit or default_unit
    return (label or cell.strip()), unit


def _row_value(label: str, unit: str, cell: str) -> str:
    cell = cell.strip()
    volts = label in {"Primary voltage", "Secondary voltage"}
    if not unit and volts and re.match(r"\d", cell) and (
            not _PLAIN_NUMBER.fullmatch(cell) or float(cell.replace(",", "")) >= 1000):
        unit = "V"  # a bare voltage designation such as '12470GrdY/7200' or '480Y/277' is in volts
    if unit and (_PLAIN_NUMBER.fullmatch(cell) or volts):
        return f"{label}: {cell} {unit}"
    return f"{label}: {cell}"


def _row_table_candidates(doc: ParsedDocument) -> list[tuple[str, dict[str, FieldValue], Optional[str]]]:
    """One candidate per row of a delimited table that has a model column (no rule line or fixed header needed)."""
    if not doc.pages or any(p.status != "ok" for p in doc.pages):
        return []
    tables: list[dict[str, Any]] = []
    owned: dict[int, set[int]] = defaultdict(set)
    for page in doc.pages:
        lines = page.text.splitlines()
        i = 0
        while i < len(lines):
            cells = _split_cells(lines[i]) if lines[i].strip() else []
            model_col = next((k for k, c in enumerate(cells) if _MODEL_HEADER.fullmatch(c)), None)
            if len(cells) < 3 or model_col is None or len(set(cells)) != len(cells):
                i += 1
                continue
            body: list[tuple[int, list[str]]] = []
            j = i + 1
            while j < len(lines):
                if lines[j].strip() and _RULE_LINE.fullmatch(lines[j]):
                    j += 1
                    continue
                row = _split_cells(lines[j]) if lines[j].strip() else []
                if len(row) != len(cells) or not _MODEL_CELL.fullmatch(row[model_col]):
                    break
                body.append((j, row))
                j += 1
            if body:
                tables.append({"page": page, "header": cells, "model_col": model_col, "body": body})
                owned[page.number].update(range(i, j))
            i = max(j, i + 1)
    if not tables:
        return []
    shared = {page.number: [ln for k, ln in enumerate(page.text.splitlines()) if k not in owned[page.number]]
              for page in doc.pages}
    seen: set[str] = set()
    out: list[tuple[str, dict[str, FieldValue], Optional[str]]] = []
    for table in tables:
        page = table["page"]
        source_lines = page.text.splitlines()
        columns = [None if k == table["model_col"] else _column(c) for k, c in enumerate(table["header"])]
        for line_no, row in table["body"]:
            model = row[table["model_col"]].strip()
            if _norm_model(model) in seen:
                continue
            seen.add(_norm_model(model))
            raw_row = source_lines[line_no].strip()
            qmap = dict(doc.quote_map)
            synthetic: list[str] = []
            for k, cell in enumerate(row):
                if columns[k] is None or not cell:
                    continue
                label, unit = columns[k]
                line = f"Manufacturer: {cell}" if _MAKER_HEADER.fullmatch(table["header"][k]) else _row_value(label, unit, cell)
                synthetic.append(line)
                qmap[line] = raw_row
            pages = []
            for other in doc.pages:
                text = "\n".join([*shared[other.number], *(synthetic if other.number == page.number else [])])
                pages.append(other.model_copy(update={"text": text, "raw_text": other.raw_text or other.text,
                                                      "aligned_cells": {}, "ruled_tables": []}))
            part = doc.model_copy(update={"pages": pages, "quote_map": qmap})
            out.append((f"p.{page.number}, model '{model}'", _attach_deferrals(_fields_with_variant(part, model), part), model))
    return out


_ENTRY_LINE = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:(?:model|type|unit|product|catalog(?:ue)?(?:\s+(?:no\.?|number))?)\s+)?"
    r"(?P<model>(?=[\w./-]*[A-Za-z])(?=[\w./-]*\d)[\w./-]{3,40})\s*[:–—-]\s*(?P<rest>\S.*)$", re.I)
_ENTRY_NUMBER = re.compile(r"\d+(?:[.,]\d+)?\s*(?:k?va|mva|kv|v|kw|a|ka|%|hz|dba?|min|kg|c|°c)(?![A-Za-z])", re.I)


def _entry_line_candidates(doc: ParsedDocument) -> list[tuple[str, dict[str, FieldValue], Optional[str]]]:
    """One candidate per prose line that gives a model and its ratings ('Model X-100: 100 kVA, 13.8 kV, ...')."""
    if not doc.pages or any(p.status != "ok" for p in doc.pages):
        return []
    entries: list[dict[str, Any]] = []
    for page in doc.pages:
        continuing = False
        for raw in page.text.splitlines():
            match = _ENTRY_LINE.match(raw)
            if match and len(_ENTRY_NUMBER.findall(match["rest"])) >= 2 and re.search(r"[,;]", match["rest"]):
                entries.append({"model": match["model"], "page": page.number, "lines": [(page.number, raw)]})
                continuing = True
            elif continuing and raw.strip() and (raw[:1].isspace() or raw.lstrip()[:1] in "-*•("):
                entries[-1]["lines"].append((page.number, raw))
            else:
                continuing = False
    if len({_norm_model(e["model"]) for e in entries}) < 2:
        return []
    out = []
    seen: set[str] = set()
    for entry in entries:
        if _norm_model(entry["model"]) in seen:
            continue
        seen.add(_norm_model(entry["model"]))
        pages = []
        for page in doc.pages:
            text = "\n".join(line for number, line in entry["lines"] if number == page.number)
            if text.strip():
                pages.append(page.model_copy(update={"text": text, "raw_text": page.raw_text or page.text,
                                                     "aligned_cells": {}, "ruled_tables": []}))
        part = doc.model_copy(update={"pages": pages})
        out.append((f"p.{entry['page']}, model '{entry['model']}'",
                    _attach_deferrals(_fields_with_variant(part, entry["model"]), part), entry["model"]))
    return out


def _attach_deferrals(fields: dict[str, FieldValue], doc: ParsedDocument) -> dict[str, FieldValue]:
    """Keep lines that defer a value to the maker ('contact factory', 'on request', 'TBD') with their citations."""
    evidence: list[Evidence] = []
    topics: list[str] = []
    for page in doc.pages:
        if page.status != "ok":
            continue
        for raw in page.text.splitlines():
            if _DEFERRAL.search(raw):
                ev = _evidence(doc, page.number, raw.strip())
                if ev.verified:
                    evidence.append(ev)
                    topics.append(raw.strip())
    if evidence:
        fields["_deferrals"] = FieldValue(field="_deferrals", status="documented", evidence=evidence,
                                          detail={"topics": topics})
    return fields


def _mark_deferrals(reqs: list, f: dict[str, FieldValue]) -> dict[str, str]:
    """A requirement the library leaves unstated, where the library itself says to ask the maker, gets that line as citation."""
    claim = f.get("_deferrals")
    notes: dict[str, str] = {}
    if claim is None or not claim.evidence:
        return notes
    topics = (claim.detail or {}).get("topics", [])
    for row in reqs:
        if row.verdict != "missing":
            continue
        pattern = _MENTION.get(row.field)
        words = [w for w in re.findall(r"[a-z]{4,}", row.label.casefold()) if w not in {"level", "rated", "total"}]
        for ev, topic in zip(claim.evidence, topics):
            if (pattern is not None and pattern.search(topic)) or any(w in topic.casefold() for w in words):
                phrase = _DEFERRAL.search(topic).group(0)
                row.submittal_evidence = [ev]
                row.notes = [*row.notes, f"The library gives no value and defers to the maker ('{phrase}'); ask the supplier."]
                notes[row.field] = (f"{row.label}: not stated; the library says '{phrase}' ({ev.document}, p. {ev.page}: "
                                    f"{ev.quote}). Ask the supplier for a written value.")
                break
    return notes


_CLAUSE_START = re.compile(r"^[A-Za-z][A-Za-z .%/()-]{1,40}?\s+(?:[<>≤≥]=?\s*)?\d")


def _comma_clause_view(doc: ParsedDocument) -> ParsedDocument:
    """Put each 'label value unit' clause of a comma-separated requirement line on its own line.

    A qualifier such as 'maximum' or 'at least' then applies only to the clause it was written in, never to
    its neighbours on the same line. The text is unchanged: every clause is a verbatim part of the original line.
    """
    pages = []
    changed = False
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        lines = []
        for raw in page.text.splitlines():
            pieces = re.split(r",\s+(?=[A-Za-z])", raw.strip())
            clauses: list[str] = []
            for piece in pieces:
                if clauses and _CLAUSE_START.match(piece):
                    clauses.append(piece)
                elif clauses:
                    clauses[-1] += ", " + piece
                else:
                    clauses.append(piece)
            if len(clauses) > 2 or (len(clauses) == 2 and _CLAUSE_START.match(clauses[1]) and re.search(r"\d", clauses[0])):
                lines.extend(clauses)
                changed = True
            else:
                lines.append(raw)
        pages.append(page.model_copy(update={"text": chr(10).join(lines), "raw_text": page.raw_text or page.text}))
    return doc.model_copy(update={"pages": pages}) if changed else doc


_ORIG_LINE = re.compile(r"(?:original\s+model|basis\s+of\s+design|baseline\s+model|specified\s+model)[^:\n]*:\s*(?P<v>[^\n]+)", re.I)
_STANDALONE_ORDER_CODE = re.compile(r"(?=[A-Z0-9/-]*\d)[A-Z]{2}[A-Z0-9/-]{4,39}")
_MODEL_TOKEN = re.compile(r"\b[A-Z]{1,6}-?\d{2,5}[A-Z]{0,3}(?:[-/][A-Z0-9]+)*\b")


def _norm_model(m: str) -> str:
    return re.sub(r"[^a-z0-9]", "", m.lower())


def _identity_token(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", value).casefold() if ch.isalnum())


_LEGAL_SUFFIXES = frozenset({"inc", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "sa", "plc"})


def _maker_token(value: str) -> str:
    """Manufacturer identity: punctuation and a narrow set of trailing legal suffixes (Inc, LLC, Ltd, Corp, GmbH, S.A., PLC ...)
    do not make a different maker. Only trailing suffixes are removed and never the whole name."""
    text = unicodedata.normalize("NFKC", value).casefold().replace(".", "")
    words = re.findall(r"[^\W_]+", text)
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return "".join(words)


def _fields_with_variant(doc: ParsedDocument, model: str | None, *, use_labels: bool = True) -> dict[str, FieldValue]:
    fields = extract_document(doc, model)
    if not use_labels:
        return fields
    claims: dict[str, list[tuple[str, Evidence]]] = defaultdict(list)
    for page in doc.pages:
        if page.status != "ok":
            continue
        for line in page.text.splitlines():
            if match := _VARIANT_LINE.fullmatch(line):
                axis = next(key for key, labels in _VARIANT_LABELS.items() if match["label"].casefold() in labels)
                ev = _evidence(doc, page.number, line.strip())
                if ev.verified:
                    claims[axis].append((match["token"], ev))
    for axis, entries in claims.items():
        if len({_identity_token(value) for value, _ in entries}) == 1:
            fields[axis] = FieldValue(field=axis, status="documented", value=entries[0][0],
                                      evidence=[ev for _, ev in entries])
    return fields


@dataclass
class _CatalogueAssessment:
    candidate: Candidate
    claims: dict[str, FieldValue]

    def variant(self, axis: str) -> str:
        claim = self.claims.get(axis)
        if claim is None or not claim.evidence or not all(ev.verified for ev in claim.evidence):
            return ""
        token = _identity_token(str(claim.value))
        return "" if token in {"na", "none", "unknown", "notapplicable", "notstated", "tbd", "varies"} else token


_VERDICT_ORDER = {"supported": 0, "needs_confirmation": 1, "falls_short": 2}


def _candidate_order(candidate: Candidate) -> tuple:
    return (_VERDICT_ORDER[candidate.verdict], -candidate.matched, len(candidate.shortfalls),
            candidate.manufacturer or "", candidate.model or "")


def _same_claim(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(left, right, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(left, str) and isinstance(right, str):
        return " ".join(left.casefold().split()) == " ".join(right.casefold().split())
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_claim(left[key], right[key]) for key in left)
    return left == right


def _same_catalogue_value(left: FieldValue, right: FieldValue) -> bool:
    if left.unit != right.unit or left.status == "conflicting" or right.status == "conflicting":
        return False
    if left.field in {"primary_voltage_v", "secondary_voltage_v"}:
        a, b = ((value.detail or {}).get("basis") for value in (left, right))
        if {a, b} == {"LL", "LN"}:
            line, neutral = (left, right) if a == "LL" else (right, left)
            if ((neutral.detail or {}).get("wye")
                    and isinstance(line.value, (int, float)) and isinstance(neutral.value, (int, float))):
                return math.isclose(line.value, neutral.value * math.sqrt(3), rel_tol=0.005)
            return False  # two explicit incompatible bases without an established conversion
    return _same_claim(left.value, right.value)


def _resolve_catalogue_group(group: list[_CatalogueAssessment]) -> Candidate:
    # Use one supplier record as the basis, never assemble an invented configuration out of partial rows.
    candidate = min((item.candidate for item in group), key=_candidate_order)
    if len(group) == 1:
        return candidate
    claims: dict[str, list[FieldValue]] = defaultdict(list)
    for item in group:
        for field, value in item.claims.items():
            if value.status in {"documented", "conflicting"} and field not in {
                "manufacturer", "model", "lead_time_weeks", "lead_time_start", "_deferrals", *_VARIANT_LABELS
            }:
                claims[field].append(value)
    conflicts: dict[str, list[Evidence]] = {}
    for field, values in claims.items():
        # Prefer an explicit comparison basis so an initial unqualified voltage cannot hide two
        # contradictory, explicitly qualified statements.
        reference = next((value for value in values if (value.detail or {}).get("basis")), values[0])
        if len(values) > 1 and any(not _same_catalogue_value(reference, value) for value in values):
            conflicts[field] = list({
                (ev.document, ev.sha256, ev.page, ev.quote): ev for value in values for ev in value.evidence
            }.values())
    checks_by_field = defaultdict(list)
    for item in group:
        for check in item.candidate.requirements:
            checks_by_field[check.field].append(check)
    for field, checks in checks_by_field.items():
        if field not in conflicts and {"complies", "deviates"} <= {check.verdict for check in checks}:
            conflicts[field] = list({
                (ev.document, ev.sha256, ev.page, ev.quote): ev
                for check in checks for ev in check.submittal_evidence
            }.values())
    if not conflicts:
        return candidate
    prompt = "Conflicting catalogue claims describe the same maker and unresolved ordering/configuration identity."
    checks = []
    for row in candidate.requirements:
        if row.field in conflicts:
            row = row.model_copy(update={"verdict": "conflicting", "submittal_value": None,
                                         "submittal_evidence": conflicts[row.field], "confidence": 0.0,
                                         "notes": [*row.notes, prompt]})
        checks.append(row)
    origins = [f"{item.candidate.library_document}, {item.candidate.library_ref}" for item in group]
    known_fields = {row.field for row in checks}
    outside_requirements = [
        f"{field}: conflicting published claims: " + " versus ".join(
            f"{ev.document}, p./row {ev.page}: {ev.quote}" for ev in evidence
        ) for field, evidence in sorted(conflicts.items()) if field not in known_fields
    ]
    return candidate.model_copy(update={
        "verdict": "needs_confirmation", "requirements": checks, "confidence": 0.0, "lead_time_weeks": None,
        "confidence_basis": prompt,
        "matched": sum(row.verdict == "complies" for row in checks),
        "shortfalls": [f"{row.label}: {row.submittal_value} against {row.basis}" for row in checks if row.verdict == "deviates"],
        "open_points": list(dict.fromkeys([
            *(f"{row.label}: {row.verdict}" for row in checks if row.verdict not in {"complies", "deviates"}),
            *candidate.open_points, *outside_requirements,
            f"{prompt} Confirm the exact order code, configuration, or product revision before shortlisting.",
        ])),
        "notes": [*candidate.notes, "Conflicting records: " + "; ".join(dict.fromkeys(origins))],
    })


def _consolidate_catalogue(assessments: list[_CatalogueAssessment]) -> list[Candidate]:
    # Join model aliases sharing a stated order code, without ever merging across makers. A source
    # missing a variant label cannot be assigned to a variant by guesswork.
    roots = list(range(len(assessments)))

    def root(i: int) -> int:
        while roots[i] != i:
            roots[i] = roots[roots[i]]
            i = roots[i]
        return i

    seen: dict[tuple[str, str, str], int] = {}
    for i, item in enumerate(assessments):
        maker = _maker_token(item.candidate.manufacturer or "")
        model = _identity_token(item.candidate.model or "")
        if not (maker and model):
            continue
        for axis, key in (("model", model), ("order_code", item.variant("order_code"))):
            if key:
                first = seen.setdefault((maker, axis, key), i)
                roots[root(i)] = root(first)
    groups: dict[int, list[_CatalogueAssessment]] = defaultdict(list)
    for i, item in enumerate(assessments):
        groups[root(i)].append(item)
    out: list[Candidate] = []
    for group in groups.values():
        # Only differentiate variants on an axis when every grouped record provides source evidence.
        axes = [axis for axis in _VARIANT_LABELS if all(item.variant(axis) for item in group)]
        by_variant: dict[tuple[str, ...], list[_CatalogueAssessment]] = defaultdict(list)
        for item in group:
            by_variant[tuple(item.variant(axis) for axis in axes)].append(item)
        out.extend(_resolve_catalogue_group(variant) for variant in by_variant.values())
    return out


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
    spec_doc = _comma_clause_view(ctx.docs["spec"])
    if spec_doc is not ctx.docs["spec"]:
        spec_f = extract_document(spec_doc, None)
        ctx = replace(ctx, docs={**ctx.docs, "spec": spec_doc}, fields={**ctx.fields, "spec": spec_f})
    fields = applicable_fields(ctx)
    originals = _original_models(ctx)
    used = [f for f in fields if spec_f.get(f) is not None and spec_f[f].status in {"documented", "conflicting"} and f not in {"manufacturer", "model", "lead_time_start"}]
    assessments: list[_CatalogueAssessment] = []
    sources = [(doc, _csv_candidates(doc) if doc.kind == "csv" else _doc_candidates(sentence_view(doc)), False) for doc in lib]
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
            reqs.extend(unassessed_requirements(spec_doc, reqs))
            reqs = preserve_footnote_review_unless_restated(spec_doc, reqs)
            reqs = preserve_reference_review(spec_doc, reqs)
            if review_revisions is not None:
                reqs = review_revisions(reqs)
            man = f.get("manufacturer")
            lt = f.get("lead_time_weeks")
            pclass = f.get("_product_class")
            matches_list = [f"{r.label}: {r.submittal_value} ({r.basis})" for r in reqs if r.verdict == "complies"]
            shortfalls = [f"{r.label}: {r.submittal_value} against {r.basis}" for r in reqs if r.verdict == "deviates"]
            deferred = _mark_deferrals(reqs, f)
            # A catalogue sheet that never states the supply frequency is not a gap in the rating itself: it is carried as
            # a note to confirm at submittal, while every stated rating is still compared. Indexed catalogues keep the gap.
            # A frequency column or label left blank is still a gap: only a sheet with no frequency field at all is relaxed.
            mentions_frequency = any(re.search(r"\bfreq|\bHz\b|frequency", p.text, re.I) for p in doc.pages if p.status == "ok")
            unstated_frequency = [r for r in reqs if r.field == "frequency_hz" and r.verdict == "missing"
                                  and not indexed and not mentions_frequency]
            open_pts = [deferred.get(r.field, f"{r.label}: {r.verdict}") for r in reqs
                        if r.verdict not in {"complies", "deviates"} and r not in unstated_frequency]
            if not reqs:
                open_pts.append("No supported buyer requirements could be evaluated. Request the requirements before proposing an equivalent.")
            if indexed:
                open_pts.extend(catalogue_review)
                if ctx.equipment_type == "transformer" and not {"rated_kva", "frequency_hz"}.issubset(used):
                    open_pts.append("Provide the required kVA and frequency before shortlisting an indexed transformer.")
            notes: list[str] = []
            if unstated_frequency:
                notes.append("the datasheet does not state the supply frequency; confirm it at submittal")
            if not model:
                notes.append("the datasheet does not state a model designation; it cannot be ordered from this document alone")
            if any(re.search(r"\boption(al|s)?\b", p.text, re.I) for p in doc.pages if p.status == "ok"):
                notes.append("the document mentions options: confirm the exact configuration offered")
            for axis in _VARIANT_LABELS:
                if (claim := f.get(axis)) and claim.evidence and all(ev.verified for ev in claim.evidence):
                    ev = claim.evidence[0]
                    notes.append(f"{axis.replace('_', ' ')}: {claim.value} ({ev.document}, {ref}: {ev.quote})")
            verdict = "falls_short" if shortfalls else "needs_confirmation" if (open_pts or not model) else "supported"
            assessments.append(_CatalogueAssessment(Candidate(
                confidence=min((r.confidence for r in reqs), default=0.0) if model else 0.0,
                confidence_basis="Lowest requirement evidence score; zero without an identified model and evaluated requirements.",
                manufacturer=str(man.value) if man and man.status == "documented" else None, model=model or None,
                product_class=str(pclass.value) if pclass and pclass.status == "documented" else None,
                verdict=verdict,
                library_document=doc.name, library_ref=ref, requirements=reqs, matched=len(matches_list),
                matches=matches_list, shortfalls=shortfalls, open_points=open_pts, unknown=list(open_pts),
                lead_time_weeks=float(lt.value) if lt and lt.status == "documented" else None, notes=notes,
            ), f))
    cands = _consolidate_catalogue(assessments)
    cands.sort(key=_candidate_order)
    shown = cands[:max_candidates]
    mans = sorted({c.manufacturer for c in cands if c.manufacturer})
    n_s, n_c, n_f = (sum(1 for c in cands if c.verdict == v) for v in _VERDICT_ORDER)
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
