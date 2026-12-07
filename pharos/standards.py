"""Standards & specification-section extraction, version tracking, and IEEE/IEC cross-reference analysis."""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .ingest import ParsedDocument

STANDARD_BODIES = ("IEEE", "IEC", "ANSI", "NEMA", "NFPA", "UL", "CSA", "ISO", "NEC", "EN")

# Matches e.g. "IEEE Std C57.12.00-2021", "IEC 60076-1:2011", "NEMA MG 1-2016", "NFPA 70 (2023)", "UL 1561"
_STANDARD_RE = re.compile(
    r"\b(?P<body>IEEE|IEC|ANSI|NEMA|NFPA|UL|CSA|ISO|NEC|EN)\b"
    r"(?:[\s/]+(?:Std\.?|Standard))?"
    r"[\s\-]+"
    r"(?P<code>(?:[A-Z]{1,4}\s*)?\d[\dA-Za-z.\-]*(?:[-/]\d+)*)"
    r"(?:(?:\s*[-:]\s*|\s*\(\s*)(?P<year>(?:19|20)\d{2})\s*\)?)?"
    r"(?:\s*,?\s*(?P<edition>(?:Ed\.?|Edition|Rev\.?)\s*\d+(?:\.\d+)?))?"
    r"(?:\s*,?\s*(?P<section>(?:Sec(?:tion)?\.?|Clause|Part|Art(?:icle)?\.?)\s*\d+(?:\.\d+)*))?",
    re.I,
)

# Matches CSI MasterFormat ("Section 26 12 19", "26 12 19") or numbered spec sections ("Section 3.2.1", "Clause 4.5")
_SPEC_SECTION_RE = re.compile(
    r"\b(?:Section|Sec\.?|Clause|Article|Part)\s+"
    r"(?P<id>\d{2}\s+\d{2}\s+\d{2}(?:\.\d+)?|\d+(?:\.\d+)+|\d{5})\b"
    r"(?:\s*[-–—:]\s*(?P<title>[A-Za-z][^\n.;]{2,60}))?",
    re.I,
)

# Known IEEE/ANSI/NEMA/UL <-> IEC cross-reference pairs
IEEE_IEC_EQUIVALENTS: list[tuple[str, str, str]] = [
    ("IEEE C57.12.00", "IEC 60076-1", "Liquid-immersed power transformers (IEEE vs IEC rating/test basis)"),
    ("IEEE C57.12.01", "IEC 60076-11", "Dry-type power transformers (IEEE vs IEC temperature rise & BIL basis)"),
    ("IEEE C57.12.90", "IEC 60076-2", "Liquid-immersed transformer test code & thermal measurement"),
    ("IEEE C57.12.91", "IEC 60076-11", "Dry-type transformer test code"),
    ("IEEE C37.20.2", "IEC 62271-200", "Metal-clad medium-voltage switchgear"),
    ("IEEE C37.20.1", "IEC 61439-1", "Low-voltage switchgear assemblies"),
    ("IEEE C37.04", "IEC 62271-100", "AC high-voltage circuit breakers"),
    ("NEMA 250", "IEC 60529", "Enclosure protection ratings (NEMA Type vs IP code)"),
    ("NEMA MG 1", "IEC 60034-1", "Rotating electrical machines (motors & generators)"),
    ("UL 1561", "IEC 60076-11", "Dry-type general purpose and power transformers"),
]


class StandardReference(BaseModel):
    body: str
    code: str
    canonical_id: str
    year: Optional[str] = None
    edition: Optional[str] = None
    section: Optional[str] = None
    raw: str
    page: int
    quote: str
    statement: Literal["affirmative", "negated", "qualified", "reference"] = "reference"


class SpecSectionReference(BaseModel):
    section_id: str
    title: Optional[str] = None
    page: int
    quote: str


class StandardFinding(BaseModel):
    kind: Literal["version_mismatch", "version_conflict", "version_unstated", "cross_reference_family",
                  "missing_standard", "deviation", "supplier_statement_unconfirmed"]
    canonical_id: str
    spec_standard: Optional[StandardReference] = None
    submittal_standard: Optional[StandardReference] = None
    additional_references: list[StandardReference] = Field(default_factory=list)
    equivalent_pair: Optional[tuple[str, str]] = None
    severity: Literal["warning", "conflict", "info"] = "warning"
    message: str


