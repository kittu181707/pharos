"""Maintain a review hold for verified buyer text that delegates a requirement."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ingest import ParsedDocument
from .schemas import RequirementCheck

_BINDING = re.compile(
    r"\b(?:as\s+(?:drawn|shown|specified|detailed|required)\s+(?:on|in|by)|"
    r"in\s+(?:accordance|compliance)\s+with|(?:comply|complies|conform|conforms)\s+(?:with|to)|"
    r"(?:tested|certified|designed)\s+to|subject\s+to|governed\s+by|"
    r"per|see|refer\s+to)\s+(?:(?:the)\s+)?",
    re.IGNORECASE,
)
_LABEL = re.compile(
    r"^\s*(?:applicable|governing|mandatory|specified|required)\s+"
    r"(?P<kind>standard|drawing|specification section)\s*:\s*",
    re.IGNORECASE,
)
_INFORMATIONAL = re.compile(
    r"\b(?:for\s+(?:illustration|reference|information)\s+only|not\s+(?:binding|mandatory))\b", re.IGNORECASE
)
_FAMILIES = r"(?:ANSI/(?:IEEE|IEC|ISO|NFPA|ASME|UL)|IEEE|IEC|ISO|NFPA|ANSI|ASTM|ASME|CSA|NEMA|UL)"
_YEAR = r"(?:19|20)[0-9]{2}"
_STD_ID = r"(?:[A-Z]{1,4}[ -]?)?[0-9]{2,6}(?:[./–—-][A-Z]?[0-9]{1,6}){0,5}[A-Z]?"
_STANDARD = re.compile(
    rf"(?P<family>{_FAMILIES})\s+(?:Std\.?\s+)?(?P<code>{_STD_ID})(?![A-Z0-9])"
    rf"(?:\s*:\s*(?P<colon>{_YEAR})(?![0-9])"
    rf"|\s*\(\s*(?P<parenthetical>{_YEAR})(?:\s+(?:edition|ed\.?))?\s*\)"
    rf"|\s+(?:edition|ed\.?)\s+(?P<labelled>{_YEAR})(?![0-9])"
    rf"|,?\s+(?P<postfixed>{_YEAR})\s+(?:edition|ed\.?)\b)?",
    re.IGNORECASE,
)
_YEAR_SUFFIX = re.compile(rf"-(?P<year>{_YEAR})$")
_SECTION = r"(?:[0-9]{2}(?:[ .-][0-9]{2}){1,2}|[0-9]{1,3}(?:\.[0-9]{1,3}){1,4})"
_DRAWING_ID = r"(?:[A-Z]{1,8}[. /-]?[0-9]{1,6}(?:[.-][0-9]{1,6}){0,2}[A-Z]?|[0-9]{3,6}(?:[.-][0-9]{1,6}){0,2}[A-Z]?)"
_DOCUMENT = re.compile(
    rf"(?:(?:project|contract|installation|electrical|structural|mechanical|civil|architectural|approved)\s+)?"
    rf"(?:(?P<draw>plan\s+sheet|drawing\s+sheet|drawings?)\b"
    rf"(?:\s+(?:no\.?\s+|#\s*)?(?P<drawing_id>{_DRAWING_ID})(?![A-Z0-9]))?"
    rf"|(?P<section>(?:(?:project )?specifications?\s+)?sections?)\s+(?P<section_id>{_SECTION})(?![0-9])"
    rf"|(?P<bare_spec>project\s+specifications?|contract\s+specifications?)\b)"
    rf"(?:[\s,;()]+(?P<revision>(?:revision|rev\.?|issue)\s+[A-Z0-9]{{1,10}}(?:[.-][A-Z0-9]{{1,8}})?))?",
    re.IGNORECASE,
)
_REFERENCE_CAP = 8


@dataclass(frozen=True)
class _Reference:
    kind: str
    designation: str
    version: str | None

    @property
    def description(self) -> str:
        if self.kind == "standard":
            detail = f"printed edition year {self.version}" if self.version else "edition not identified in the citation"
        else:
            detail = f"printed {self.version}" if self.version else "revision not identified in the citation"
        return f"{self.designation} ({detail})"


def _references(quote: str) -> list[_Reference]:
    result: dict[_Reference, None] = {}
    # A table-evidence separator does not authorize joining a relation at the
    # end of one segment to a code in an unrelated part of the verified quote.
    for part in quote.split(" | "):
        for relation in (*_BINDING.finditer(part), *_LABEL.finditer(part)):
            suffix = part[relation.end():]
            if relation.group().strip().casefold() in {"see", "refer to", "see the", "refer to the"}:
                if _INFORMATIONAL.search(suffix.split(";", maxsplit=1)[0]):
                    continue
            if standard := _STANDARD.match(suffix):
                code = standard["code"]
                version = standard["colon"] or standard["parenthetical"] or standard["labelled"] or standard["postfixed"]
                if not version and (ending := _YEAR_SUFFIX.search(code)):
                    code = code[:ending.start()]
                    version = ending["year"]
                result[_Reference("standard", f"{standard['family']} {code}", version)] = None
            elif (doc := _DOCUMENT.match(suffix)) or (
                (kind := relation.groupdict().get("kind")) and (doc := _DOCUMENT.match(f"{kind} {suffix}"))
            ):
                if doc["drawing_id"]:
                    designation = f"Drawing {doc['drawing_id']}"
                elif doc["section_id"]:
                    designation = f"Specification section {doc['section_id']}"
                else:
                    designation = f"{doc['draw'] or doc['bare_spec']} (document identifier not specified)"
                result[_Reference("document", designation, doc["revision"])] = None
    return list(result)


def has_spec_reference(quote: str) -> bool:
    """Find bounded explicit references, without fetching referenced material."""
    return bool(_references(quote))


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def _supplier_cites_same_standards(item: RequirementCheck, found: list[_Reference]) -> bool:
    """True when every buyer reference is an edition-less standard that the supplier's own verified quote also cites.

    The buyer names a method standard (for example the test method of a sound level) without an edition, and the
    supplier states the same designation beside the value: the two sides agree on the reference, so only the
    number is compared. A drawing, section or an edition-bearing citation is never settled this way."""
    if not found or any(ref.kind != "standard" or ref.version for ref in found):
        return False
    quotes = [_norm(ev.quote) for ev in item.submittal_evidence if ev.verified]
    return bool(quotes) and all(any(_norm(ref.designation) in q for q in quotes) for ref in found)


def preserve_reference_review(
    spec: ParsedDocument, requirements: list[RequirementCheck],
) -> list[RequirementCheck]:
    """Do not turn a source citation or a bare numeric comparison into compliance."""
    updated = []
    for item in requirements:
        found = list(dict.fromkeys(
            ref
            for ev in item.requirement_evidence
            if ev.verified and ev.sha256 == spec.sha256
            for ref in _references(ev.quote)
        ))
        if not found:
            updated.append(item)
            continue
        if _supplier_cites_same_standards(item, found):
            updated.append(item)
            continue
        cited = "; ".join(ref.description for ref in found[:_REFERENCE_CAP])
        notes = [*item.notes, (
            f"Buyer requirement references {cited}. Verify the issued documents, exact editions and applicable clauses. "
            "No referenced contents, engineering equivalence or compliance were verified."
        )]
        if len(found) > _REFERENCE_CAP:
            notes.append("Additional references were not expanded; review the complete buyer quotation.")
        changes = {"notes": notes}
        if item.verdict in {"complies", "deviates"}:
            changes.update(
                verdict="needs_review", confidence=0.0,
                basis=f"Referenced buyer requirement must be verified ({cited}); provisional comparison: {item.basis}",
            )
        elif item.field.startswith("unassessed:"):
            changes["basis"] = f"Referenced buyer requirement outside evaluated coverage ({cited})"
        updated.append(item.model_copy(update=changes))
    return updated
