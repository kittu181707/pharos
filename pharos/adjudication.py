"""Operator-side review preparation and HMAC integrity checks.

Callers must obtain reviewer identity and role from trusted operator access
controls. HMAC is symmetric integrity, not a public digital signature, role
authentication, approval authority, or authorization to release engineering work.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal, Mapping, Sequence

from pydantic import BaseModel, Field, field_validator

AdjudicationRole = Literal[
    "engineer_of_record",
    "planner",
    "estimator",
    "procurement_manager",
]
SignOffDisposition = Literal["approved", "rejected", "clarification_requested"]
AdjudicationItemCategory = Literal["needs_engineer", "needs_human", "unverified_lead"]

EvidenceKind = Literal["quote", "vendor_cert", "insurance", "test_report"]
EvidenceFreshnessStatus = Literal["fresh", "expiring_soon", "expired", "missing_date", "inconsistent_dates"]

VALID_ROLES: tuple[AdjudicationRole, ...] = (
    "engineer_of_record",
    "planner",
    "estimator",
    "procurement_manager",
)
VALID_DISPOSITIONS: tuple[SignOffDisposition, ...] = (
    "approved",
    "rejected",
    "clarification_requested",
)
VALID_EVIDENCE_KINDS: tuple[EvidenceKind, ...] = (
    "quote",
    "vendor_cert",
    "insurance",
    "test_report",
)


class AdjudicationError(ValueError):
    """Base error for adjudication and compliance gate failures."""


class TamperedPayloadError(AdjudicationError):
    """Raised when an adjudication packet fails SHA-256 payload digest verification."""


class RoleAuthorizationError(PermissionError):
    """Raised when a reviewer role is not authorized to sign off on a packet."""


class AdjudicationItem(BaseModel):
    """One item in a decision or screening result requiring human judgement."""

    item_id: str
    category: AdjudicationItemCategory
    title: str
    summary: str
    required_role: AdjudicationRole
    high_risk: bool = False
    source: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AdjudicationPacket(BaseModel):
    """Structured human-review packet bound to a decision payload by SHA-256."""

    packet_id: str
    case_id: str
    target_role: AdjudicationRole
    created_at: datetime
    decision_payload: dict[str, Any]
    authoritative_use: Literal[False] = False
    payload_digest: str
    review_digest: str = ""
    items: list[AdjudicationItem] = Field(default_factory=list)
    requires_engineer_signoff: bool = False
    high_risk_items: list[str] = Field(default_factory=list)
    auto_approval_blocked: bool = False
    status: Literal["pending", "approved", "rejected", "clarification_requested"] = "pending"


class SignOffRecord(BaseModel):
    """HMAC-SHA256 signed human adjudication record."""

    packet_id: str
    case_id: str
    payload_digest: str
    review_digest: str
    reviewer_id: str
    reviewer_role: AdjudicationRole
    disposition: SignOffDisposition
    rationale: str
    signed_at: datetime
    signature: str


class AdjudicationGateResult(BaseModel):
    """Outcome of checking whether a packet can proceed to approval."""

    allowed: bool
    authoritative_use: Literal[False] = False
    reasons: list[str] = Field(default_factory=list)


class EvidencePolicy(BaseModel):
    """Maximum allowed age (in days) per evidence category and warning window."""

    quote_max_age_days: int = Field(default=30, ge=1)
    vendor_cert_max_age_days: int = Field(default=365, ge=1)
    insurance_max_age_days: int = Field(default=365, ge=1)
    test_report_max_age_days: int = Field(default=180, ge=1)
    expiring_soon_window_days: int = Field(default=14, ge=0)
    block_on_missing_date: bool = True

    def max_age_for(self, kind: EvidenceKind) -> int:
        """Return the configured maximum age in days for an evidence kind."""
        mapping: dict[EvidenceKind, int] = {
            "quote": self.quote_max_age_days,
            "vendor_cert": self.vendor_cert_max_age_days,
            "insurance": self.insurance_max_age_days,
            "test_report": self.test_report_max_age_days,
        }
        if kind not in mapping:
            raise ValueError(f"Unsupported evidence kind: {kind!r}")
        return mapping[kind]


class EvidenceRecord(BaseModel):
    """An evidence artifact subject to expiration and revalidation checks."""

    evidence_id: str = Field(min_length=1, max_length=160)
    kind: EvidenceKind
    issued_date: date | None = None
    expires_date: date | None = None
    vendor: str | None = None
    document: str | None = None
    description: str | None = None

    @field_validator("issued_date", "expires_date", mode="before")
    @classmethod
    def _coerce_date(cls, value: Any) -> date | None:
        if value is None or isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            return date.fromisoformat(text)
        raise ValueError(f"Invalid date value: {value!r}")


class EvidenceFreshnessItem(BaseModel):
    """Freshness evaluation for a single evidence record."""

    evidence_id: str
    kind: EvidenceKind
    status: EvidenceFreshnessStatus
    issued_date: date | None = None
    effective_expiry_date: date | None = None
    age_days: int | None = None
    days_until_expiry: int | None = None
    vendor: str | None = None
    document: str | None = None
    reason: str


class RevalidationRequest(BaseModel):
    """Structured request to renew or supply dates for stale evidence."""

    evidence_id: str
    kind: EvidenceKind
    status: EvidenceFreshnessStatus
    priority: Literal["urgent", "proactive"]
    requested_action: Literal["revalidate", "supply_date", "renew_soon"]
    vendor: str | None = None
    document: str | None = None
    reason: str


class EvidenceFreshnessReport(BaseModel):
    """Aggregated evidence freshness check and auto-approval gate."""

    as_of_date: date
    authoritative_use: Literal[False] = False
    limitation: str = "Date policy only; the caller-supplied dates are not independently verified."
    policy: EvidencePolicy
    items: list[EvidenceFreshnessItem] = Field(default_factory=list)
    counts: dict[EvidenceFreshnessStatus, int] = Field(default_factory=dict)
    auto_approval_blocked: bool = False
    blocked_reasons: list[str] = Field(default_factory=list)
    revalidation_requests: list[RevalidationRequest] = Field(default_factory=list)


class SpecialistAuditItem(BaseModel):
    """Audit result for a single specialist output."""

    index: int
    specialist_name: str
    passed: bool
    schema_complete: bool
    has_citations: bool
    confidence_valid: bool
    handoff_compliant: bool
    missing_fields: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SpecialistAuditSummary(BaseModel):
    """Summary of schema, citation, confidence, and handoff checks across outputs."""

    total_outputs: int
    audit_scope: Literal["structural_only"] = "structural_only"
    passed_count: int
    failed_count: int
    overall_passed: bool
    issue_counts: dict[str, int] = Field(default_factory=dict)
    items: list[SpecialistAuditItem] = Field(default_factory=list)


def _to_plain_dict(obj: Mapping[str, Any] | BaseModel) -> dict[str, Any]:
    """Normalize a mapping or Pydantic model into a plain JSON-compatible dict."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, Mapping):
        return json.loads(json.dumps(dict(obj), sort_keys=True, default=str))
    raise TypeError(f"Expected Mapping or BaseModel, got {type(obj).__name__}")


