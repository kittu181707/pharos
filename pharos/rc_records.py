"""Conservative links between explicitly supplied procurement records.

No fetching, fuzzy vendor inference, biometric matching, or source authentication.
An identifier-only link is a reviewable lead, not a record merge.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .telemetry import ReviewedOutput, measured

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Anchor = Literal["equipment_tag", "serial_number", "purchase_order_line"]
_FIELDS: tuple[Anchor, ...] = ("equipment_tag", "serial_number", "purchase_order_line")


class ProcurementRecord(BaseModel, extra="forbid"):
    record_id: Text
    system: Text
    source: Text = Field(description="Caller-supplied document/page, system row, or record locator.")
    equipment_tag: Text | None = None
    serial_number: Text | None = None
    purchase_order_line: Text | None = Field(
        default=None, description="Qualified PO and line identifier, not a bare line number.",
    )
    model_number: Text | None = None


class LinkRequest(BaseModel, extra="forbid"):
    scope: Text = Field(description="Project or package scope shared by all supplied records.")
    records: list[ProcurementRecord] = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def distinct(self):
        keys = {(row.system.casefold(), row.record_id.casefold()) for row in self.records}
        if len(keys) != len(self.records):
            raise ValueError("The same system record cannot appear more than once.")
        return self


class LinkEvidence(BaseModel, extra="forbid"):
    anchor: Anchor
    value: Text
    left_record: Text
    left_system: Text
    left_source: Text
    right_record: Text
    right_system: Text
    right_source: Text
    source_authentication: Literal["caller_supplied"] = "caller_supplied"


class RecordGroup(BaseModel, extra="forbid"):
    records: list[ProcurementRecord]
    status: Literal["review_link", "conflict", "unlinked"]
    evidence: list[LinkEvidence] = Field(default_factory=list)
    evidence_matches_total: int = 0
    conflicts: list[str] = Field(default_factory=list)


class LinkResult(ReviewedOutput):
    scope: Text
    groups: list[RecordGroup]


@measured
def link_procurement_records(request: LinkRequest) -> LinkResult:
    """Link cross-system rows only on exact anchors; quarantine conflicting components."""
    rows = sorted(request.records, key=lambda row: (row.system.casefold(), row.record_id.casefold()))
    parent = list(range(len(rows)))
    indices: dict[tuple[Anchor, str], list[int]] = defaultdict(list)
    for i, row in enumerate(rows):
        for anchor in _FIELDS:
            value = getattr(row, anchor)
            if value is not None:
                indices[anchor, value.casefold()].append(i)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges = []
    for (anchor, _), group in indices.items():
        for i, j in combinations(group, 2):
            # Same-system duplicates are surfaced only when they collide on a cross-system link.
            if rows[i].system.casefold() == rows[j].system.casefold():
                continue
            left, right = rows[i], rows[j]
            edges.append((i, LinkEvidence(
                anchor=anchor, value=getattr(left, anchor),
                left_record=left.record_id, left_system=left.system, left_source=left.source,
                right_record=right.record_id, right_system=right.system, right_source=right.source,
            )))
            parent[find(j)] = find(i)
    components: dict[int, list[ProcurementRecord]] = defaultdict(list)
    evidence: dict[int, list[LinkEvidence]] = defaultdict(list)
    for i, row in enumerate(rows):
        components[find(i)].append(row)
    for i, edge in edges:
        evidence[find(i)].append(edge)

    groups = []
    notes = []
    for index, records in components.items():
        if len(records) == 1:
            groups.append(RecordGroup(records=records, status="unlinked"))
            notes.append("Supply a shared tag, serial, or fully qualified PO line for unlinked rows.")
            continue
        conflicts = [
            f"Conflicting {field} values in the proposed component."
            for field in (*_FIELDS, "model_number")
            if len({value.casefold() for row in records if (value := getattr(row, field))}) > 1
        ]
        if len({row.system.casefold() for row in records}) != len(records):
            conflicts.append("Multiple competing rows from the same system.")
        status = "conflict" if conflicts else "review_link"
        matches = evidence[index]
        groups.append(RecordGroup(records=records, status=status, evidence=matches[:120],
                                  evidence_matches_total=len(matches), conflicts=conflicts))
        notes.append("Resolve contradictory anchors before importing." if conflicts else
                     "Compare the linked records with their originals before merging.")
    return LinkResult(
        scope=request.scope, groups=groups, confidence=0,
        confidence_basis="Exact matches are evidence leads; source authenticity and record identity are unverified.",
        needs_human=list(dict.fromkeys(notes)),
        limitations=["One caller-declared project only.", "Model name, vendor, and approximate units are never join keys.",
                     "At most 120 matching source pairs per group are returned; the total is reported."],
    )