def _normalize_code(body: str, code: str) -> tuple[str, Optional[str]]:
    """Split an attached trailing 4-digit year (e.g. 'C57.12.00-2021') if regex captured it in code."""
    clean_body = body.upper().strip()
    clean_code = re.sub(r"\s+", " ", code.strip()).upper().rstrip(".,;:")
    year: Optional[str] = None
    m = re.match(r"^(?P<base>.+?)-(?P<yr>(?:19|20)\d{2})$", clean_code)
    if m:
        clean_code = m.group("base")
        year = m.group("yr")
    return f"{clean_body} {clean_code}", year


_NEGATED = re.compile(
    r"\b(?:not\s+compl(?:y|ies|iant)\b|non[- ]complian\w*|not\s+in\s+accordance\s+with|"
    r"not\s+conform\w*|exceptions?\s+(?:is\s+)?taken|deviations?\s+from|"
    r"not\s+(?:applicable|required|supplied|provided|certified|listed)|inapplicable|"
    r"(?:does|do)\s+not\s+apply|exempt(?:ed|ion)?\s+(?:from|to)|waived|excluded|omitted|"
    r"out\s+of\s+scope)\b|(?<![\w/])N/A(?![\w/])", re.I
)
_QUALIFIED = re.compile(r"\b(?:except\b|subject\s+to|with\s+(?:the\s+)?exceptions?)\b", re.I)
_AFFIRMATIVE = re.compile(r"\b(?:compl(?:y|ies|iant|iance)|conform\w*|in\s+accordance\s+with|meet(?:s)?|per)\b", re.I)


def _statement(clause: str) -> Literal["affirmative", "negated", "qualified", "reference"]:
    if _NEGATED.search(clause):
        return "negated"
    if _QUALIFIED.search(clause):
        return "qualified"
    return "affirmative" if _AFFIRMATIVE.search(clause) else "reference"


def extract_standards(doc: ParsedDocument) -> list[StandardReference]:
    """Extract referenced engineering standards and exact version/year from readable pages."""
    refs: list[StandardReference] = []
    seen: set[tuple[int, str, Optional[str], Optional[str], Optional[str], str]] = set()
    for page in doc.pages:
        if page.status != "ok":
            continue
        for raw_line in re.split(r"[\r\n]+|(?<=[.!?;])\s+", page.raw_text or page.text):
            line = raw_line.strip()
            if not line:
                continue
            for m in _STANDARD_RE.finditer(line):
                body = m.group("body").upper()
                code_raw = m.group("code").strip()
                canonical_id, embedded_year = _normalize_code(body, code_raw)
                code = canonical_id.split(" ", 1)[1]
                year = m.group("year") or embedded_year
                edition = re.sub(r"\s+", " ", m.group("edition").strip()) if m.group("edition") else None
                section = re.sub(r"\s+", " ", m.group("section").strip()) if m.group("section") else None
                key = (page.number, canonical_id, year, section, edition, line)
                if key in seen:
                    continue
                seen.add(key)
                refs.append(
                    StandardReference(
                        body=body,
                        code=code,
                        canonical_id=canonical_id,
                        year=year,
                        edition=edition,
                        section=section,
                        raw=m.group(0).strip(),
                        page=page.number,
                        quote=line,
                        statement=_statement(line),
                    )
                )
    return refs


def extract_spec_sections(doc: ParsedDocument) -> list[SpecSectionReference]:
    """Extract referenced specification section numbers (CSI MasterFormat or numbered clauses)."""
    sections: list[SpecSectionReference] = []
    seen: set[tuple[int, str]] = set()
    for page in doc.pages:
        if page.status != "ok":
            continue
        for raw_line in (page.raw_text or page.text).splitlines():
            line = raw_line.strip()
            if not line:
                continue
            for m in _SPEC_SECTION_RE.finditer(line):
                sec_id = re.sub(r"\s+", " ", m.group("id").strip())
                key = (page.number, sec_id)
                if key in seen:
                    continue
                seen.add(key)
                title = m.group("title").strip() if m.group("title") else None
                sections.append(
                    SpecSectionReference(
                        section_id=sec_id,
                        title=title,
                        page=page.number,
                        quote=line,
                    )
                )
    return sections


def _equivalent_for(canonical_id: str) -> list[tuple[str, str]]:
    """Return [(counterpart_id, rationale)] for known IEEE/NEMA/UL <-> IEC equivalents."""
    out: list[tuple[str, str]] = []
    for left, right, note in IEEE_IEC_EQUIVALENTS:
        if canonical_id == left:
            out.append((right, note))
        elif canonical_id == right:
            out.append((left, note))
    return out


