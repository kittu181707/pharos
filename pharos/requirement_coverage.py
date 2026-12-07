"""Withhold a structured verdict when buyer evidence cites an unresolved qualifier."""

from __future__ import annotations

import re
from collections import defaultdict

from .extract import _evidence, _lines
from .ingest import ParsedDocument
from .schemas import RequirementCheck

_NOTE_ID = r"(?:\d{1,3}|[A-Za-z])"
_NAMED_DEFINITION = re.compile(
    rf"^\s*(?:table\s+)?(?:footnote|note)\s+(?P<id>{_NOTE_ID})\s*[:.)–—-]\s*(?=\S)", re.IGNORECASE,
)
_BRACKET_DEFINITION = re.compile(rf"^\s*\[(?P<id>{_NOTE_ID})\]\s+(?=\S)")
_NAMED_REFERENCE = re.compile(
    rf"\b(?:see|per|subject\s+to|refer\s+to)\s+(?:table\s+)?(?:footnote|note)\s+"
    rf"\(?(?P<id>{_NOTE_ID})(?!\w|\.[0-9])\)?", re.IGNORECASE,
)
_BRACKET_REFERENCE = re.compile(rf"(?<!^)\[(?P<id>{_NOTE_ID})\](?=\s|[.,;:)]|$)")
_MAX_REFERENCES = 8


def _definition(line: str) -> re.Match[str] | None:
    return _NAMED_DEFINITION.match(line) or _BRACKET_DEFINITION.match(line)


def _references(quote: str) -> list[str]:
    """Read only explicit, syntactically supported markers from verified buyer evidence."""
    result: dict[str, None] = {}
    for part in quote.split(" | "):
        part = part.strip()
        definition = _definition(part)
        if definition is not None:
            part = part[definition.end():]
        for pattern in (_NAMED_REFERENCE, _BRACKET_REFERENCE):
            for match in pattern.finditer(part):
                result[match["id"].upper()] = None
    return list(result)


def preserve_footnote_review(
    spec: ParsedDocument, requirements: list[RequirementCheck],
) -> list[RequirementCheck]:
    """Retain candidate measurements but don't claim that they settle cited conditions."""
    references = [
        list(dict.fromkeys(
            marker
            for evidence in item.requirement_evidence
            if evidence.verified and evidence.sha256 == spec.sha256
            for marker in _references(evidence.quote)
        ))
        for item in requirements
    ]
    wanted = {marker for row in references for marker in row[:_MAX_REFERENCES]}
    if not wanted:
        return requirements

    definitions: dict[str, set[tuple[int, str]]] = defaultdict(set)
    for page, line in _lines(spec):
        definition = _definition(line)
        if definition is not None:
            marker = definition["id"].upper()
            # Two distinct definitions suffice to identify ambiguity; do not
            # dump every candidate from an unusually large or malformed file.
            if marker in wanted and len(definitions[marker]) < 2:
                definitions[marker].add((page, line))

    updated = []
    for item, markers in zip(requirements, references, strict=True):
        if not markers:
            updated.append(item)
            continue
        original_citations = list(item.requirement_evidence)
        seen = {(evidence.page, evidence.quote) for evidence in original_citations}
        notes = list(item.notes)
        for marker in markers[:_MAX_REFERENCES]:
            possible = definitions[marker]
            if not possible:
                notes.append(f"Referenced specification note {marker} was not located in readable text; obtain it.")
                continue
            if len(possible) > 1:
                notes.append(f"Specification note {marker} has competing definitions; confirm which applies.")
            else:
                notes.append(f"Confirm how specification note {marker} qualifies this requirement before deciding.")
            for page, line in sorted(possible):
                evidence = _evidence(spec, page, line)
                key = (evidence.page, evidence.quote)
                if evidence.verified and key not in seen:
                    original_citations.append(evidence)
                    seen.add(key)
        if len(markers) > _MAX_REFERENCES:
            notes.append("Additional referenced specification notes were not traced; review the full specification.")
        changes = {"notes": notes, "requirement_evidence": original_citations}
        if item.verdict in {"complies", "deviates"}:
            labels = ", ".join(markers[:_MAX_REFERENCES])
            changes.update(
                verdict="needs_review", confidence=0.0,
                basis=f"Specification note review required ({labels}); provisional comparison: {item.basis}",
            )
        updated.append(item.model_copy(update=changes))
    return updated
