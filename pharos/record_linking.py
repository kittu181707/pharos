"""Cross-system deterministic record linking across procurement, schedule, and job-site systems.

Links physical equipment items, PO lines, and vendors across systems that were never
designed to interoperate (spec, submittal, ERP PO, schedule, bid, photo/audio/video)
using exact/normalized tags, serial/model/part numbers, and vendor-alias + technical
rating matching. Ambiguous ties and technical conflicts are never guessed: they are
flagged with ``needs_human=True`` and ``ambiguous_candidates``.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .multimodal import MultimodalObservation
from .telemetry import ReviewedOutput, measured

MatchType = Literal[
    "exact_tag",
    "normalized_tag",
    "serial_match",
    "po_line",
    "model_match",
    "part_match",
    "vendor_technical",
]

VENDOR_ALIASES: dict[str, str] = {
    "abb": "abb",
    "abb inc": "abb",
    "abb power": "abb",
    "abb power grids": "abb",
    "hitachi abb": "abb",
    "hitachi energy": "abb",
    "eaton": "eaton",
    "eaton corp": "eaton",
    "eaton corporation": "eaton",
    "eaton electrical": "eaton",
    "cutler hammer": "eaton",
    "cooper power": "eaton",
    "cooper power systems": "eaton",
    "schneider": "schneider_electric",
    "schneider electric": "schneider_electric",
    "square d": "schneider_electric",
    "siemens": "siemens",
    "siemens energy": "siemens",
    "siemens industry": "siemens",
    "ge": "ge_vernova",
    "general electric": "ge_vernova",
    "ge vernova": "ge_vernova",
    "ge grid solutions": "ge_vernova",
    "ge industrial": "ge_vernova",
    "vertiv": "vertiv",
    "emerson network power": "vertiv",
    "cummins": "cummins",
    "cummins power": "cummins",
    "cummins power generation": "cummins",
    "caterpillar": "caterpillar",
    "cat": "caterpillar",
    "cat power": "caterpillar",
    "toshiba": "toshiba",
    "toshiba international": "toshiba",
    "hyundai electric": "hyundai_electric",
    "hyundai heavy industries": "hyundai_electric",
    "prolec": "prolec_ge",
    "prolec ge": "prolec_ge",
}

_LEGAL_SUFFIX_RE = re.compile(r"\b(?:inc|llc|ltd|corp|corporation|company|co|lp|gmbh|plc|sa)\b", re.I)


class ExternalRecord(BaseModel):
    record_id: str
    system: str
    title: str = ""
    equipment_tag: Optional[str] = None
    serial_number: Optional[str] = None
    model_number: Optional[str] = None
    part_number: Optional[str] = None
    po_number: Optional[str] = None
    po_line: Optional[str] = None
    vendor: Optional[str] = None
    kva: Optional[float] = None
    primary_voltage_v: Optional[float] = None
    secondary_voltage_v: Optional[float] = None
    weight_kg: Optional[float] = None
    raw: dict[str, Any] = Field(default_factory=dict)


class LinkEvidence(BaseModel):
    left_record_id: str
    right_record_id: str
    left_system: str
    right_system: str
    match_type: MatchType
    shared_fields: dict[str, Any] = Field(default_factory=dict)
    score: float = Field(ge=0.0, le=1.0)
    explanation: str = ""


class AmbiguousCandidate(BaseModel):
    record_id: str
    system: str
    score: float = Field(ge=0.0, le=1.0)
    reason: str
    shared_fields: dict[str, Any] = Field(default_factory=dict)


class LinkedRecordGroup(BaseModel):
    canonical_id: str
    canonical_tag: Optional[str] = None
    canonical_vendor: Optional[str] = None
    linked_records: list[ExternalRecord] = Field(default_factory=list)
    systems_covered: list[str] = Field(default_factory=list)
    link_evidence: list[LinkEvidence] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human: bool = False
    human_reasons: list[str] = Field(default_factory=list)
    ambiguous_candidates: list[AmbiguousCandidate] = Field(default_factory=list)


class RecordLinkingResult(ReviewedOutput):
    groups: list[LinkedRecordGroup] = Field(default_factory=list)
    unlinked_records: list[ExternalRecord] = Field(default_factory=list)
    ambiguous_groups: list[LinkedRecordGroup] = Field(default_factory=list)
    summary: str = ""


def normalize_tag(tag: str | None) -> str | None:
    if not tag or not tag.strip():
        return None
    cleaned = re.sub(r"[^A-Za-z0-9]", "", tag.strip().upper())
    return cleaned or None


def normalize_identifier(val: str | None) -> str | None:
    if not val or not val.strip():
        return None
    cleaned = re.sub(r"[\s\-_/]+", "", val.strip().upper())
    return cleaned or None


def normalize_vendor(vendor: str | None) -> str | None:
    if not vendor or not vendor.strip():
        return None
    cleaned = re.sub(r"[^\w\s]", " ", vendor.casefold())
    cleaned = _LEGAL_SUFFIX_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    if cleaned in VENDOR_ALIASES:
        return VENDOR_ALIASES[cleaned]
    for alias, canonical in VENDOR_ALIASES.items():
        if cleaned.startswith(alias + " ") or (" " + alias + " ") in (" " + cleaned + " "):
            return canonical
    return cleaned.replace(" ", "_")


def record_from_observation(obs: MultimodalObservation, record_id: str | None = None) -> ExternalRecord:
    """Convert a MultimodalObservation into an ExternalRecord for cross-system linking."""
    data = obs.extracted_data
    return ExternalRecord(
        record_id=record_id or obs.observation_id,
        system=obs.source_type,
        title=obs.verbatim_quote[:120],
        equipment_tag=obs.equipment_tag or data.get("equipment_tag"),
        serial_number=data.get("serial_number"),
        model_number=data.get("model_number"),
        vendor=data.get("vendor"),
        kva=data.get("kva"),
        primary_voltage_v=data.get("primary_voltage_v"),
        secondary_voltage_v=data.get("secondary_voltage_v"),
        weight_kg=data.get("weight_kg"),
        raw={"file": obs.file, "sha256": obs.sha256, "category": obs.category},
    )


def _approx_equal(a: float | None, b: float | None, rel_tol: float) -> bool:
    if a is None or b is None:
        return False
    denom = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / denom <= rel_tol


def _technical_conflicts(a: ExternalRecord, b: ExternalRecord) -> list[str]:
    conflicts: list[str] = []
    if a.kva is not None and b.kva is not None and not _approx_equal(a.kva, b.kva, 0.01):
        conflicts.append(f"kVA mismatch ({a.kva} vs {b.kva})")
    if a.primary_voltage_v is not None and b.primary_voltage_v is not None and not _approx_equal(a.primary_voltage_v, b.primary_voltage_v, 0.02):
        conflicts.append(f"primary voltage mismatch ({a.primary_voltage_v}V vs {b.primary_voltage_v}V)")
    if a.secondary_voltage_v is not None and b.secondary_voltage_v is not None and not _approx_equal(a.secondary_voltage_v, b.secondary_voltage_v, 0.02):
        conflicts.append(f"secondary voltage mismatch ({a.secondary_voltage_v}V vs {b.secondary_voltage_v}V)")
    if a.weight_kg is not None and b.weight_kg is not None and not _approx_equal(a.weight_kg, b.weight_kg, 0.15):
        conflicts.append(f"weight mismatch ({a.weight_kg}kg vs {b.weight_kg}kg)")
    return conflicts


def _score_pair(a: ExternalRecord, b: ExternalRecord) -> tuple[LinkEvidence | None, list[str]]:
    """Score a pair of records. Returns (evidence, conflicts) or (None, []) if incompatible."""
    tag_a, tag_b = normalize_tag(a.equipment_tag), normalize_tag(b.equipment_tag)
    if tag_a and tag_b and tag_a != tag_b:
        return None, []

    sn_a, sn_b = normalize_identifier(a.serial_number), normalize_identifier(b.serial_number)
    if sn_a and sn_b and sn_a != sn_b:
        return None, []

    conflicts = _technical_conflicts(a, b)

    # 1. Exact or normalized equipment tag
    if tag_a and tag_b and tag_a == tag_b:
        exact = (a.equipment_tag or "").strip() == (b.equipment_tag or "").strip()
        m_type: MatchType = "exact_tag" if exact else "normalized_tag"
        score = 0.98 if exact else 0.95
        if conflicts:
            score = max(0.45, score - 0.35)
        return (
            LinkEvidence(
                left_record_id=a.record_id,
                right_record_id=b.record_id,
                left_system=a.system,
                right_system=b.system,
                match_type=m_type,
                shared_fields={"equipment_tag": a.equipment_tag, "normalized_tag": tag_a},
                score=score,
                explanation=f"Matched equipment tag '{tag_a}' across {a.system} and {b.system}.",
            ),
            conflicts,
        )

    # 2. Serial number
    if sn_a and sn_b and sn_a == sn_b:
        score = 0.96 if not conflicts else 0.50
        return (
            LinkEvidence(
                left_record_id=a.record_id,
                right_record_id=b.record_id,
                left_system=a.system,
                right_system=b.system,
                match_type="serial_match",
                shared_fields={"serial_number": a.serial_number},
                score=score,
                explanation=f"Matched serial number '{sn_a}'.",
            ),
            conflicts,
        )

    # 3. PO number + line
    po_a, po_b = normalize_identifier(a.po_number), normalize_identifier(b.po_number)
    line_a, line_b = normalize_identifier(a.po_line), normalize_identifier(b.po_line)
    if po_a and po_b and po_a == po_b and line_a and line_b and line_a == line_b:
        return (
            LinkEvidence(
                left_record_id=a.record_id,
                right_record_id=b.record_id,
                left_system=a.system,
                right_system=b.system,
                match_type="po_line",
                shared_fields={"po_number": a.po_number, "po_line": a.po_line},
                score=0.92 if not conflicts else 0.50,
                explanation=f"Matched PO {a.po_number} line {a.po_line}.",
            ),
            conflicts,
        )

    # If there are technical conflicts and no tag/serial/PO match, do not link
    if conflicts:
        return None, []

    # 4. Model or part number
    mod_a, mod_b = normalize_identifier(a.model_number), normalize_identifier(b.model_number)
    if mod_a and mod_b and mod_a == mod_b:
        shared: dict[str, Any] = {"model_number": a.model_number}
        v_a, v_b = normalize_vendor(a.vendor), normalize_vendor(b.vendor)
        score = 0.85
        if v_a and v_b and v_a == v_b:
            shared["vendor"] = v_a
            score = 0.90
        return (
            LinkEvidence(
                left_record_id=a.record_id,
                right_record_id=b.record_id,
                left_system=a.system,
                right_system=b.system,
                match_type="model_match",
                shared_fields=shared,
                score=score,
                explanation=f"Matched model number '{a.model_number}'.",
            ),
            [],
        )

    part_a, part_b = normalize_identifier(a.part_number), normalize_identifier(b.part_number)
    if part_a and part_b and part_a == part_b:
        return (
            LinkEvidence(
                left_record_id=a.record_id,
                right_record_id=b.record_id,
                left_system=a.system,
                right_system=b.system,
                match_type="part_match",
                shared_fields={"part_number": a.part_number},
                score=0.85,
                explanation=f"Matched part number '{a.part_number}'.",
            ),
            [],
        )

    # 5. Vendor alias + technical ratings
    v_a, v_b = normalize_vendor(a.vendor), normalize_vendor(b.vendor)
    if v_a and v_b and v_a == v_b:
        tech_shared: dict[str, Any] = {"vendor": v_a}
        tech_count = 0
        if _approx_equal(a.kva, b.kva, 0.01):
            tech_shared["kva"] = a.kva
            tech_count += 1
        if _approx_equal(a.primary_voltage_v, b.primary_voltage_v, 0.02):
            tech_shared["primary_voltage_v"] = a.primary_voltage_v
            tech_count += 1
        if _approx_equal(a.secondary_voltage_v, b.secondary_voltage_v, 0.02):
            tech_shared["secondary_voltage_v"] = a.secondary_voltage_v
            tech_count += 1
        if _approx_equal(a.weight_kg, b.weight_kg, 0.10):
            tech_shared["weight_kg"] = a.weight_kg
            tech_count += 1
        if tech_count >= 2:
            score = min(0.88, 0.76 + 0.04 * tech_count)
            return (
                LinkEvidence(
                    left_record_id=a.record_id,
                    right_record_id=b.record_id,
                    left_system=a.system,
                    right_system=b.system,
                    match_type="vendor_technical",
                    shared_fields=tech_shared,
                    score=score,
                    explanation=f"Matched vendor '{v_a}' with {tech_count} technical rating(s).",
                ),
                [],
            )

    return None, []


@measured
def link_records(records: list[ExternalRecord | dict[str, Any]]) -> RecordLinkingResult:
    """Deterministically link records across systems without guessing on ties or conflicts."""
    parsed: list[ExternalRecord] = [
        r if isinstance(r, ExternalRecord) else ExternalRecord(**r) for r in records
    ]
    n = len(parsed)
    if n == 0:
        return RecordLinkingResult(
            confidence=0.0,
            confidence_basis="No records supplied.",
            summary="No records to link.",
        )

    # Step 1: Build strong-anchor components first (tag, serial, po_line)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    strong_types = {"exact_tag", "normalized_tag", "serial_match", "po_line"}
    pair_evidence: dict[tuple[int, int], tuple[LinkEvidence, list[str]]] = {}

    for i in range(n):
        for j in range(i + 1, n):
            ev, conflicts = _score_pair(parsed[i], parsed[j])
            if ev is not None:
                pair_evidence[(i, j)] = (ev, conflicts)
                if ev.match_type in strong_types:
                    union(i, j)

    # Group indices by strong-anchor root
    def components_map() -> dict[int, list[int]]:
        comps: dict[int, list[int]] = {}
        for idx in range(n):
            comps.setdefault(find(idx), []).append(idx)
        return comps

    def comp_has_tag_or_serial(idxs: list[int]) -> tuple[set[str], set[str]]:
        tags = {t for idx in idxs if (t := normalize_tag(parsed[idx].equipment_tag))}
        serials = {s for idx in idxs if (s := normalize_identifier(parsed[idx].serial_number))}
        return tags, serials

    def comp_profile(root: int, idxs: list[int]) -> ExternalRecord:
        """Build a combined attribute profile for a component (omitting conflicting fields)."""
        def _unique_str(vals: list[str | None], norm_fn) -> str | None:
            normed = {norm_fn(v): v for v in vals if v and norm_fn(v)}
            return next(iter(normed.values())) if len(normed) == 1 else None

        def _unique_num(vals: list[float | None], tol: float) -> float | None:
            present = [v for v in vals if v is not None]
            if not present:
                return None
            first = present[0]
            return first if all(_approx_equal(first, v, tol) for v in present[1:]) else None

        recs = [parsed[idx] for idx in idxs]
        rep = recs[0]
        return ExternalRecord(
            record_id=rep.record_id,
            system=rep.system,
            equipment_tag=_unique_str([r.equipment_tag for r in recs], normalize_tag),
            serial_number=_unique_str([r.serial_number for r in recs], normalize_identifier),
            model_number=_unique_str([r.model_number for r in recs], normalize_identifier),
            part_number=_unique_str([r.part_number for r in recs], normalize_identifier),
            vendor=_unique_str([r.vendor for r in recs], normalize_vendor),
            kva=_unique_num([r.kva for r in recs], 0.01),
            primary_voltage_v=_unique_num([r.primary_voltage_v for r in recs], 0.02),
            secondary_voltage_v=_unique_num([r.secondary_voltage_v for r in recs], 0.02),
            weight_kg=_unique_num([r.weight_kg for r in recs], 0.10),
        )

    # Step 2: Evaluate weak links against component profiles (detecting ambiguity first)
    ambiguous_indices: set[int] = set()
    ambiguous_details: dict[int, list[tuple[int, LinkEvidence]]] = {}

    comps = components_map()
    profiles = {root: comp_profile(root, idxs) for root, idxs in comps.items()}
    weak_matches: dict[int, list[tuple[int, LinkEvidence]]] = {}

    for i in range(n):
        if parsed[i].equipment_tag or parsed[i].serial_number:
            continue
        root_i = find(i)
        if len(comps[root_i]) > 1:
            continue  # already anchored via PO line
        candidate_roots: list[tuple[int, LinkEvidence]] = []
        for rj, prof in profiles.items():
            if rj == root_i:
                continue
            ev, _ = _score_pair(parsed[i], prof)
            if ev is not None:
                candidate_roots.append((rj, ev))

        if len(candidate_roots) >= 2:
            sorted_cands = sorted(candidate_roots, key=lambda kv: kv[1].score, reverse=True)
            top_score = sorted_cands[0][1].score
            tied = [(rj, ev) for rj, ev in sorted_cands if top_score - ev.score <= 0.05]
            if len(tied) >= 2:
                ambiguous_indices.add(i)
                ambiguous_details[i] = tied
                continue
        if candidate_roots:
            best_rj, best_ev = max(candidate_roots, key=lambda kv: kv[1].score)
            weak_matches[i] = [(best_rj, best_ev)]

    # Merge unambiguous weak links only if they don't collide on tags/serials
    for i, matches in weak_matches.items():
        if i in ambiguous_indices:
            continue
        best_rj, best_ev = matches[0]
        ri, rj = find(i), find(best_rj)
        if ri == rj:
            continue
        comps_now = components_map()
        tags_i, ser_i = comp_has_tag_or_serial(comps_now[ri])
        tags_j, ser_j = comp_has_tag_or_serial(comps_now[rj])
        if (tags_i and tags_j and tags_i != tags_j) or (ser_i and ser_j and ser_i != ser_j):
            continue
        rep_j = comps_now[rj][0]
        pair_evidence[(min(i, rep_j), max(i, rep_j))] = (best_ev, [])
        union(ri, rj)

    # Build final groups
    final_comps = components_map()
    groups: list[LinkedRecordGroup] = []
    unlinked: list[ExternalRecord] = []
    ambiguous_groups: list[LinkedRecordGroup] = []
    human_items: list[str] = []

    # Map root -> ambiguous candidates pointing to it
    root_ambiguous_cands: dict[int, list[AmbiguousCandidate]] = {}
    for amb_idx, tied_list in ambiguous_details.items():
        amb_rec = parsed[amb_idx]
        cands_for_amb: list[AmbiguousCandidate] = []
        for target_root, ev in tied_list:
            target_recs = final_comps.get(target_root, [target_root])
            rep = parsed[target_recs[0]]
            cands_for_amb.append(
                AmbiguousCandidate(
                    record_id=rep.record_id,
                    system=rep.system,
                    score=ev.score,
                    reason=f"Tied {ev.match_type} match with {amb_rec.record_id}: {ev.explanation}",
                    shared_fields=ev.shared_fields,
                )
            )
            root_ambiguous_cands.setdefault(target_root, []).append(
                AmbiguousCandidate(
                    record_id=amb_rec.record_id,
                    system=amb_rec.system,
                    score=ev.score,
                    reason=f"Ambiguous {ev.match_type} match; ties with another candidate.",
                    shared_fields=ev.shared_fields,
                )
            )
        amb_digest = hashlib.sha256(amb_rec.record_id.encode()).hexdigest()[:10]
        amb_grp = LinkedRecordGroup(
            canonical_id=f"ambig-{amb_digest}",
            canonical_vendor=normalize_vendor(amb_rec.vendor),
            linked_records=[amb_rec],
            systems_covered=[amb_rec.system],
            confidence=0.0,
            needs_human=True,
            human_reasons=[
                f"Record '{amb_rec.record_id}' ({amb_rec.system}) matches {len(cands_for_amb)} competing candidates."
            ],
            ambiguous_candidates=cands_for_amb,
        )
        ambiguous_groups.append(amb_grp)
        human_items.append(amb_grp.human_reasons[0])

    for root, idxs in sorted(final_comps.items()):
        if len(idxs) == 1 and idxs[0] in ambiguous_indices:
            unlinked.append(parsed[idxs[0]])
            continue
        if len(idxs) == 1 and root not in root_ambiguous_cands:
            unlinked.append(parsed[idxs[0]])
            continue

        recs = [parsed[idx] for idx in idxs]
        evidences: list[LinkEvidence] = []
        conflicts: list[str] = []
        for a_pos in range(len(idxs)):
            for b_pos in range(a_pos + 1, len(idxs)):
                key = (min(idxs[a_pos], idxs[b_pos]), max(idxs[a_pos], idxs[b_pos]))
                if key in pair_evidence:
                    ev, cfl = pair_evidence[key]
                    evidences.append(ev)
                    conflicts.extend(cfl)

        tags = [r.equipment_tag for r in recs if r.equipment_tag]
        vendors = [v for r in recs if (v := normalize_vendor(r.vendor))]
        canonical_tag = tags[0] if tags else None
        canonical_vendor = vendors[0] if vendors else None
        seed = canonical_tag or "|".join(sorted(r.record_id for r in recs))
        canonical_id = f"lnk-{hashlib.sha256(seed.encode()).hexdigest()[:10]}"

        amb_cands = root_ambiguous_cands.get(root, [])
        reasons: list[str] = []
        if conflicts:
            reasons.extend(sorted(set(conflicts)))
        if amb_cands:
            reasons.append(f"{len(amb_cands)} ambiguous external candidate(s) could not be auto-linked.")

        needs_human = bool(reasons)
        if evidences:
            avg_score = round(sum(e.score for e in evidences) / len(evidences), 3)
        else:
            avg_score = 0.0
        if needs_human:
            avg_score = min(avg_score, 0.65)
            human_items.extend(f"{canonical_id}: {r}" for r in reasons)

        groups.append(
            LinkedRecordGroup(
                canonical_id=canonical_id,
                canonical_tag=canonical_tag,
                canonical_vendor=canonical_vendor,
                linked_records=recs,
                systems_covered=sorted({r.system for r in recs}),
                link_evidence=evidences,
                confidence=avg_score,
                needs_human=needs_human,
                human_reasons=reasons,
                ambiguous_candidates=amb_cands,
            )
        )

    all_scored = [g.confidence for g in groups] + [0.0 for _ in ambiguous_groups]
    overall_conf = round(sum(all_scored) / len(all_scored), 3) if all_scored else 0.0
    summary = (
        f"Linked {sum(len(g.linked_records) for g in groups)} record(s) into {len(groups)} group(s); "
        f"{len(ambiguous_groups)} ambiguous, {len(unlinked)} unlinked."
    )
    return RecordLinkingResult(
        groups=groups,
        unlinked_records=unlinked,
        ambiguous_groups=ambiguous_groups,
        confidence=overall_conf,
        confidence_basis=summary,
        needs_human=human_items,
        summary=summary,
    )
