"""Shared data contracts. Every tool reads and writes these shapes."""
from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr, model_validator

from .telemetry import ReviewedOutput, ToolOutput
from .stages import StagePlan

Role = Literal["spec", "original", "alternate", "logistics", "schedule", "library"]
FieldStatus = Literal["documented", "not_stated", "could_not_read", "conflicting"]
Label = Literal["conclusive", "cleared", "needs_engineer", "not_stated", "could_not_read"]
Answer = Literal["yes", "only_if", "no_not_alone", "no", "needs_data", "no_target"]


class Evidence(BaseModel):
    """A resolvable pointer to the exact place a value came from."""

    document: str
    role: str
    revision: Optional[str] = None
    sha256: str
    page: int
    quote: str
    verified: bool = Field(default=True, description="Exact local document quote verification, not source or issuer authentication.")
    provenance_kind: Literal["caller_assertion", "local_document_quote", "unverified_document_quote"] = Field(
        default="local_document_quote",
        description="Derived evidence provenance; hashing a caller assertion does not independently validate it.",
    )

    @model_validator(mode="after")
    def classify_provenance(self):
        if self.role == "facts":
            self.verified = False
            self.provenance_kind = "caller_assertion"
        else:
            self.provenance_kind = "local_document_quote" if self.verified else "unverified_document_quote"
        return self


class FieldValue(BaseModel):
    field: str
    status: FieldStatus
    value: Any = None  # normalised value (float, str or dict)
    unit: Optional[str] = None
    qualifier: Optional[Literal["min", "max", "nominal"]] = None
    detail: Any = None
    evidence: list[Evidence] = Field(default_factory=list)
    confidence: float = 0.0
    notes: list[str] = Field(default_factory=list)
    unreadable_pages: list[int] = Field(default_factory=list)


class DocumentRef(BaseModel):
    role: str
    name: str
    revision: Optional[str] = None
    sha256: str
    pages: int
    unreadable_pages: list[int] = Field(default_factory=list)
    ocr_review_pages: list[int] = Field(default_factory=list)
    kind: str = "pdf"
    drawing_detected: bool = False
    needs_engineering_drawing_review: bool = False


class DocumentInput(BaseModel):
    role: Role
    path: Optional[str] = None
    text: Optional[str] = None
    content_base64: Optional[str] = None
    name: Optional[str] = None
    revision: Optional[str] = None

    @model_validator(mode="after")
    def one_document_source(self):
        if sum(x is not None for x in (self.path, self.text, self.content_base64)) != 1:
            raise ValueError("Provide exactly one of path, text or content_base64.")
        if self.path == "" or self.content_base64 == "":
            raise ValueError("Document path and encoded content must be nonempty.")
        return self


class CaseInput(BaseModel):
    """What a caller sends to any of the three tools."""

    _file_root: Path | None = PrivateAttr(default=None)

    case_id: Optional[str] = None
    package_dir: Optional[str] = None
    documents: list[DocumentInput] = Field(default_factory=list)
    revised_documents: list[DocumentInput] = Field(default_factory=list)
    project_facts: Optional[dict[str, Any]] = None
    recovery_target_weeks: Optional[float] = None
    expected_version: Optional[int] = Field(default=None, ge=0, description="Latest saved brief version the update is based on.")
    library_dir: Optional[str] = None  # folder of datasheets (PDF/txt) and CSV catalogues searched by find_alternatives
    offered_model: Optional[str] = None  # selects the offered model's column in multi-model tables
    equipment_type: Optional[Literal["transformer", "generator", "switchgear"]] = None
    site_media: Optional[dict[str, Any]] = None  # opt-in job-site photos/transcripts; see pharos.site_media_bridge

    @model_validator(mode="after")
    def _carry_site_media(self):
        if self.site_media:
            self.project_facts = {**(self.project_facts or {}), "site_media": self.site_media}
        return self


class PublicCatalogueSearch(BaseModel, extra="forbid"):
    exclude_manufacturer: Optional[str] = Field(default=None, min_length=1, max_length=120)


class FindAlternativesInput(CaseInput):
    public_catalogue: Optional[PublicCatalogueSearch] = None


class FieldComparison(BaseModel):
    field: str
    label: str
    spec: FieldValue
    original: FieldValue
    alternate: FieldValue
    changed_vs_original: Optional[bool] = None
    deviates_from_spec: Optional[bool] = None


