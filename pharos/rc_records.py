"""Conservative links between explicitly supplied procurement records.

No fetching, fuzzy vendor inference, biometric matching, or source authentication.
An identifier-only link is a reviewable lead, not a record merge.
"""

from __future__ import annotations

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

from .telemetry import ReviewedOutput, measured

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Anchor = Literal["equipment_tag", "serial_number", "purchase_order_line", "model_number", "vendor", "rating", "description"]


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
    vendor: Text | None = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] | None = None
    po_number: Text | None = Field(default=None, description="PO number when the line is carried separately.")
    kva: float | None = Field(default=None, gt=0)
    primary_kv: float | None = Field(default=None, gt=0)
    impedance_pct: float | None = Field(default=None, gt=0)
    weight_kg: float | None = Field(default=None, gt=0)


class LinkRequest(BaseModel, extra="forbid"):
    scope: Text = Field(description="Project or package scope shared by all supplied records.")
    records: list[ProcurementRecord] = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def distinct(self):
        keys = {(row.system.casefold(), row.record_id.casefold()) for row in self.records}
        if len(keys) != len(self.records):
            raise ValueError("The same system record cannot appear more than once.")
        return self


class LinkSignal(BaseModel, extra="forbid"):
    field: str
    kind: str
    left_value: str
    right_value: str
    normalized: str | None = None
    weight: float
    detail: str
    left_source: str
    right_source: str


class FieldConflict(BaseModel, extra="forbid"):
    field: str
    left_value: str
    right_value: str
    reason: str
    left_record: str
    right_record: str
    left_source: str
    right_source: str


MatchStatus = Literal["linked", "probable", "conflict", "no_match"]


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
    signals: list[LinkSignal] = Field(default_factory=list)
    conflicting_fields: list[FieldConflict] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0, le=1)
    confidence_basis: str = ""
    match_status: MatchStatus = "probable"


class RecordGroup(BaseModel, extra="forbid"):
    records: list[ProcurementRecord]
    status: Literal["review_link", "conflict", "unlinked"]
    evidence: list[LinkEvidence] = Field(default_factory=list)
    evidence_matches_total: int = 0
    conflicts: list[str] = Field(default_factory=list)
    match_status: MatchStatus = "no_match"
    confidence: float = Field(default=0.0, ge=0, le=1)
    confidence_basis: str = ""
    needs_human: bool = False
    conflict_details: list[dict] = Field(default_factory=list)


class LinkResult(ReviewedOutput):
    scope: Text
    groups: list[RecordGroup]

    review_owner: ClassVar[str] = "project_planner"

    def review_signals(self):
        out = []
        for status, code in (("conflict", "conflicting_evidence"), ("unlinked", "missing_evidence")):
            n = sum(g.status == status for g in self.groups)
            if n:
                out.append((code, f"{n} record group(s) are {status}."))
        if not self.groups:
            out.append(("abstained", "No record group could be formed."))
        return out


@measured
def link_procurement_records(request: LinkRequest) -> LinkResult:
    """Entity-resolve rows across systems; delegates to ``pharos.record_linking``.

    Exact anchors, normalized tags/models/vendors, rating fingerprints and PO references each
    contribute scored signals. Conflicts and ties go to a person; nothing is merged here.
    """
    from .record_linking import resolve_procurement_records
    return resolve_procurement_records(request)