def _canonical_json(data: Any) -> bytes:
    """Serialize data deterministically for hashing and HMAC signing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def compute_payload_digest(decision_payload: Mapping[str, Any] | BaseModel) -> str:
    """Compute a deterministic SHA-256 hex digest for a decision payload."""
    plain = _to_plain_dict(decision_payload)
    return hashlib.sha256(_canonical_json(plain)).hexdigest()


def _normalize_secret_key(secret_key: str | bytes) -> bytes:
    """Validate and encode an HMAC secret key."""
    if isinstance(secret_key, str):
        secret_key = secret_key.encode("utf-8")
    if not isinstance(secret_key, bytes) or len(secret_key) < 32:
        raise ValueError("Use at least 32 bytes of purpose-specific operator HMAC key material.")
    return secret_key


def _review_digest(packet: AdjudicationPacket) -> str:
    content = packet.model_dump(mode="json", exclude={"status", "review_digest"})
    return hashlib.sha256(_canonical_json(content)).hexdigest()


def _verified_payload(packet: AdjudicationPacket) -> bool:
    return (
        hmac.compare_digest(compute_payload_digest(packet.decision_payload), packet.payload_digest)
        and hmac.compare_digest(_review_digest(packet), packet.review_digest)
    )


def _signoff_message(
    *,
    packet_id: str,
    case_id: str,
    payload_digest: str,
    review_digest: str,
    reviewer_id: str,
    reviewer_role: AdjudicationRole,
    disposition: SignOffDisposition,
    rationale: str,
    signed_at: datetime,
) -> bytes:
    """Build the canonical byte payload covered by a sign-off HMAC signature."""
    return _canonical_json(
        {
            "packet_id": packet_id,
            "case_id": case_id,
            "payload_digest": payload_digest,
            "review_digest": review_digest,
            "reviewer_id": reviewer_id,
            "reviewer_role": reviewer_role,
            "disposition": disposition,
            "rationale": rationale,
            "signed_at": signed_at.astimezone(timezone.utc).isoformat(),
        }
    )


def _is_unverified_entry(entry: Mapping[str, Any]) -> bool:
    """Return True when an evidence, candidate, or lead entry is marked unverified."""
    if entry.get("verified") is False or entry.get("lead_verified") is False:
        return True
    status = str(entry.get("status", "")).lower()
    return status in {"unverified", "unconfirmed"}


def _append_unique_item(
    items: list[AdjudicationItem],
    seen: set[tuple[str, str, str]],
    item: AdjudicationItem,
) -> None:
    """Append an AdjudicationItem if an equivalent entry has not been recorded."""
    sig = (item.category, item.item_id, item.summary)
    if sig not in seen:
        seen.add(sig)
        items.append(item)


def _extract_unverified_from_evidence_list(
    ev_list: Any,
    parent_label: str,
    target_role: AdjudicationRole,
    items: list[AdjudicationItem],
    seen: set[tuple[str, str, str]],
) -> None:
    """Extract AdjudicationItems for any unverified evidence entries."""
    if not isinstance(ev_list, list):
        return
    for idx, ev in enumerate(ev_list):
        if not isinstance(ev, Mapping) or not _is_unverified_entry(ev):
            continue
        doc = str(ev.get("document") or ev.get("source") or "unknown document")
        quote = str(ev.get("quote") or ev.get("summary") or "Unverified evidence lead.")
        _append_unique_item(
            items,
            seen,
            AdjudicationItem(
                item_id=f"{parent_label}:unverified:{idx}",
                category="unverified_lead",
                title=f"Unverified lead in {parent_label}",
                summary=f"{doc}: {quote}",
                required_role=target_role,
                high_risk=False,
                source=doc,
                metadata=dict(ev),
            ),
        )


def _extract_adjudication_items(
    target_role: AdjudicationRole,
    payload: dict[str, Any],
    findings: Sequence[Mapping[str, Any] | BaseModel],
) -> list[AdjudicationItem]:
    """Collect needs_engineer, needs_human, and unverified_lead items deterministically."""
    items: list[AdjudicationItem] = []
    seen: set[tuple[str, str, str]] = set()

    for idx, raw_finding in enumerate(findings):
        finding = _to_plain_dict(raw_finding)
        key = str(finding.get("key") or finding.get("id") or f"finding-{idx}")
        label = str(finding.get("label") or finding.get("status") or "").lower()
        follow_up = finding.get("follow_up") if isinstance(finding.get("follow_up"), Mapping) else {}
        follow_up_kind = str(follow_up.get("kind", "")).lower()

        if label == "needs_engineer" or follow_up_kind == "engineer":
            title = str(finding.get("title") or key)
            summary = str(
                finding.get("summary")
                or follow_up.get("question")
                or "Engineering judgement required."
            )
            _append_unique_item(
                items,
                seen,
                AdjudicationItem(
                    item_id=key,
                    category="needs_engineer",
                    title=title,
                    summary=summary,
                    required_role="engineer_of_record",
                    high_risk=True,
                    source=str(finding.get("topic") or "finding"),
                    metadata={"label": label, "follow_up_kind": follow_up_kind},
                ),
            )

        for ev_field in ("requirement_evidence", "supplier_evidence", "evidence"):
            _extract_unverified_from_evidence_list(
                finding.get(ev_field),
                key,
                target_role,
                items,
                seen,
            )

    human_entries = payload.get("needs_human") or []
    if human_entries is True or isinstance(human_entries, str):
        human_entries = [human_entries if isinstance(human_entries, str) else "Human review required by the source tool."]
    if not isinstance(human_entries, list):
        raise ValueError("Unsupported human-review declaration in source payload.")
    for idx, entry in enumerate(human_entries):
        if isinstance(entry, Mapping):
            item_id = str(entry.get("id") or entry.get("key") or f"needs-human-{idx}")
            summary = str(entry.get("summary") or entry.get("description") or entry)
            title = str(entry.get("title") or "Human judgement required")
            high_risk = bool(entry.get("high_risk", False))
        else:
            item_id = f"needs-human-{idx}"
            summary = str(entry)
            title = "Human judgement required"
            high_risk = False
        _append_unique_item(
            items,
            seen,
            AdjudicationItem(
                item_id=item_id,
                category="needs_human",
                title=title,
                summary=summary,
                required_role=target_role,
                high_risk=high_risk,
                source="decision_payload.needs_human",
            ),
        )

    for lead_field in ("unverified_leads", "leads", "candidates", "vendors", "options"):
        entries = payload.get(lead_field)
        if not isinstance(entries, list):
            continue
        for idx, entry in enumerate(entries):
            if isinstance(entry, str) and lead_field == "unverified_leads":
                _append_unique_item(
                    items,
                    seen,
                    AdjudicationItem(
                        item_id=f"unverified-lead-{idx}",
                        category="unverified_lead",
                        title="Unverified lead",
                        summary=entry,
                        required_role=target_role,
                        high_risk=False,
                        source=f"decision_payload.{lead_field}",
                    ),
                )
            elif isinstance(entry, Mapping) and (
                lead_field == "unverified_leads" or _is_unverified_entry(entry)
            ):
                item_id = str(entry.get("id") or entry.get("model") or f"{lead_field}-{idx}")
                summary = str(
                    entry.get("summary")
                    or entry.get("description")
                    or entry.get("name")
                    or entry.get("vendor")
                    or item_id
                )
                _append_unique_item(
                    items,
                    seen,
                    AdjudicationItem(
                        item_id=item_id,
                        category="unverified_lead",
                        title=f"Unverified lead ({lead_field})",
                        summary=summary,
                        required_role=target_role,
                        high_risk=bool(entry.get("high_risk", False)),
                        source=f"decision_payload.{lead_field}",
                        metadata=dict(entry),
                    ),
                )

    for req_field in ("requirement_checks", "requirements"):
        reqs = payload.get(req_field)
        if not isinstance(reqs, list):
            continue
        for idx, req in enumerate(reqs):
            if not isinstance(req, Mapping):
                continue
            parent_label = str(req.get("field") or req.get("id") or f"{req_field}-{idx}")
            for ev_field in ("requirement_evidence", "submittal_evidence", "evidence"):
                _extract_unverified_from_evidence_list(
                    req.get(ev_field),
                    parent_label,
                    target_role,
                    items,
                    seen,
                )

    return items


def create_adjudication_packet(
    case_id: str,
    target_role: AdjudicationRole,
    decision_payload: Mapping[str, Any] | BaseModel,
    findings: Sequence[Mapping[str, Any] | BaseModel] | None = None,
) -> AdjudicationPacket:
    """Build a SHA-256-bound review packet for items requiring human judgement."""
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("case_id must be a non-empty string.")
    if target_role not in VALID_ROLES:
        raise ValueError(f"Unsupported target_role: {target_role!r}")

    payload = _to_plain_dict(decision_payload)
    payload_digest = compute_payload_digest(payload)
    effective_findings = list(payload.get("findings") or [])
    if findings is not None:
        effective_findings.extend(findings)  # supplemental only; never replace source critical findings
    items = _extract_adjudication_items(target_role, payload, effective_findings)

    high_risk_items = [
        item.item_id
        for item in items
        if item.category == "needs_engineer" or item.high_risk
    ]
    requires_engineer = any(
        item.category == "needs_engineer" or item.required_role == "engineer_of_record"
        for item in items
    )

    packet = AdjudicationPacket(
        packet_id=f"adj-{case_id}-{payload_digest[:12]}",
        case_id=case_id,
        target_role=target_role,
        created_at=datetime.now(timezone.utc),
        decision_payload=payload,
        payload_digest=payload_digest,
        items=items,
        requires_engineer_signoff=requires_engineer,
        high_risk_items=high_risk_items,
        auto_approval_blocked=bool(items or requires_engineer),
        status="pending",
    )
    packet.review_digest = _review_digest(packet)
    return packet


def verify_signoff_signature(
    record: SignOffRecord,
    packet: AdjudicationPacket,
    secret_key: str | bytes,
) -> bool:
    """Verify that a SignOffRecord HMAC signature matches the packet and secret_key."""
    try:
        key_bytes = _normalize_secret_key(secret_key)
    except ValueError:
        return False
    if not _verified_payload(packet) or not hmac.compare_digest(record.review_digest, packet.review_digest):
        return False
    if not hmac.compare_digest(record.payload_digest, packet.payload_digest):
        return False
    if record.packet_id != packet.packet_id or record.case_id != packet.case_id:
        return False

    msg = _signoff_message(
        packet_id=record.packet_id,
        case_id=record.case_id,
        payload_digest=record.payload_digest,
        review_digest=record.review_digest,
        reviewer_id=record.reviewer_id,
        reviewer_role=record.reviewer_role,
        disposition=record.disposition,
        rationale=record.rationale,
        signed_at=record.signed_at,
    )
    expected = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, record.signature)


def record_adjudication_signoff(
    packet: AdjudicationPacket,
    reviewer_id: str,
    reviewer_role: AdjudicationRole,
    disposition: SignOffDisposition,
    rationale: str,
    secret_key: str | bytes,
) -> SignOffRecord:
    """Validate role & payload integrity and record an HMAC-signed SignOffRecord."""
    key_bytes = _normalize_secret_key(secret_key)
    if not isinstance(reviewer_id, str) or not reviewer_id.strip():
        raise ValueError("reviewer_id must be a non-empty string.")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("rationale must be a non-empty string.")
    if reviewer_role not in VALID_ROLES:
        raise ValueError(f"Unsupported reviewer_role: {reviewer_role!r}")
    if disposition not in VALID_DISPOSITIONS:
        raise ValueError(f"Unsupported disposition: {disposition!r}")

    if not _verified_payload(packet):
        raise TamperedPayloadError(
            "Payload digest mismatch: adjudication packet payload has been tampered with."
        )

    if reviewer_role != packet.target_role:
        raise RoleAuthorizationError(
            f"Reviewer role {reviewer_role!r} is not authorized for packet target_role "
            f"{packet.target_role!r}."
        )

    if (
        disposition == "approved"
        and packet.requires_engineer_signoff
        and reviewer_role != "engineer_of_record"
    ):
        raise RoleAuthorizationError(
            "High-risk or needs_engineer items require approval by 'engineer_of_record'."
        )

    signed_at = datetime.now(timezone.utc)
    msg = _signoff_message(
        packet_id=packet.packet_id,
        case_id=packet.case_id,
        payload_digest=packet.payload_digest,
        review_digest=packet.review_digest,
        reviewer_id=reviewer_id,
        reviewer_role=reviewer_role,
        disposition=disposition,
        rationale=rationale,
        signed_at=signed_at,
    )
    signature = hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()
    packet.status = disposition

    return SignOffRecord(
        packet_id=packet.packet_id,
        case_id=packet.case_id,
        payload_digest=packet.payload_digest,
        review_digest=packet.review_digest,
        reviewer_id=reviewer_id,
        reviewer_role=reviewer_role,
        disposition=disposition,
        rationale=rationale,
        signed_at=signed_at,
        signature=signature,
    )


def evaluate_adjudication_gate(
    packet: AdjudicationPacket,
    signoff: SignOffRecord | None = None,
    secret_key: str | bytes | None = None,
    evidence_report: EvidenceFreshnessReport | None = None,
) -> AdjudicationGateResult:
    """Check whether auto-approval or release is permitted given sign-off and evidence."""
    reasons: list[str] = []

    if not _verified_payload(packet):
        reasons.append("Packet payload_digest integrity check failed.")

    if evidence_report is not None and evidence_report.auto_approval_blocked:
        reasons.extend(evidence_report.blocked_reasons or ["Expired or undated evidence blocks approval."])

    # Even a packet with no extracted items is not itself human approval.
    if signoff is None:
        reasons.append(
            f"Human sign-off required from {packet.target_role!r} "
            f"({len(packet.items)} open item(s))."
        )
    else:
        if signoff.disposition != "approved":
            reasons.append(f"Sign-off disposition is {signoff.disposition!r}, not 'approved'.")
        if signoff.reviewer_role != packet.target_role:
            reasons.append(
                f"Sign-off role {signoff.reviewer_role!r} does not match target_role "
                f"{packet.target_role!r}."
            )
        if packet.requires_engineer_signoff and signoff.reviewer_role != "engineer_of_record":
            reasons.append("Engineer of record sign-off required for needs_engineer/high-risk items.")
        if secret_key is None or not verify_signoff_signature(signoff, packet, secret_key):
            reasons.append("A trusted operator key and a valid sign-off signature are required.")

    return AdjudicationGateResult(allowed=not reasons, reasons=reasons)


def _coerce_as_of_date(as_of_date: date | datetime | str) -> date:
    """Convert a date, datetime, or ISO date string into a calendar date."""
    if isinstance(as_of_date, datetime):
        return as_of_date.date()
    if isinstance(as_of_date, date):
        return as_of_date
    if isinstance(as_of_date, str):
        return date.fromisoformat(as_of_date.strip())
    raise TypeError(f"Unsupported as_of_date type: {type(as_of_date).__name__}")


def evaluate_evidence_freshness(
    records: Sequence[EvidenceRecord | Mapping[str, Any]],
    as_of_date: date | datetime | str,
    policy: EvidencePolicy | None = None,
) -> EvidenceFreshnessReport:
    """Evaluate evidence expiration against EvidencePolicy and emit revalidation requests."""
    active_policy = policy or EvidencePolicy()
    if not 1 <= len(records) <= 1000:
        raise ValueError("Provide between 1 and 1000 bounded evidence records.")
    ref_date = _coerce_as_of_date(as_of_date)

    items: list[EvidenceFreshnessItem] = []
    counts: dict[EvidenceFreshnessStatus, int] = {
        "fresh": 0,
        "expiring_soon": 0,
        "expired": 0,
        "missing_date": 0,
        "inconsistent_dates": 0,
    }
    blocked_reasons: list[str] = []
    revalidation_requests: list[RevalidationRequest] = []

    seen_evidence_ids: set[str] = set()
    for raw in records:
        record = raw if isinstance(raw, EvidenceRecord) else EvidenceRecord.model_validate(raw)
        if record.evidence_id in seen_evidence_ids:
            raise ValueError("Evidence IDs must be unique within a freshness check.")
        seen_evidence_ids.add(record.evidence_id)
        max_age = active_policy.max_age_for(record.kind)

        if (record.issued_date is not None and record.issued_date > ref_date) or (
            record.issued_date is not None and record.expires_date is not None
            and record.expires_date < record.issued_date
        ):
            status = "inconsistent_dates"
            effective_expiry = age_days = days_until_expiry = None
            reason = f"{record.kind} '{record.evidence_id}' has a future or contradictory date."
            blocked_reasons.append(reason)
            revalidation_requests.append(RevalidationRequest(
                evidence_id=record.evidence_id, kind=record.kind, status=status,
                priority="urgent", requested_action="revalidate", vendor=record.vendor,
                document=record.document, reason=reason,
            ))
        elif record.issued_date is None and record.expires_date is None:
            status: EvidenceFreshnessStatus = "missing_date"
            effective_expiry: date | None = None
            age_days: int | None = None
            days_until_expiry: int | None = None
            reason = f"{record.kind} '{record.evidence_id}' is missing an issue or expiration date."
            if active_policy.block_on_missing_date:
                blocked_reasons.append(reason)
            revalidation_requests.append(
                RevalidationRequest(
                    evidence_id=record.evidence_id,
                    kind=record.kind,
                    status=status,
                    priority="urgent",
                    requested_action="supply_date",
                    vendor=record.vendor,
                    document=record.document,
                    reason=reason,
                )
            )
        else:
            age_days = (ref_date - record.issued_date).days if record.issued_date is not None else None
            policy_expiry = (
                record.issued_date + timedelta(days=min(max_age, (date.max - record.issued_date).days))
                if record.issued_date is not None
                else None
            )
            if policy_expiry is not None and record.expires_date is not None:
                effective_expiry = min(policy_expiry, record.expires_date)
            else:
                effective_expiry = policy_expiry or record.expires_date

            assert effective_expiry is not None
            days_until_expiry = (effective_expiry - ref_date).days

            if days_until_expiry < 0:
                status = "expired"
                reason = (
                    f"{record.kind} '{record.evidence_id}' expired {-days_until_expiry} day(s) "
                    f"ago (effective expiry {effective_expiry.isoformat()})."
                )
                blocked_reasons.append(reason)
                revalidation_requests.append(
                    RevalidationRequest(
                        evidence_id=record.evidence_id,
                        kind=record.kind,
                        status=status,
                        priority="urgent",
                        requested_action="revalidate",
                        vendor=record.vendor,
                        document=record.document,
                        reason=reason,
                    )
                )
            elif days_until_expiry <= active_policy.expiring_soon_window_days:
                status = "expiring_soon"
                reason = (
                    f"{record.kind} '{record.evidence_id}' expires in {days_until_expiry} day(s) "
                    f"(on {effective_expiry.isoformat()})."
                )
                revalidation_requests.append(
                    RevalidationRequest(
                        evidence_id=record.evidence_id,
                        kind=record.kind,
                        status=status,
                        priority="proactive",
                        requested_action="renew_soon",
                        vendor=record.vendor,
                        document=record.document,
                        reason=reason,
                    )
                )
            else:
                status = "fresh"
                reason = (
                    f"{record.kind} '{record.evidence_id}' is fresh "
                    f"({days_until_expiry} day(s) remaining)."
                )

        counts[status] += 1
        items.append(
            EvidenceFreshnessItem(
                evidence_id=record.evidence_id,
                kind=record.kind,
                status=status,
                issued_date=record.issued_date,
                effective_expiry_date=effective_expiry,
                age_days=age_days,
                days_until_expiry=days_until_expiry,
                vendor=record.vendor,
                document=record.document,
                reason=reason,
            )
        )

    return EvidenceFreshnessReport(
        as_of_date=ref_date,
        policy=active_policy,
        items=items,
        counts=counts,
        auto_approval_blocked=bool(blocked_reasons),
        blocked_reasons=blocked_reasons,
        revalidation_requests=revalidation_requests,
    )


def _has_nonempty_citations(output: Mapping[str, Any]) -> tuple[bool, bool]:
    """Check whether an output contains source citations and whether any are malformed."""
    citation_found = False
    malformed = False

    for key in ("documents", "evidence", "citations", "sources"):
        val = output.get(key)
        if isinstance(val, list) and len(val) > 0:
            citation_found = True
            if key == "evidence":
                for ev in val:
                    if isinstance(ev, Mapping) and (
                        not str(ev.get("document") or "").strip()
                        or not str(ev.get("quote") or "").strip()
                    ):
                        malformed = True

    for finding in output.get("findings") or []:
        if not isinstance(finding, Mapping):
            continue
        for ev_key in ("requirement_evidence", "supplier_evidence", "evidence"):
            evs = finding.get(ev_key)
            if isinstance(evs, list) and len(evs) > 0:
                citation_found = True

    for req in output.get("requirements") or output.get("requirement_checks") or []:
        if not isinstance(req, Mapping):
            continue
        for ev_key in ("requirement_evidence", "submittal_evidence", "evidence"):
            evs = req.get(ev_key)
            if isinstance(evs, list) and len(evs) > 0:
                citation_found = True

    for fld in output.get("fields") or []:
        if not isinstance(fld, Mapping):
            continue
        for side in ("spec", "original", "alternate"):
            side_obj = fld.get(side)
            if isinstance(side_obj, Mapping) and side_obj.get("evidence"):
                citation_found = True

    for cand in output.get("candidates") or []:
        if isinstance(cand, Mapping) and str(cand.get("library_ref") or "").strip():
            citation_found = True

    for cost in output.get("costs") or []:
        if isinstance(cost, Mapping) and str(cost.get("source") or "").strip():
            citation_found = True

    return citation_found, malformed


def _requires_human_handoff(output: Mapping[str, Any]) -> bool:
    """Return True if the output contains abstention or unresolved-item signals."""
    answer = str(output.get("answer") or "").lower()
    if answer in {"needs_data", "no_target"}:
        return True
    if output.get("none_supported") is True:
        return True

    for finding in output.get("findings") or []:
        if isinstance(finding, Mapping):
            label = str(finding.get("label") or "").lower()
            if label in {"needs_engineer", "not_stated", "could_not_read"}:
                return True

    for req in output.get("requirements") or output.get("requirement_checks") or []:
        if isinstance(req, Mapping):
            verdict = str(req.get("verdict") or "").lower()
            if verdict in {"missing", "unreadable", "conflicting", "needs_review"}:
                return True

    return False


def audit_specialist_outputs(
    outputs: Sequence[Mapping[str, Any] | BaseModel],
) -> SpecialistAuditSummary:
    """Check structure only; do not verify source truth, approvals or inference quality."""
    if not outputs:
        raise ValueError("Provide at least one observed specialist output.")
    items: list[SpecialistAuditItem] = []
    issue_counts: dict[str, int] = {
        "schema_incomplete": 0,
        "missing_citations": 0,
        "confidence_out_of_bounds": 0,
        "handoff_non_compliant": 0,
    }

    for idx, raw in enumerate(outputs):
        output = _to_plain_dict(raw)
        specialist_name = str(
            output.get("specialist")
            or output.get("tool")
            or output.get("case_id")
            or type(raw).__name__
        )
        issues: list[str] = []
        warnings: list[str] = []
        missing_fields: list[str] = []

        # 1. Structured schema completeness
        if not any(str(output.get(k) or "").strip() for k in ("summary", "headline", "answer")):
            missing_fields.append("summary/headline/answer")
        if "confidence" not in output or output.get("confidence") is None:
            missing_fields.append("confidence")
        if not str(output.get("confidence_basis") or "").strip():
            missing_fields.append("confidence_basis")
        if not isinstance(output.get("needs_human"), list):
            missing_fields.append("needs_human")
        if not isinstance(output.get("limitations"), list):
            missing_fields.append("limitations")

        schema_complete = not missing_fields
        if not schema_complete:
            issue_counts["schema_incomplete"] += 1
            issues.append(f"Incomplete schema; missing: {', '.join(missing_fields)}.")

        # 2. Confidence calibration bounds (0.0 <= confidence <= 1.0)
        conf = output.get("confidence")
        confidence_valid = (
            isinstance(conf, (int, float))
            and not isinstance(conf, bool)
            and math.isfinite(conf)
            and 0.0 <= float(conf) <= 1.0
        )
        if not confidence_valid:
            issue_counts["confidence_out_of_bounds"] += 1
            issues.append(f"Confidence {conf!r} is outside valid bounds [0.0, 1.0].")
        elif float(conf) > 0.0 and output.get("confidence_basis") == "No evidence was evaluated.":
            warnings.append("Positive confidence reported with default 'No evidence was evaluated.' basis.")

        if output.get("decision_confidence") is not None:
            if confidence_valid:
                issue_counts["confidence_out_of_bounds"] += 1
            confidence_valid = False
            issues.append("decision_confidence must remain null without outcome calibration.")

        # 3. Source citation presence
        has_citations, malformed_citations = _has_nonempty_citations(output)
        if not has_citations:
            issue_counts["missing_citations"] += 1
            issues.append("No source citations or supporting evidence found in output.")
        elif malformed_citations:
            warnings.append("One or more evidence citations have empty document or quote fields.")

        # 4. Abstention / human-handoff compliance
        needs_human = output.get("needs_human") if isinstance(output.get("needs_human"), list) else []
        handoff_signals = (
            needs_human
            or output.get("engineer_questions")
            or output.get("vendor_questions")
            or output.get("readable_copy_requests")
        )
        handoff_required = _requires_human_handoff(output)
        handoff_compliant = not (handoff_required and not handoff_signals)
        if not handoff_compliant:
            issue_counts["handoff_non_compliant"] += 1
            issues.append(
                "Output signals abstention or unresolved items without populating needs_human/handoff."
            )

        passed = schema_complete and has_citations and confidence_valid and handoff_compliant
        items.append(
            SpecialistAuditItem(
                index=idx,
                specialist_name=specialist_name,
                passed=passed,
                schema_complete=schema_complete,
                has_citations=has_citations,
                confidence_valid=confidence_valid,
                handoff_compliant=handoff_compliant,
                missing_fields=missing_fields,
                issues=issues,
                warnings=warnings,
            )
        )

    passed_count = sum(1 for item in items if item.passed)
    failed_count = len(items) - passed_count
    return SpecialistAuditSummary(
        total_outputs=len(items),
        passed_count=passed_count,
        failed_count=failed_count,
        overall_passed=(failed_count == 0),
        issue_counts=issue_counts,
        items=items,
    )