Verdict = Literal["complies", "deviates", "missing", "unreadable", "conflicting", "needs_review"]


class RequirementCheck(BaseModel):
    """One buyer requirement against what the supplier's submittal establishes, with both sides cited."""

    field: str
    label: str
    requirement: Any = None
    unit: Optional[str] = None
    basis: str  # how the requirement was read, e.g. "at least 2,500 kVA"
    submittal_value: Any = None
    verdict: Verdict
    requirement_evidence: list[Evidence] = Field(default_factory=list)
    submittal_evidence: list[Evidence] = Field(default_factory=list)
    searched: Optional[dict[str, Any]] = None  # for missing / unreadable: where we looked and what for
    confidence: float = 0.0
    notes: list[str] = Field(default_factory=list)


class SubmittalCheck(ReviewedOutput):
    case_id: Optional[str] = None
    equipment_type: str
    offered_model: Optional[str] = None
    documents: list[DocumentRef]
    requirements: list[RequirementCheck]
    counts: dict[str, int]
    table_warnings: list[str] = Field(default_factory=list)
    summary: str

    review_owner: ClassVar[str] = "buyer_engineer"

    def review_signals(self):
        out = []
        for verdict, code in (("missing", "missing_evidence"), ("unreadable", "unreadable_evidence"),
                              ("conflicting", "conflicting_evidence"), ("needs_review", "hold")):
            n = self.counts.get(verdict, 0)
            if n:
                out.append((code, f"{n} requirement(s) are {verdict}."))
        if not self.requirements:
            out.append(("abstained", "No requirement could be evaluated."))
        return out


CandidateVerdict = Literal["supported", "needs_confirmation", "falls_short"]


class Candidate(BaseModel):
    confidence: float = Field(default=0.0, ge=0, le=1)
    confidence_basis: str = "No evaluated requirements."
    manufacturer: Optional[str] = None
    model: Optional[str] = None
    product_class: Optional[str] = None
    verdict: CandidateVerdict
    library_document: str
    library_ref: str  # page, table column or CSV row it came from
    requirements: list[RequirementCheck]
    matched: int = 0
    matches: list[str] = Field(default_factory=list)
    shortfalls: list[str] = Field(default_factory=list)
    open_points: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    lead_time_weeks: Optional[float] = None
    notes: list[str] = Field(default_factory=list)


class AlternativesResult(ToolOutput):
    confidence: float = Field(default=0.0, ge=0, le=1)
    confidence_basis: str = "No supported candidate."
    needs_human: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    case_id: Optional[str] = None
    equipment_type: str
    requirements_used: list[str]
    library_documents: list[str]
    manufacturers_considered: list[str]
    candidates: list[Candidate]
    none_supported: bool
    summary: str

    review_owner: ClassVar[str] = "buyer_procurement"

    def review_signals(self):
        if self.none_supported:
            return [("abstained", "No library candidate is supported by the evidence; nothing is proposed.")]
        return []
    notice: str = ("A library listing is not stock, an offer or a certified equivalent. Candidates are proposals to verify: "
                   "each needs a supplier submittal for the exact configuration, checked with check_submittal.")


class Difference(BaseModel):
    field: str
    label: str
    kind: Literal["changed_vs_original", "deviates_from_spec"]
    from_value: Any = None
    to_value: Any = None
    unit: Optional[str] = None
    evidence: list[Evidence] = Field(default_factory=list)


class SupplierGap(BaseModel):
    field: str
    label: str
    status: FieldStatus
    reason: str
    unreadable_pages: list[int] = Field(default_factory=list)


class CompareResult(ReviewedOutput):
    case_id: Optional[str] = None
    equipment_type: str
    documents: list[DocumentRef]
    fields: list[FieldComparison]
    differences: list[Difference]
    supplier_gaps: list[SupplierGap]
    summary: str

    review_owner: ClassVar[str] = "buyer_engineer"

    def review_signals(self):
        code = {"not_stated": "missing_evidence", "could_not_read": "unreadable_evidence", "conflicting": "conflicting_evidence"}
        out = []
        for status, c in code.items():
            n = sum(g.status == status for g in self.supplier_gaps)
            if n:
                out.append((c, f"{n} compared field(s) are {status} in the submittal."))
        if not self.fields:
            out.append(("abstained", "No field could be compared."))
        return out


