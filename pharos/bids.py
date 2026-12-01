"""Commercial leveling of competing, transcribed bids against one buyer scope."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from statistics import median
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .scope import Currency, Text
from .telemetry import ReviewedOutput, measured

Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
Status = Literal["included", "excluded", "qualified", "alternate"]


class BidEvidence(BaseModel, extra="forbid"):
    document: Text
    page: Annotated[int, Field(ge=1, strict=True)]
    quote: Text


class BidRequirement(BaseModel, extra="forbid"):
    id: Text
    item: Text
    quantity: Quantity
    unit: Text
    evidence: BidEvidence


class BidLine(BaseModel, extra="forbid"):
    id: Text
    status: Status
    quantity: Quantity | None = None
    unit: Text | None = None
    extended_price: Money | None = None
    evidence: BidEvidence


class CommercialBid(BaseModel, extra="forbid"):
    vendor: Text
    currency: Currency
    quoted_subtotal: Money
    subtotal_evidence: BidEvidence
    valid_through: date
    validity_evidence: BidEvidence
    lines: Annotated[list[BidLine], Field(max_length=250)]


class BidLevelRequest(BaseModel, extra="forbid"):
    requirements: Annotated[list[BidRequirement], Field(min_length=1, max_length=250)]
    bids: Annotated[list[CommercialBid], Field(min_length=2, max_length=20)]
    decision_as_of: date
    currency: Currency


class MatrixCell(BaseModel):
    status: Literal["included", "excluded", "qualified", "alternate", "silent"]
    line: BidLine | None = None
    matches_quantity_and_unit: bool = False
    planning_plug: Decimal | None = None
    plug_sources: list[BidEvidence] = Field(default_factory=list)


class BidReview(BaseModel):
    bid: CommercialBid
    rows: dict[str, MatrixCell]
    repriced_subtotal: Decimal | None
    subtotal_difference: Decimal | None
    planning_total: Decimal | None = None
    comparable_subtotal: Decimal | None = None
    holds: list[str]


class LeveledBids(ReviewedOutput):
    requirements: list[BidRequirement]
    reviews: list[BidReview]
    comparable_vendors_by_price: list[str]
    notice: str = "Transcribed bid evidence. Planning plugs require confirmation and cannot qualify a bid for award."


_UNIT = {"ea": "each", "unit": "each", "units": "each", "feet": "ft", "foot": "ft",
         "linear foot": "ft", "lf": "ft", "sq ft": "sf", "square foot": "sf", "lot": "lot",
         "lump sum": "lot", "ls": "lot"}


def _unit(value: str | None) -> str:
    cleaned = re.sub(r"\s+", " ", (value or "").casefold()).strip()
    return _UNIT.get(cleaned, cleaned)


@measured
def level_bids(request: BidLevelRequest) -> LeveledBids:
    """Audit itemized base bids and compare complete, same-basis prices. Plugs are estimates."""
    requirements = {item.id: item for item in request.requirements}
    if len(requirements) != len(request.requirements):
        raise ValueError("Required item IDs must be unique.")
    if len({bid.vendor.casefold() for bid in request.bids}) != len(request.bids):
        raise ValueError("Use a unique vendor label for each bid revision being compared.")

    reviews = []
    peers: dict[str, list[tuple[Money, BidEvidence]]] = {item: [] for item in requirements}
    for bid in request.bids:
        lines = {line.id: line for line in bid.lines}
        if len(lines) != len(bid.lines):
            raise ValueError(f"{bid.vendor} repeats an item ID.")
        included = [line.extended_price for line in bid.lines if line.status == "included"]
        calculated = sum(included, Decimal(0)) if all(price is not None for price in included) else None
        difference = calculated - bid.quoted_subtotal if calculated is not None else None
        holds: list[str] = []
        if difference is None:
            holds.append("Resolve missing extended prices before checking the subtotal.")
        elif difference:
            holds.append("Reconcile the re-added subtotal with the supplier's stated subtotal.")
        if bid.valid_through < request.decision_as_of:
            holds.append("Request refreshed bid validity.")
        if bid.currency != request.currency:
            holds.append(f"Confirm a bid on the requested {request.currency} currency basis.")
        extra = sorted(lines.keys() - requirements.keys())
        if extra:
            holds.append("Confirm non-required quoted items: " + ", ".join(extra))
        clean_terms = not holds

        rows = {}
        for key, item in requirements.items():
            offer = lines.get(key)
            matches = bool(offer and offer.quantity == item.quantity and _unit(offer.unit) == _unit(item.unit))
            cell = MatrixCell(status=offer.status if offer else "silent", line=offer, matches_quantity_and_unit=matches)
            rows[key] = cell
            if not offer or offer.status != "included":
                holds.append(f"{item.item}: {cell.status}, confirm scope and price.")
            elif not matches:
                holds.append(f"{item.item}: resolve the offered quantity and unit.")
            elif offer.extended_price is not None and clean_terms:
                peers[key].append((offer.extended_price, offer.evidence))
        reviews.append(BidReview(bid=bid, rows=rows, repriced_subtotal=calculated,
                                 subtotal_difference=difference, comparable_subtotal=calculated if not holds else None,
                                 holds=holds))

    for review in reviews:
        if (review.subtotal_difference != 0 or review.bid.currency != request.currency
                or review.bid.valid_through < request.decision_as_of):
            continue
        if any(row.status in {"qualified", "alternate"} or (row.status == "included" and not row.matches_quantity_and_unit)
               for row in review.rows.values()):
            continue
        if any(line.id not in requirements for line in review.bid.lines):
            continue
        missing = [key for key, row in review.rows.items() if row.status in {"excluded", "silent"}]
        if not missing or any(len(peers[key]) < 2 for key in missing):
            continue
        for key in missing:
            row = review.rows[key]
            row.planning_plug = median(value for value, _ in peers[key])
            row.plug_sources = [evidence for _, evidence in peers[key]]
        review.planning_total = review.bid.quoted_subtotal + sum(review.rows[key].planning_plug for key in missing)

    comparable = sorted((r for r in reviews if r.comparable_subtotal is not None),
                        key=lambda r: (r.comparable_subtotal, r.bid.vendor.casefold()))
    clean = sum(not review.holds for review in reviews)
    needs_human = [f"{review.bid.vendor}: {hold}" for review in reviews for hold in review.holds]
    return LeveledBids(
        requirements=request.requirements, reviews=reviews,
        comparable_vendors_by_price=[r.bid.vendor for r in comparable],
        confidence=round(clean / len(reviews), 3),
        confidence_basis=(
            f"{clean}/{len(reviews)} bids reconcile arithmetic, currency, validity and required scope without a hold; "
            "the price comparison applies only to the comparable subset."
        ),
        needs_human=needs_human,
        limitations=[
            "Prices are transcribed evidence, not offers; taxes, freight, escalation and payment terms are not normalized.",
            "Planning plugs are medians of at least two clean peer prices and cannot qualify a bid for award.",
            "No technical compliance, delivery date or vendor pre-qualification is assessed here.",
        ],
    )
