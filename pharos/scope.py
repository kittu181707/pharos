"""Level one recovery offer against the buyer's required scope."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, StringConstraints

from .telemetry import ToolOutput, measured


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Currency = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")]


class ScopePrice(BaseModel, extra="forbid"):
    amount: Annotated[float, Field(strict=True, allow_inf_nan=False)]
    currency: Currency
    source: Text


class RequiredScope(BaseModel, extra="forbid"):
    id: Text
    item: Text
    source: Text


class ScopeAdder(BaseModel, extra="forbid"):
    price: ScopePrice
    ready_by_quoted_date: StrictBool = False


class OfferedScope(BaseModel, extra="forbid"):
    id: Text
    status: Literal["included", "excluded", "qualified"]
    source: Text
    add_on: ScopeAdder | None = None


class ScopeFinding(BaseModel):
    requirement: RequiredScope
    offer: OfferedScope | None = None
    status: Literal["included", "priced_add_on", "excluded", "qualified", "silent"]
    issue: str | None = None


class LeveledScope(ToolOutput):
    base_price: ScopePrice | None
    incremental_cost: float | None = None
    currency: str | None = None
    price_sources: list[str] = Field(default_factory=list)
    findings: list[ScopeFinding]
    unmatched_offers: list[OfferedScope] = Field(default_factory=list, description="Supplier scope rows whose IDs do not match the buyer list; they require review and are not priced.")
    coverage: float = Field(ge=0, le=1, description="Fraction of required scope included or closed by a sourced, on-time add-on.")
    confidence: float = Field(ge=0, le=1, description="Scope coverage when the base premium is documented, otherwise zero.")
    confidence_basis: str = "Scope coverage when the base premium is documented; not a probability of supplier performance."
    needs_human: bool
    issues: list[str]
    limitations: list[str] = Field(default_factory=list)


class ScopeRequest(BaseModel):
    requirements: Annotated[list[RequiredScope], Field(min_length=1)]
    offers: list[OfferedScope] = Field(default_factory=list)
    base_price: ScopePrice | None = None


def unmatched_scope_issue(offer: OfferedScope) -> str:
    question = {
        "included": "confirm whether this extra scope is included in the base price and belongs in the buyer comparison.",
        "qualified": "resolve the supplier qualification and any effect on required scope or price.",
        "excluded": "confirm whether the exclusion affects required scope or creates additional charges.",
    }[offer.status]
    return f"Unmatched supplier scope {offer.id!r} ({offer.status}): {question}"


@measured
def level_recovery_quote(
    requirements: Annotated[list[RequiredScope], Field(min_length=1)],
    offers: list[OfferedScope],
    base_price: ScopePrice | None = None,
) -> LeveledScope:
    """Compare a structured incremental quote to sourced buyer requirements.

    Close an explicit exclusion only with a separately cited, nonnegative
    same-currency adder whose readiness is confirmed in the supplied terms.
    A qualified, silent or unmatched line requires confirmation, even if priced.
    """
    by_id = {item.id: item for item in offers}
    if not requirements or len({item.id for item in requirements}) != len(requirements):
        raise ValueError("Supply at least one required scope item with unique IDs.")
    if len(by_id) != len(offers):
        raise ValueError("Each scope item may be stated only once per quote.")
    findings = []
    prices = [base_price] if base_price else []
    for requirement in requirements:
        offer = by_id.get(requirement.id)
        if offer is None:
            finding = ScopeFinding(requirement=requirement, status="silent", issue="Ask whether the price includes this item.")
        else:
            finding = ScopeFinding(requirement=requirement, offer=offer, status=offer.status)
            if offer.status == "qualified":
                finding.issue = "Ask the supplier to resolve the qualification in writing."
            elif offer.status == "excluded":
                adder = offer.add_on
                if adder and base_price and adder.ready_by_quoted_date and adder.price.amount >= 0 and adder.price.currency == base_price.currency:
                    finding.status = "priced_add_on"
                    prices.append(adder.price)
                else:
                    finding.issue = "Request a sourced add-on in the quote currency and confirm readiness by the quoted date."
        findings.append(finding)
    issues = [f"{row.requirement.item}: {row.issue}" for row in findings if row.issue]
    required_ids = {item.id for item in requirements}
    unmatched = [offer for offer in offers if offer.id not in required_ids]
    for offer in unmatched:
        issues.append(unmatched_scope_issue(offer))
    if not base_price:
        issues.append("Request the documented base premium.")
    total = None
    if not issues:
        total = float(sum(Decimal(str(price.amount)) for price in prices))
        if total in (float("inf"), float("-inf")):
            raise ValueError("Leveled quote total is out of range.")
    coverage = sum(row.issue is None for row in findings) / len(findings)
    return LeveledScope(
        base_price=base_price, incremental_cost=total, currency=base_price.currency if base_price else None,
        price_sources=list(dict.fromkeys(price.source for price in prices)), findings=findings, unmatched_offers=unmatched,
        coverage=coverage, confidence=coverage if base_price else 0, needs_human=bool(issues), issues=issues,
        limitations=[
            "Compares one quote's stated scope; it does not verify the quote, the supplier or technical compliance.",
            "An exclusion is closed only by a separately cited, same-currency add-on confirmed ready by the quoted date.",
            "Delivery dates, taxes, freight and payment terms are not normalized unless they appear as required scope.",
        ],
    )