class FollowUp(BaseModel):
    kind: Literal["vendor", "engineer", "readable_copy", "route", "none"]
    question: Optional[str] = None


class Finding(BaseModel):
    key: str
    topic: Literal["physical", "electrical", "specification", "schedule"]
    label: Label
    title: str
    summary: str
    constraint: Optional[dict[str, Any]] = None
    requirement_evidence: list[Evidence] = Field(default_factory=list)
    supplier_evidence: list[Evidence] = Field(default_factory=list)
    formula: Optional[str] = None
    computed: dict[str, Any] = Field(default_factory=dict)
    scope_note: Optional[str] = None
    follow_up: FollowUp = Field(default_factory=lambda: FollowUp(kind="none"))
    confidence: float = 0.0


class ScreenResult(ReviewedOutput):
    case_id: Optional[str] = None
    findings: list[Finding]
    missing_project_facts: list[str]
    summary: str
    disposition: Literal["clear", "needs_review", "not_clear"] = Field(
        default="needs_review",
        description="clear: every screened constraint is satisfied with cited requirement and supplier evidence and nothing is open "
                    "(clears the screened constraints only, not unscreened ones); not_clear: a screened constraint is violated; "
                    "needs_review: anything open, missing or unread.",
    )
    cleared_constraints: list[str] = Field(default_factory=list, description="Finding keys cleared with cited evidence.")

    review_owner: ClassVar[str] = "buyer_engineer"

    def review_signals(self):
        out = []
        for label, code in (("needs_engineer", "hold"), ("not_stated", "missing_evidence"), ("could_not_read", "unreadable_evidence")):
            n = sum(f.label == label for f in self.findings)
            if n:
                out.append((code, f"{n} finding(s) are {label}."))
        if self.missing_project_facts:
            out.append(("missing_evidence", f"{len(self.missing_project_facts)} project fact(s) are missing."))
        if not self.findings:
            out.append(("abstained", "No constraint finding could be evaluated."))
        return out


class MilestoneResult(BaseModel):
    name: str
    baseline_week: Optional[float] = None
    alternate_week_best: Optional[float] = None
    alternate_week_conservative: Optional[float] = None
    max_recoverable_weeks: Optional[float] = None
    conservative_recoverable_weeks: Optional[float] = None
    weeks_earlier_alternate_ships: Optional[float] = None
    controlling_item_baseline: Optional[str] = None
    controlling_item_alternate: Optional[str] = None
    install_test_weeks: Optional[float] = None


class Requirement(BaseModel):
    item: str
    currently_week: Optional[float] = None
    must_be_ready_by_week: float
    owner: Optional[str] = None


class CostItem(BaseModel):
    item: str
    amount: float
    currency: str
    source: str


class BuyerPrice(BaseModel):
    amount: float
    currency: str
    sources: list[str]


class BuyerSnapshot(BaseModel):
    target_weeks: Optional[float] = None
    action: str
    option: Optional[str] = None
    price: Optional[BuyerPrice] = None
    handoff_week_best: Optional[float] = None
    handoff_week_conservative: Optional[float] = None
    next_call: Optional[dict[str, str]] = None


class DecisionDiff(BaseModel):
    from_version: int
    to_version: int
    changed: list[dict[str, Any]] = Field(default_factory=list)
    updated: list[dict[str, Any]] = Field(default_factory=list)
    still_open: list[str] = Field(default_factory=list)
    unchanged_settled: list[str] = Field(default_factory=list)
    new: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    milestone_moved: bool = False
    answer_before: Optional[str] = None
    answer_after: Optional[str] = None
    max_recoverable_before: Optional[float] = None
    max_recoverable_after: Optional[float] = None
    buyer_before: Optional[BuyerSnapshot] = None
    buyer_after: Optional[BuyerSnapshot] = None


PlanFit = Literal["not_set", "needs_data", "not_met", "conditional", "met"]


class PlanLineAction(BaseModel):
    line_id: str
    name: str
    ready_week: int | None
    baseline_week: int
    hard_deadline_margin_weeks: int | None
    recovery_target_margin_weeks: int | None
    action: Literal["request_ready_date", "resolve_condition", "seek_earlier_date", "confirm_date", "keep_order"]
    owner: str | None = None
    instruction: str
    source: str
    conditions: list[str] = Field(default_factory=list)


