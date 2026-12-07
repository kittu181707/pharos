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


class SpecSectionReference(BaseModel):
    section_id: str
    title: Optional[str] = None
    page: int
    quote: str


class StandardFinding(BaseModel):
    kind: Literal["version_mismatch", "cross_reference_family", "missing_standard"]
    canonical_id: str
    spec_standard: Optional[StandardReference] = None
    submittal_standard: Optional[StandardReference] = None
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


def extract_standards(doc: ParsedDocument) -> list[StandardReference]:
    """Extract referenced engineering standards and exact version/year from readable pages."""
    refs: list[StandardReference] = []
    seen: set[tuple[int, str, Optional[str], Optional[str]]] = set()
    for page in doc.pages:
        if page.status != "ok":
            continue
        for raw_line in page.text.splitlines():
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
                key = (page.number, canonical_id, year, section)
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
        for raw_line in page.text.splitlines():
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

    seen_keys: set[tuple[str, str, Optional[str], Optional[str]]] = set()
    for sp in spec_stds:
        matches = alt_by_id.get(sp.canonical_id, [])
        if matches:
            if sp.year:
                alt_years = [m for m in matches if m.year]
                mismatched = [m for m in alt_years if m.year != sp.year]
                same_year = [m for m in alt_years if m.year == sp.year]
                if mismatched and not same_year:
                    m = mismatched[0]
                    key = ("version_mismatch", sp.canonical_id, sp.year, m.year)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        findings.append(
                            StandardFinding(
                                kind="version_mismatch",
                                canonical_id=sp.canonical_id,
                                spec_standard=sp,
                                submittal_standard=m,
                                severity="conflict",
                                message=(
                                    f"Standard version mismatch for {sp.canonical_id}: "
                                    f"specification requires {sp.year} (p.{sp.page}), "
                                    f"submittal cites {m.year} (p.{m.page})."
                                ),
                            )
                        )
            continue

        # Check IEEE <-> IEC (or NEMA/UL <-> IEC) cross-references
        equiv_hit = False
        for counterpart_id, rationale in _equivalent_for(sp.canonical_id):
            if counterpart_id in alt_by_id:
                equiv_hit = True
                m = alt_by_id[counterpart_id][0]
                key = ("cross_reference_family", sp.canonical_id, counterpart_id, None)
                if key not in seen_keys:
                    seen_keys.add(key)
                    findings.append(
                        StandardFinding(
                            kind="cross_reference_family",
                            canonical_id=sp.canonical_id,
                            spec_standard=sp,
                            submittal_standard=m,
                            equivalent_pair=(sp.canonical_id, counterpart_id),
                            severity="warning",
                            message=(
                                f"Cross-family standard reference: specification cites {sp.canonical_id}"
                                f"{'-' + sp.year if sp.year else ''} (p.{sp.page}), "
                                f"whereas submittal cites {counterpart_id}"
                                f"{'-' + m.year if m.year else ''} (p.{m.page}). {rationale}."
                            ),
                        )
                    )
        if not equiv_hit:
            key = ("missing_standard", sp.canonical_id, sp.year, None)
            if key not in seen_keys:
                seen_keys.add(key)
                findings.append(
                    StandardFinding(
                        kind="missing_standard",
                        canonical_id=sp.canonical_id,
                        spec_standard=sp,
                        severity="warning",
                        message=(
                            f"Specification standard {sp.canonical_id}"
                            f"{'-' + sp.year if sp.year else ''} (p.{sp.page}) "
                            "is not referenced in the submittal."
                        ),
                    )
                )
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
