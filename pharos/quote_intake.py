"""Read explicitly labeled expedite terms from vendor text, with exact citations."""
from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from .telemetry import ReviewedOutput, RunMeta, measured

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\r\n]+$")]
LineId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
QuoteText = Annotated[str, StringConstraints(min_length=1, max_length=20000)]
KEYS = {
    "on-site readiness": "readiness",
    "onsite readiness": "readiness",
    "expedite premium": "premium",
    "valid through": "validity",
    "conditions": "conditions",
    "subject to": "conditions",
}
REQUIRED_TERMS = 4  # readiness, premium, validity, conditions
WEEKS = re.compile(r"(?:project )?weeks? ([0-9]{1,5})(?:\s*(?:[-–]|to)\s*([0-9]{1,5}))?", re.I)
PRICE = re.compile(r"([A-Z]{3}) (0|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})(?:\.([0-9]{2}))?")


class ExpediteIntake(BaseModel, extra="forbid"):
    text: QuoteText
    source: SourceName
    line_id: LineId


class ExpediteImport(ExpediteIntake):
    expected_version: Annotated[int, Field(ge=1, strict=True)]
    decision_as_of: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    reviewed_full_quote: Literal[True]


class QuoteCitation(BaseModel):
    document: str
    sha256: str
    line: int
    quote: str

    def label(self) -> str:
        return f"{self.document}, line {self.line}: {self.quote}"


class QuotePreview(ReviewedOutput):
    status: Literal["ready_for_review", "needs_data"]
    citations: dict[str, QuoteCitation]
    issues: dict[str, str]
    option: dict | None


@measured
def preview_expedite(request: ExpediteIntake) -> QuotePreview:
    """Build a draft for a reviewed PO line. Unrecognized, ambiguous or repeated terms stay on hold."""
    digest = hashlib.sha256(request.text.encode()).hexdigest()
    citations: dict[str, QuoteCitation] = {}
    values: dict[str, str] = {}
    issues: dict[str, str] = {}
    for number, raw in enumerate(request.text.splitlines(), 1):
        label, colon, value = raw.strip().partition(":")
        key = KEYS.get(label.casefold())
        if not colon or key is None:
            continue
        if key in citations:
            issues[key] = "Multiple lines state this term. Confirm one current value."
            continue
        citations[key] = QuoteCitation(document=request.source, sha256=digest, line=number, quote=raw)
        values[key] = value.strip()

    weeks = WEEKS.fullmatch(values.get("readiness", ""))
    price = PRICE.fullmatch(values.get("premium", ""))
    validity = values.get("validity", "")
    conditions = values.get("conditions", "")
    low = int(weeks[1]) if weeks else 0
    high = int(weeks[2]) if weeks and weeks[2] else low
    if not weeks or high < low:
        issues.setdefault("readiness", "State on-site readiness in project weeks, such as Week 77 or Weeks 77–79.")
    if not price:
        issues.setdefault("premium", "State the incremental premium with a currency code, such as USD 5,000.00.")
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", validity):
            raise ValueError
        date.fromisoformat(validity)
    except ValueError:
        issues.setdefault("validity", "State the quote expiry as a calendar date in YYYY-MM-DD format.")
    if not conditions or len(conditions) > 500:
        issues.setdefault("conditions", "State the conditions in one line, or state None explicitly.")

    option = None
    if not issues and price:
        amount = Decimal(price[2].replace(",", "") + "." + (price[3] or "00"))
        key = hashlib.sha256(f"{request.line_id}\0{digest}".encode()).hexdigest()[:20]
        option = {
            "id": f"intake-{key}", "type": "expedite", "line": request.line_id,
            "description": f"Expedite {request.line_id} · {request.source}",
            "new_week": low, "new_week_conservative": high, "source": citations["readiness"].label(),
            "premium": {"amount": float(amount), "currency": price[1], "source": citations["premium"].label()},
            "valid_until": validity, "validity_source": citations["validity"].label(),
            "conditions": [] if conditions.casefold() == "none" else [
                {"description": conditions, "source": citations["conditions"].label()}],
            "intake_evidence": {key: citation.model_dump() for key, citation in citations.items()},
        }
    return QuotePreview(
        status="ready_for_review" if option else "needs_data",
        citations=citations, issues=issues, option=option,
        confidence=round((REQUIRED_TERMS - len(issues)) / REQUIRED_TERMS, 3),
        confidence_basis=(
            f"{REQUIRED_TERMS - len(issues)}/{REQUIRED_TERMS} required quote terms were captured on one cited line each; "
            "unrecognized or repeated terms stay on hold."
        ),
        needs_human=list(dict.fromkeys(issues.values())),
        limitations=[
            "Only the four labelled terms are read; totals, taxes, freight and technical scope are not checked.",
            "A ready draft is not an accepted quote until the buyer imports it against the current case version.",
        ],
    )
