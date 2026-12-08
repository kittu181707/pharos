"""One confidence-and-handoff envelope shared by every specialist result.

Every tool result exposes, at top level: ``confidence`` (0..1, or null with ``confidence_basis``) and
``review``. ``review`` is derived at serialization time from the result's own fields (status, open
items, confidence, abstentions), so it cannot drift from the content it describes. It never invents
evidence: when a tool abstains, holds, has missing, conflicting or unreadable evidence, or its
confidence is below ``REVIEW_CONFIDENCE_THRESHOLD``, ``review.required`` is true.
"""
from __future__ import annotations

from typing import Any, ClassVar, Optional

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

REVIEW_CONFIDENCE_THRESHOLD = 0.7
HIGH_CONFIDENCE = 0.9
CONFIDENCE_CAP_UNSETTLED = 0.89  # highest score a result may report while a hard trigger is open

# Trigger codes. HARD triggers describe an outcome the tool could not settle by itself; a result
# carrying one must never also report confidence >= 0.9.
HARD_TRIGGERS = frozenset({
    "abstained", "hold", "missing_evidence", "conflicting_evidence", "unreadable_evidence",
    "unsourced_input", "unavailable", "error",
})

_STATUS_TRIGGER = {
    "error": "error", "checksum_error": "error", "unsupported_or_invalid": "error",
    "unsupported_category": "error", "invalid_snapshot": "error", "unsupported_jurisdiction": "error",
    "not_configured": "unavailable", "unavailable": "unavailable", "unavailable_offline": "unavailable",
    "source_unavailable": "unavailable",
    "needs_data": "missing_evidence", "needs_dates": "missing_evidence",
    "needs_approval_date": "missing_evidence", "needs_order_date": "missing_evidence",
    "needs_as_of": "missing_evidence", "insufficient_comparable_history": "missing_evidence",
    "insufficient_market_reference": "missing_evidence", "insufficient_data": "missing_evidence",
    "incomplete": "missing_evidence", "unlinked": "missing_evidence",
    "none_found": "abstained", "no_award_until_resolved": "hold", "commercial_hold": "hold",
    "technical_hold": "hold", "schedule_hold": "hold", "hold": "hold",
    "conflict": "conflicting_evidence", "conflicting": "conflicting_evidence",
    "needs_human": "hold", "needs_review": "hold", "review_required": "open_items",
    "possible_duplicate_observations": "conflicting_evidence",
    "conditional_on_open_items": "hold", "conditional": "hold", "only_if": "hold",
    "imported_for_review": "open_items", "market_range_for_review": "open_items",
    "estimate_without_interval": "open_items", "ready_for_review": "open_items",
}

_TARGET_STATUS_FIELDS = ("status", "recovery_target_status", "schedule_answer", "answer", "overall_status")


class Review(BaseModel):
    """Whether a person must look at this result before it is relied on."""

    required: bool = Field(description="True when the tool abstains, holds, has missing, conflicting or unreadable evidence, "
                                       "relies on unsourced inputs, reports an error, or its confidence is below the threshold.")
    reason: str = Field(description="Why a person must decide, or why no handoff is open.")
    owner: str = Field(description="Role that resolves the open items (static routing role for the tool).")
    next_call: Optional[dict[str, str]] = Field(
        default=None, description="Existing next step reported by the tool, when it names one.")
    triggers: list[str] = Field(default_factory=list, description="Machine-readable reasons review is required.")
    confidence_threshold: float = REVIEW_CONFIDENCE_THRESHOLD


def _items(value: Any) -> list[str]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [_items_one(v) for v in value if v]
    return [str(value)] if value else []


def _items_one(value: Any) -> str:
    if isinstance(value, dict):
        return "; ".join(f"{k}: {v}" for k, v in value.items())
    return str(value)


def _text(items: list[str], n: int = 2) -> str:
    shown = "; ".join(" ".join(i.split())[:160] for i in items[:n])
    return shown + (f" (+{len(items) - n} more)" if len(items) > n else "")


