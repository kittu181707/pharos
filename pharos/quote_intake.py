"""Read explicitly labeled expedite terms from vendor text, with exact citations."""
from __future__ import annotations

import hashlib
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, ClassVar, Iterable, Literal, Mapping

from pydantic import BaseModel, Field, StringConstraints

from .telemetry import ReviewedOutput, measured

SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200, pattern=r"^[^\r\n]+$")]
LineId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
QuoteText = Annotated[str, StringConstraints(min_length=1, max_length=20000)]
KEYS = {
    "on-site readiness": "readiness",
    "onsite readiness": "readiness",
    "committed on-site delivery": "readiness",
    "committed onsite delivery": "readiness",
    "expedite premium": "premium",
    "incremental expedite price": "premium",
    "valid through": "validity",
    "offer valid through": "validity",
    "offer expires on": "validity",
    "conditions": "conditions",
    "subject to": "conditions",
}
REQUIRED_TERMS = 4  # readiness, premium, validity, conditions
WEEKS = re.compile(r"(?:project )?weeks? ([0-9]{1,5})(?:\s*(?:[-–]|to)\s*([0-9]{1,5}))?", re.I)
PRICE = re.compile(r"([A-Z]{3}) (0|[1-9][0-9]{0,11}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3})(?:\.([0-9]{2}))?")


_HISTORICAL = re.compile(r"^(?:>+|[-– ]*\s*(?:begin forwarded message|forwarded from|forwarded message|original message)\b|on .{1,200} wrote:\s*$)", re.I)
_QUALIFIER = re.compile(
    r"\b(?:subject to|conditional on|(?:is|are|remains?) estimated|(?:not|non)[ -]binding|not (?:included|committed|confirmed)|"
    r"freight collect|ex works|exclude[ds]?|exclusions?|additional (?:charges?|fees?|costs?)|(?:plus|before) (?:tax|freight))\b",
    re.I,
)


class ExpediteIntake(BaseModel, extra="forbid"):
    text: QuoteText
    source: SourceName
    line_id: LineId
    decision_as_of: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")] | None = Field(
        default=None, description="Optional decision date (YYYY-MM-DD). A quote whose validity ended before it is held.")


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
    expired_days: int | None = Field(default=None, description="Days the quote had expired by decision_as_of; null if not expired or no date given.")
    review_owner: ClassVar[str] = "buyer_procurement"



class CitedQuoteCost(BaseModel):
    amount: float
    currency: str
    quote_id: str
    document: str
    page: int
    verbatim: str
    source: str

    def to_quote_price(self) -> dict[str, Any]:
        return {
            "amount": self.amount,
            "currency": self.currency,
            "source": self.source,
            "quote_id": self.quote_id,
            "document": self.document,
            "page": self.page,
            "verbatim": self.verbatim,
        }


_INCREMENTAL_QUOTE_LINE = re.compile(
    r"^\s*Quote\s+(?:#)?(?P<quote_id>[A-Za-z0-9][A-Za-z0-9_-]{0,40})\s*[:\-–]\s*"
    r"(?P<currency>[A-Z]{3})\s+"
    r"(?P<amount>[1-9][0-9]{0,2}(?:,[0-9]{3}){1,3}|[1-9][0-9]{0,11}|0)(?:\.(?P<cents>[0-9]{2}))?"
    r"\s+incremental\s+(?:premium|cost|price|charge)\b.*$",
    re.I,
)
_INCREMENTAL_KEYWORD = re.compile(r"\bincremental\s+(?:premium|cost|price|charge)\b", re.I)