def compare_standards(
    spec_stds: list[StandardReference],
    alt_stds: list[StandardReference],
) -> list[StandardFinding]:
    """Compare specification standards against submittal standards for version mismatches and IEEE/IEC cross-references."""
    findings: list[StandardFinding] = []
    alt_by_id: dict[str, list[StandardReference]] = {}
    for ref in alt_stds:
        alt_by_id.setdefault(ref.canonical_id, []).append(ref)

    spec_by_id: dict[str, list[StandardReference]] = {}
    for ref in spec_stds:
        spec_by_id.setdefault(ref.canonical_id, []).append(ref)
    for canonical_id, refs in spec_by_id.items():
        # Do not pick an edition by order or treat a reference as certification.
        sp = next((r for r in refs if r.year or r.edition), refs[0])
        exact = alt_by_id.get(canonical_id, [])
        deviations = [ref for ref in exact if ref.statement in {"negated", "qualified"}]
        if deviations:
            for ref in deviations:
                findings.append(StandardFinding(
                    kind="deviation", canonical_id=canonical_id, spec_standard=sp,
                    submittal_standard=ref, severity="conflict" if ref.statement == "negated" else "warning",
                    message=f"Supplier {ref.statement} statement for {canonical_id}: “{ref.quote}”",
                ))
            continue
        spec_years = {r.year for r in refs if r.year}
        cited_years = {r.year for r in exact if r.year}
        spec_editions = {r.edition.split()[-1] for r in refs if r.edition}
        cited_editions = {r.edition.split()[-1] for r in exact if r.edition}
        both = (
            len(spec_years) > 1 or len(spec_editions) > 1
            or len(cited_years) > 1 or len(cited_editions) > 1
        )
        if both:
            findings.append(StandardFinding(
                kind="version_conflict", canonical_id=canonical_id, spec_standard=sp,
                submittal_standard=exact[0] if exact else None, severity="conflict",
                additional_references=refs + exact,
                message=f"Multiple editions or years are cited for {canonical_id}; "
                        "confirm which applies to the offered configuration.",
            ))
        elif exact:
            alt = next((r for r in exact if r.year or r.edition), exact[0])
            mismatch = (
                (spec_years and cited_years and spec_years != cited_years)
                or (spec_editions and cited_editions and spec_editions != cited_editions)
            )
            unverified = (
                (spec_years and not cited_years) or (spec_editions and not cited_editions)
                or (sp.section and not any(r.section == sp.section for r in exact))
            )
            if mismatch or unverified:
                findings.append(StandardFinding(
                    kind="version_mismatch" if mismatch else "version_unstated",
                    canonical_id=canonical_id, spec_standard=sp, submittal_standard=alt,
                    additional_references=exact,
                    severity="conflict" if mismatch else "warning",
                    message=(
                        f"Different cited standards versions for {canonical_id}: "
                        f"buyer “{sp.raw}”; supplier “{alt.raw}”." if mismatch else
                        f"The required year, edition, or clause of {canonical_id} is not confirmed by the submittal."
                    ),
                ))
            elif not any(ref.statement == "affirmative" for ref in exact):
                findings.append(StandardFinding(
                    kind="supplier_statement_unconfirmed", canonical_id=canonical_id, spec_standard=sp,
                    submittal_standard=alt,
                    message=f"No supplier statement confirms compliance with {canonical_id}.",
                ))
        else:
            hit = next(((counterpart, rationale) for counterpart, rationale in _equivalent_for(canonical_id)
                        if counterpart in alt_by_id), None)
            if hit:
                counterpart, rationale = hit
                alt = alt_by_id[counterpart][0]
                findings.append(StandardFinding(
                    kind="cross_reference_family", canonical_id=canonical_id,
                    spec_standard=sp, submittal_standard=alt, equivalent_pair=(canonical_id, counterpart),
                    message=f"Buyer cites {canonical_id}; supplier cites {counterpart}. Related topic: {rationale}. "
                            "This is not an equivalence or compliance determination.",
                ))
            else:
                findings.append(StandardFinding(
                    kind="missing_standard", canonical_id=canonical_id, spec_standard=sp,
                    message=f"No supplier statement addresses the buyer's {canonical_id} requirement.",
                ))
    return findings


def analyze_document_standards(doc: ParsedDocument) -> dict[str, Any]:
    """Return extracted standards, specification sections, and canonical IDs for one document."""
    stds = extract_standards(doc)
    secs = extract_spec_sections(doc)
    return {
        "standards": [s.model_dump() for s in stds],
        "sections": [s.model_dump() for s in secs],
        "canonical_ids": sorted({s.canonical_id for s in stds}),
    }