def derive_review(obj: Any, *, owner: str = "buyer") -> Review:
    """Derive the handoff from a result's own fields. ``obj`` is a model or a plain mapping."""
    get = (lambda n: obj.get(n)) if isinstance(obj, dict) else (lambda n: getattr(obj, n, None))
    triggers: dict[str, str] = {}

    def add(code: str, reason: str) -> None:
        triggers.setdefault(code, reason)

    for field in _TARGET_STATUS_FIELDS:
        value = get(field)
        if isinstance(value, str) and value in _STATUS_TRIGGER:
            add(_STATUS_TRIGGER[value], f"{field} is {value}.")
    hook = getattr(obj, "review_signals", None)
    if callable(hook):
        for code, reason in hook():
            add(code, reason)

    handoff = get("needs_human")
    if handoff is True or (isinstance(handoff, list) and handoff):
        detail = get("human_handoff_reason") or _text(_items(get("issues"))) or (
            _text(_items(handoff)) if isinstance(handoff, list) else "")
        add("open_items", detail or "The tool flagged items a person must resolve.")
    elif isinstance(get("human_handoff_reason"), str) and get("human_handoff_reason") and get("status") != "ok":
        add("open_items", get("human_handoff_reason"))

    confidence = get("confidence")
    if confidence is None:
        if not get("confidence_basis") and not get("decision_confidence_basis"):
            add("low_confidence", "No confidence score and no stated basis.")
    elif confidence < REVIEW_CONFIDENCE_THRESHOLD:
        add("low_confidence", f"Confidence {confidence:g} is below the {REVIEW_CONFIDENCE_THRESHOLD:g} review threshold.")

    nxt = get("next_call")
    required = bool(triggers)
    if required:
        order = [c for c in ("error", "unavailable", "missing_evidence", "conflicting_evidence", "unreadable_evidence",
                             "unsourced_input", "abstained", "hold") if c in triggers]
        order += [c for c in triggers if c not in order]
        reason = triggers[order[0]]
        if len(order) > 1:
            reason += " Also: " + "; ".join(triggers[c] for c in order[1:3])
    else:
        reason = ("No hold, abstention or open evidence item"
                  + (f"; confidence {confidence:g} meets the {REVIEW_CONFIDENCE_THRESHOLD:g} threshold." if confidence is not None
                     else "; confidence is not scored for this calculation."))
    return Review(required=required, reason=reason[:600], owner=owner,
                  next_call=nxt if required and isinstance(nxt, dict) else None, triggers=sorted(triggers))


def capped_confidence(confidence: Any, review: Review) -> float | None:
    """The reported score when a hard trigger is open and the tool's own score is >= HIGH_CONFIDENCE, else None."""
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
        return None
    if confidence >= HIGH_CONFIDENCE and HARD_TRIGGERS.intersection(review.triggers):
        return CONFIDENCE_CAP_UNSETTLED
    return None


def _capped_basis(basis: str, review: Review) -> str:
    if "Capped at" in (basis or ""):
        return basis
    open_codes = ", ".join(sorted(HARD_TRIGGERS.intersection(review.triggers)))
    return f"{basis} Capped at {CONFIDENCE_CAP_UNSETTLED} because the result is not settled ({open_codes})."


def error_review(code: str, action: str) -> dict[str, Any]:
    """Handoff for a tool call that returned an error instead of a result."""
    return Review(required=True, reason=f"The call failed with {code}; nothing was decided. {action}",
                  owner="caller", triggers=["error"]).model_dump()


def _require_envelope(schema: dict[str, Any]) -> None:
    required = schema.setdefault("required", [])
    if "review" not in required:
        required.append("review")


class ReviewEnvelope(BaseModel):
    """Adds ``review`` to a result model; recomputed on every serialization."""

    model_config = ConfigDict(json_schema_extra=_require_envelope)
    review_owner: ClassVar[str] = "buyer"
    review: Optional[Review] = Field(
        default=None,
        description="Handoff derived from this result: required is true whenever a person must decide before reliance.")

    def review_signals(self) -> list[tuple[str, str]]:  # overridden by results with extra abstention logic
        return []

    @model_validator(mode="after")
    def _fill_review(self):
        review = derive_review(self, owner=self.review_owner)
        capped = capped_confidence(getattr(self, "confidence", None), review)
        if capped is not None:
            self.confidence = capped
            if hasattr(self, "confidence_basis"):
                self.confidence_basis = _capped_basis(self.confidence_basis, review)
        # The block is recomputed on every serialization; keeping no stored copy means a model rebuilt from a
        # saved record compares equal to the original even if open items changed after construction.
        self.review = None
        return self

    @model_serializer(mode="wrap")
    def _serialize(self, handler):
        data = handler(self)
        if isinstance(data, dict):
            review = derive_review(self, owner=self.review_owner)
            data["review"] = review.model_dump()
            capped = capped_confidence(data.get("confidence"), review)
            if capped is not None:
                data["confidence"] = capped
                if isinstance(data.get("confidence_basis"), str):
                    data["confidence_basis"] = _capped_basis(data["confidence_basis"], review)
        return data