def extract_cited_incremental_cost(
    text: str,
    *,
    document: str = "quote",
    page: int = 1,
) -> list[CitedQuoteCost]:
    """Extract explicitly cited supplier quote incremental costs without inferring currency or amount."""
    results: list[CitedQuoteCost] = []
    historical = False
    for raw in text.splitlines():
        cleaned = raw.strip()
        if not cleaned:
            continue
        if _HISTORICAL.search(cleaned):
            historical = True
            continue
        if historical:
            continue
        if not _INCREMENTAL_KEYWORD.search(cleaned):
            continue
        match = _INCREMENTAL_QUOTE_LINE.match(cleaned)
        if not match:
            continue
        currency = match.group("currency")
        # Require explicit uppercase 3-letter ISO currency code in the source text.
        if not currency or not currency.isupper() or len(currency) != 3:
            continue
        cents = match.group("cents") or "00"
        amount_dec = Decimal(match.group("amount").replace(",", "") + "." + cents)
        if amount_dec < 0:
            continue
        quote_id = match.group("quote_id")
        source = f"Quote {quote_id}, {document} p{page}: {cleaned}"
        results.append(
            CitedQuoteCost(
                amount=float(amount_dec),
                currency=currency,
                quote_id=quote_id,
                document=document,
                page=page,
                verbatim=cleaned,
                source=source,
            )
        )
    return results


def extract_substitution_quote_cost(docs: Mapping[str, Any] | Iterable[Any]) -> CitedQuoteCost | None:
    """Scan parsed documents for a single unambiguous cited incremental quote cost."""
    doc_list = list(docs.values()) if isinstance(docs, Mapping) else list(docs)
    found: list[CitedQuoteCost] = []
    for doc in doc_list:
        doc_name = getattr(doc, "name", None) or getattr(doc, "document", None) or "quote"
        pages = getattr(doc, "pages", None)
        if pages:
            for p in pages:
                page_num = getattr(p, "page", 1)
                page_text = getattr(p, "text", "") or ""
                found.extend(extract_cited_incremental_cost(page_text, document=doc_name, page=page_num))
        else:
            raw_text = getattr(doc, "text", None)
            if isinstance(raw_text, str):
                found.extend(extract_cited_incremental_cost(raw_text, document=doc_name, page=1))
    if not found:
        return None
    distinct = {(item.amount, item.currency) for item in found}
    if len(distinct) > 1:
        # Conflicting quote amounts or currencies must not be silently resolved.
        return None
    return found[0]


@measured
def preview_expedite(request: ExpediteIntake) -> QuotePreview:
    """Build a draft for a reviewed PO line. Unrecognized, ambiguous or repeated terms stay on hold."""
    digest = hashlib.sha256(request.text.encode()).hexdigest()
    citations: dict[str, QuoteCitation] = {}
    values: dict[str, str] = {}
    issues: dict[str, str] = {}
    historical = False
    for number, raw in enumerate(request.text.splitlines(), 1):
        cleaned = raw.strip()
        if _HISTORICAL.search(cleaned):
            historical = True
        label, colon, value = cleaned.partition(":")
        if not colon and cleaned.startswith("|") and cleaned.endswith("|"):
            columns = cleaned.strip("|").split("|")
            if len(columns) == 2:
                label, value = columns
                colon = ":"
        key = KEYS.get(label.strip().casefold())
        if not colon or key is None:
            if _QUALIFIER.search(cleaned):
                issues.setdefault("conditions", f"Potential unabsorbed qualification on source line {number}. Confirm complete current conditions.")
            continue
        if historical:
            issues.setdefault(key, "A quoted or forwarded block contains this term. Confirm the current offer in a separate clean excerpt.")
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
    expired_days = None
    low = int(weeks[1]) if weeks else 0
    high = int(weeks[2]) if weeks and weeks[2] else low
    if not weeks or high < low:
        issues.setdefault("readiness", "State on-site readiness in project weeks, such as Week 77 or Weeks 77–79.")
    if not price:
        issues.setdefault("premium", "State the incremental premium with a currency code, such as USD 5,000.00.")
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", validity):
            raise ValueError
        valid_through = date.fromisoformat(validity)
        as_of = date.fromisoformat(request.decision_as_of) if request.decision_as_of else None
        if as_of is not None and valid_through < as_of:
            expired_days = (as_of - valid_through).days
            issues["validity"] = (
                f"Quote expired: valid through {validity} (source line {citations['validity'].line if 'validity' in citations else '?'}"
                f"), {expired_days} day(s) before the decision date {request.decision_as_of}. "
                "Ask the supplier to re-quote before building a recovery plan on it.")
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
        citations=citations, issues=issues, option=option, expired_days=expired_days,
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