class PlanAssessment(BaseModel):
    option_id: str
    description: str
    hard_deadline_week: int | None = None
    hard_deadline_source: str | None = None
    requested_recovery_weeks: float | None = None
    handoff_week_best: float | None = None
    handoff_week_conservative: float | None = None
    recovery_weeks_best: float | None = None
    recovery_weeks_conservative: float | None = None
    hard_deadline_status: PlanFit
    requested_target_status: PlanFit
    hard_deadline_slack_weeks: float | None = None
    conditions: list[str] = Field(default_factory=list)
    line_actions: list[PlanLineAction] = Field(default_factory=list)
    next_call: dict[str, str] | None = None


class DecisionResult(ToolOutput):
    decision_confidence: None = Field(default=None, description="Procurement outcome probability stays absent until validated against independent outcomes.")
    decision_confidence_basis: str = "No independent procurement-outcome calibration is available."
    case_id: str
    version: int
    inputs_hash: str
    requirement_checks: list[RequirementCheck] = Field(default_factory=list)
    target_weeks: Optional[float] = None
    answer: Answer = Field(description="Best available schedule plan against the requested target or hard deadline.")
    headline: str
    substitute_answer: Answer | None = Field(default=None, description="Answer for the substitution alone, without an existing-order expedite.")
    substitute_recovery_weeks: float | None = Field(default=None, description="Modeled weeks recovered by the substitution alone; negative means later than baseline.")
    substitute_headline: str | None = None
    schedule_answer: PlanFit | None = Field(default=None, description="Best plan's worst fit across the hard deadline and requested recovery.")
    buyer_plan_id: str | None = Field(default=None, description="Overall plan to pursue when the buyer action is not ask: keep, substitute, expedite or combined ID.")
    baseline_plan: PlanAssessment | None = None
    substitute_plan: PlanAssessment | None = None
    best_schedule_plan: PlanAssessment | None = Field(default=None, description="Best dated schedule path, including a conditional or closest option when no offer fully meets the target.")
    milestone: Optional[MilestoneResult] = None
    conditions: list[str] = Field(default_factory=list)
    requirements_to_hit_target: list[Requirement] = Field(default_factory=list)
    next_call: Optional[dict[str, str]] = None
    settled: list[str] = Field(default_factory=list)
    open: list[str] = Field(default_factory=list)
    costs: list[CostItem] = Field(default_factory=list)
    cost_note: str = ""
    findings: list[Finding] = Field(default_factory=list)
    vendor_questions: list[str] = Field(default_factory=list)
    engineer_questions: list[str] = Field(default_factory=list)
    readable_copy_requests: list[str] = Field(default_factory=list)
    missing_project_facts: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    confidence_basis: str = "No evidence was evaluated."
    evidence_score_basis: str | None = None
    needs_human: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    options: list[dict[str, Any]] = Field(default_factory=list)  # recovery options compared at the same milestone
    ranking: list[dict[str, Any]] = Field(default_factory=list)  # PO lines ordered by effect on the milestone
    recommendation: Optional[str] = None
    recommended_option_id: Optional[str] = Field(default=None, description="Priced expedite or combined option under review; null for keep and substitute paths. Not authorization to buy.")
    buyer_action: Literal["ask", "keep", "switch", "expedite", "switch_and_expedite"] = "ask"

    def review_signals(self):
        out = []
        if self.buyer_action == "ask":
            out.append(("hold", "buyer_action is ask: the decision is handed to a person."))
        for verdict, code in (("missing", "missing_evidence"), ("unreadable", "unreadable_evidence"),
                              ("conflicting", "conflicting_evidence"), ("needs_review", "hold")):
            n = sum(c.verdict == verdict for c in self.requirement_checks)
            if n:
                out.append((code, f"{n} requirement check(s) are {verdict}."))
        if self.missing_project_facts:
            out.append(("missing_evidence", f"{len(self.missing_project_facts)} project fact(s) are missing."))
        return out
    arrival: Optional[dict[str, Any]] = None
    stage_path: StagePlan | None = None
    documents: list[DocumentRef] = Field(default_factory=list)
    diff: Optional[DecisionDiff] = None
    history: list[dict[str, Any]] = Field(default_factory=list)
    notice: str = (
        "Pre-screen only. Pharos does not approve engineering; open items go to the "
        "vendor or the engineer of record."
    )
