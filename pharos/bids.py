"""Commercial leveling of competing, transcribed bids against one buyer scope."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from statistics import median
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, Field, model_serializer, model_validator

from .scope import Currency, ExtractedCommercialTerms, Text, _parse_date_flexible
from .review import CONFIDENCE_CAP_UNSETTLED
from .telemetry import ReviewedOutput, measured

Money = Annotated[Decimal, Field(ge=0, max_digits=16, decimal_places=2)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=4)]
Status = Literal["included", "excluded", "qualified", "alternate"]


class BidEvidence(BaseModel, extra="forbid"):
    document: Text
    page: Annotated[int, Field(ge=1, strict=True)]
    quote: Text
    line: Annotated[int, Field(ge=1, strict=True)] | None = None

    @model_serializer(mode="wrap")
    def _omit_unset_line(self, handler):
        data = handler(self)  # keep the legacy three-key shape unless a line is cited
        if data.get("line") is None:
            data.pop("line", None)
        return data


class BidRequirement(BaseModel, extra="forbid"):
    id: Text
    item: Text
    quantity: Quantity
    unit: Text
    evidence: BidEvidence


class SourcedCost(BaseModel, extra="forbid"):
    amount: Money
    evidence: BidEvidence


class VolumeThreshold(BaseModel, extra="forbid"):
    minimum_quantity: Quantity
    unit_price: Money | None = None
    percentage_discount: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)] | None = None
    evidence: BidEvidence

    @model_validator(mode="after")
    def require_one_discount_method(self):
        if (self.unit_price is None) == (self.percentage_discount is None):
            raise ValueError("Specify exactly one tier price or percentage discount.")
        return self


class VolumeDiscount(BaseModel, extra="forbid"):
    basis: Literal["all_units_in_this_line"]
    unit: Text
    evidence: BidEvidence
    thresholds: list[VolumeThreshold] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def require_unique_ascending_thresholds(self):
        quantities = [tier.minimum_quantity for tier in self.thresholds]
        if quantities != sorted(set(quantities)):
            raise ValueError("Volume thresholds must be strictly increasing and must not repeat.")
        return self


class BidLine(BaseModel, extra="forbid"):
    id: Text
    status: Status
    quantity: Quantity | None = None
    unit: Text | None = None
    extended_price: Money | None = None
    unit_price: Money | None = None
    evidence: BidEvidence
    fixed_charge: SourcedCost | None = None
    volume_discount: VolumeDiscount | None = None


class ScopeBasis(BaseModel, extra="forbid"):
    tax: Literal["included", "excluded", "not_applicable"]
    freight: Literal["included", "excluded", "not_applicable"]
    duties: Literal["included", "excluded", "not_applicable"]


class PaymentMilestone(BaseModel, extra="forbid"):
    """A payment milestone in one of two complete shapes.

    Dated, evidenced shape (used by ``CommercialTerms.payments`` and level_bids):
    ``due_date``, ``percent``, ``evidence``. Cash-flow planning shape (used by
    ``BidCashFlowInput``): ``label``, ``percentage``, ``month_offset``.
    """

    due_date: date | None = None
    percent: Annotated[Decimal, Field(gt=0, le=100, max_digits=7, decimal_places=4)] | None = None
    evidence: BidEvidence | None = None
    label: Text | None = None
    percentage: Annotated[float, Field(gt=0, le=100)] | None = None
    month_offset: Annotated[float, Field(ge=0)] | None = None

    @model_validator(mode="after")
    def require_one_complete_shape(self):
        dated = (self.due_date, self.percent, self.evidence)
        planning = (self.label, self.percentage, self.month_offset)
        if all(v is not None for v in dated) and all(v is None for v in planning):
            return self
        if all(v is not None for v in planning) and all(v is None for v in dated):
            return self
        raise ValueError("Supply either due_date, percent and evidence, or label, percentage and month_offset.")


class WarrantyTerm(BaseModel, extra="forbid"):
    months: Annotated[int, Field(ge=0, le=600, strict=True)]
    coverage_start: Text
    stated_exclusions: list[Text] = Field(max_length=40)
    evidence: BidEvidence


class LifecycleTerms(BaseModel, extra="forbid"):
    annual_energy: SourcedCost
    annual_maintenance: SourcedCost
    annual_other_operation: SourcedCost
    end_of_life: SourcedCost
    usage_basis: Text


class LifecyclePlanningTotal(BaseModel):
    horizon_years: int
    cost: Decimal
    currency: Currency
    usage_basis: Text
    notice: str = "Undiscounted nominal planning scenario, not an executable offer or an award score."


class CommercialTerms(BaseModel, extra="forbid"):
    basis: ScopeBasis
    basis_evidence: BidEvidence
    pricing: Literal["firm", "conditional", "unknown"]
    pricing_evidence: BidEvidence
    exclusions: list[BidEvidence] = Field(default_factory=list, max_length=40)
    payments: list[PaymentMilestone] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def require_dated_payments(self):
        if any(m.due_date is None for m in self.payments):
            raise ValueError("Commercial payment milestones need due_date, percent and evidence.")
        return self
    warranty: WarrantyTerm | None = None
    lifecycle: LifecycleTerms | None = None


class ExchangeObservation(BaseModel, extra="forbid"):
    from_currency: Currency
    to_currency: Currency
    units_per_source_unit: Annotated[Decimal, Field(gt=0, max_digits=20, decimal_places=10)]
    observed_on: date
    source: Text


class ConvertedPlanningSubtotal(BaseModel):
    amount: Decimal
    currency: Currency
    observation: ExchangeObservation
    notice: str = "Planning conversion of the transcribed subtotal, not an offer or award basis."


class DatedPayment(BaseModel):
    due_date: date
    subtotal_share: Decimal
    currency: Currency
    evidence: BidEvidence


class CommercialBid(BaseModel, extra="forbid"):
    vendor: Text
    currency: Currency
    quoted_subtotal: Money
    subtotal_evidence: BidEvidence
    valid_through: date
    validity_evidence: BidEvidence
    lines: Annotated[list[BidLine], Field(max_length=250)]
    terms: CommercialTerms | None = None
    clauses: list[BidEvidence] = Field(default_factory=list, max_length=200)  # extra quoted bid text to scan


_PRICE_QUALIFIER = re.compile(
    r"\bsubject to (?:change|prior sale|(?:final )?(?:factory |supplier |management |credit )?approval)\b"
    r"|\b(?:price|pricing|rate|discount|commissioning charge) (?:is )?(?:conditional on|contingent on)\b"
    r"|\b(?:discount|price|pricing|rate) (?:applies |valid )?only if\b"
    r"|\b(?:package[- ]award|pricing assumes|valid only if)\b"
    r"|\bsubject to (?:the )?award of\b"
    r"|\bif (?:all |both )?(?:equipment )?(?:packages|lots|lines) (?:are )?(?:awarded|ordered|purchased) together\b"
    r"|\bbudgetary (?:price|pricing|estimate|quote) only\b"
    r"|\b(?:for )?budgetary (?:purposes|use) only\b",
    re.IGNORECASE,
)


def _pricing_qualifications(bid: CommercialBid) -> list[BidEvidence]:
    """Flag literal pricing qualifiers in supplied excerpts, not unprovided document text."""
    evidence = _evidence_pool(bid)
    for line in bid.lines:
        if line.status != "included":
            continue
        if line.volume_discount:
            evidence.append(line.volume_discount.evidence)
            evidence.extend(tier.evidence for tier in line.volume_discount.thresholds)
    observed = {}
    for source in evidence:
        if (any(_PRICE_QUALIFIER.search(clause.quote) or _FACTORY_SLOT.search(clause.quote)
                for clause in _clause_evidence(source))
                or _PRICE_QUALIFIER.search(" ".join(source.quote.split()))):
            observed.setdefault((source.document, source.page, source.line, source.quote), source)
    return list(observed.values())


class PlanningDiscount(BaseModel, extra="forbid"):
    annual_rate: Annotated[Decimal, Field(ge=0, lt=1, max_digits=7, decimal_places=6)]
    evidence: BidEvidence


class DiscountedPlanningTotal(BaseModel):
    amount: Decimal
    currency: Currency
    decision_date: date
    assumption: PlanningDiscount
    quoted_subtotal_present_value: Decimal
    operating_cost_present_value: Decimal | None = None
    end_of_life_present_value: Decimal | None = None
    sources: list[BidEvidence]
    notice: str = "Present value under buyer-supplied assumptions; not a binding offer, savings guarantee or award score."


class BuyerAllowance(BaseModel, extra="forbid"):
    """Buyer-provided allowance used to plug a gap; always cited to a buyer document."""

    item_id: Text
    amount: Money
    evidence: BidEvidence


RiskTermCategory = Literal["liability_cap", "consequential_damages", "ld_change", "payment_condition",
                           "buyer_terms_override", "warranty_reduction"]


class AcceptedTerm(BaseModel, extra="forbid"):
    """A named person's acceptance of one risk-changing commercial term; without it the term blocks automatic award."""

    vendor: Text
    category: RiskTermCategory
    accepted_by: Text
    evidence: BidEvidence | None = None


class AlternateDecision(BaseModel, extra="forbid"):
    """Buyer decision on a bid line quoted with status "alternate" (an add or deduct alternate).

    Accepted alternates are added to (or deducted from) the leveled total before ranking; unaccepted alternates are
    only listed. ``vendor`` None applies the decision to every bid that quotes ``item_id``.
    """

    item_id: Text
    accepted: bool
    direction: Literal["add", "deduct"] = "add"
    vendor: Text | None = None
    evidence: BidEvidence | None = None


class BidLevelRequest(BaseModel, extra="forbid"):
    requirements: Annotated[list[BidRequirement], Field(min_length=1, max_length=250)]
    bids: Annotated[list[CommercialBid], Field(min_length=1, max_length=50)]
    decision_as_of: date
    currency: Currency
    required_basis: ScopeBasis | None = None
    package_id: Text | None = Field(
        default=None, description="The buyer's own contract or package ID, used to tell scope in this contract from scope assigned to another contract.")
    fx_observations: list[ExchangeObservation] = Field(default_factory=list, max_length=200)
    fx_max_age_days: Annotated[int, Field(ge=0, le=90, strict=True)] = 7
    lifecycle_years: Annotated[int, Field(gt=0, le=50, strict=True)] | None = None
    lifecycle_usage_basis: Text | None = None
    planning_discount: PlanningDiscount | None = None
    allowances: list[BuyerAllowance] = Field(default_factory=list, max_length=250)
    award_uncertainty_pct: Annotated[Decimal, Field(ge=0, le=50, max_digits=6, decimal_places=3)] = Decimal("3")
    accepted_terms: list[AcceptedTerm] = Field(default_factory=list, max_length=250)
    alternates: list[AlternateDecision] = Field(default_factory=list, max_length=250)


class LinePricingAudit(BaseModel):
    status: Literal["reconciled", "needs_data", "mismatch"]
    gross_variable_price: Decimal | None = None
    volume_savings: Decimal | None = None
    fixed_charge: Decimal | None = None
    computed_extended_price: Decimal | None = None
    selected_threshold: VolumeThreshold | None = None
    evidence: list[BidEvidence] = Field(default_factory=list)
    reason: str | None = None


class MatrixCell(BaseModel):
    status: Literal["included", "excluded", "qualified", "alternate", "silent"]
    line: BidLine | None = None
    matches_quantity_and_unit: bool = False
    planning_plug: Decimal | None = None
    plug_sources: list[BidEvidence] = Field(default_factory=list)
    pricing_audit: LinePricingAudit | None = None


class BidReview(BaseModel):
    bid: CommercialBid
    rows: dict[str, MatrixCell]
    repriced_subtotal: Decimal | None
    subtotal_difference: Decimal | None
    planning_total: Decimal | None = None
    comparable_subtotal: Decimal | None = None
    holds: list[str]
    converted_planning_subtotal: ConvertedPlanningSubtotal | None = None
    payment_cash_flow: list[DatedPayment] = Field(default_factory=list)
    commercial_notes: list[str] = Field(default_factory=list)
    lifecycle_planning_total: LifecyclePlanningTotal | None = None
    discounted_cash_flow: DiscountedPlanningTotal | None = None
    discounted_lifecycle: DiscountedPlanningTotal | None = None


class AwardFinding(BaseModel):
    vendor: str
    category: str
    severity: Literal["high", "medium", "low"]
    message: str
    evidence: list[BidEvidence] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    item_id: str | None = None
    blocking: bool = False
    needs_estimate: bool = False


class ScopeCell(BaseModel):
    item_id: str
    status: Literal["included", "excluded", "not_stated", "conditional"]
    reason: str
    bid_amount: Decimal | None = None
    plug_amount: Decimal | None = None
    plug_basis: Literal["sourced_peer", "buyer_allowance", "needs_estimate"] | None = None
    plug_sources: list[BidEvidence] = Field(default_factory=list)


class AwardRanking(BaseModel):
    rank: int
    vendor: str
    currency: Currency
    stated_subtotal: Decimal
    repriced_subtotal: Decimal | None
    leveled_cost: Decimal | None
    plug_total: Decimal = Decimal("0")
    alternates_total: Decimal = Decimal("0")
    alternates_applied: list[str] = Field(default_factory=list)
    needs_estimate: list[str] = Field(default_factory=list)
    fx: ConvertedPlanningSubtotal | None = None
    risk_score: int = 0
    blockers: list[str] = Field(default_factory=list)
    awardable: bool = False
    tco_total: Decimal | None = None
    npv_total: Decimal | None = None
    scope: list[ScopeCell] = Field(default_factory=list)


class AwardReason(BaseModel):
    number: int
    text: str
    evidence: list[BidEvidence] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)


class AwardRecommendation(BaseModel):
    decision: Literal["award", "noncompetitive_review", "no_award_until_resolved"] = Field(
        description="award: competitive recommendation. noncompetitive_review: one clean bid, human-gated, no price competition. "
                    "no_award_until_resolved: holds remain.")
    competitive: bool = Field(default=True, description="False when only one bid was compared (no price competition).")
    headline: str
    recommended_vendor: str | None = None
    runner_up: str | None = None
    runner_up_reason: str | None = None
    no_award_conditions: list[str] = Field(default_factory=list)
    reasons: list[AwardReason] = Field(default_factory=list)
    ranking: list[AwardRanking] = Field(default_factory=list)
    findings: list[AwardFinding] = Field(default_factory=list)
    clarifications: dict[str, list[str]] = Field(default_factory=dict)
    currency: Currency
    comparison_basis: Literal["leveled_cost", "tco"] = "leveled_cost"
    cost_gap: Decimal | None = None
    quoted_subtotal_gap: Decimal | None = Field(
        default=None, description="Second-lowest less lowest stated subtotal in the request currency, before leveling.")
    quoted_subtotal_gap_pct: Decimal | None = Field(
        default=None, description="Quoted subtotal gap as a percentage of the second-lowest stated subtotal.")
    quoted_subtotal_gap_pct_of_low: Decimal | None = Field(
        default=None, description="Quoted subtotal gap as a percentage of the lowest stated subtotal.")
    uncertainty_band: Decimal | None = None
    needs_human: bool = Field(
        default=False, description="Whether open award issues need adjudication. See the result's needs_human for buyer sign-off.")
    needs_human_reasons: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0, le=1)
    confidence_basis: str = ""


class LeveledBids(ReviewedOutput):
    requirements: list[BidRequirement]
    reviews: list[BidReview]
    comparable_vendors_by_price: list[str] = Field(
        description="Vendors ordered by comparable itemized subtotal. Free-text award blockers may still apply.")
    awardable_vendors_by_price: list[str] = Field(
        description="Commercially cleared vendors ordered by leveled cost. See award for the recommendation and any decision-wide hold.")
    award: AwardRecommendation | None = None
    decision_as_of: date | None = None

    review_owner: ClassVar[str] = "buyer_procurement"

    def review_signals(self):
        out = []
        held = sum(bool(review.holds) for review in self.reviews)
        if held:
            out.append(("hold", f"{held} of {len(self.reviews)} bid(s) carry a commercial hold."))
        if self.award is None:
            out.append(("abstained", "No award recommendation was produced."))
        elif self.award.decision == "no_award_until_resolved":
            out.append(("hold", "No award until the listed conditions are resolved."))
        else:
            out.append(("open_items", "A named buyer must sign off before award."))
        return out

    notice: str = "Transcribed bid evidence. Planning plugs require confirmation and cannot qualify a bid for award."


_UNIT = {"ea": "each", "unit": "each", "units": "each", "feet": "ft", "foot": "ft",
         "linear foot": "ft", "lf": "ft", "sq ft": "sf", "square foot": "sf", "lot": "lot",
         "lump sum": "lot", "ls": "lot"}


def _unit(value: str | None) -> str:
    cleaned = re.sub(r"\s+", " ", (value or "").casefold()).strip()
    return _UNIT.get(cleaned, cleaned)


_CENT = Decimal("0.01")

_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VALUE = re.compile(rf"(?<![\w.,/-])(?P<number>{_NUMBER})(?P<scale>[kKmM])?(?![\w/-]|[.,]\d)")
_CURRENCY = r"USD|EUR|GBP|JPY|CNY|INR|CAD|AUD|NZD|CHF|SGD|HKD|AED|SAR|QAR|KRW|MXN|BRL|ZAR|SEK|NOK|DKK|PLN|TRY|IDR|THB|MYR|PHP|VND|TWD|ILS"
_CURRENCY_CODE = re.compile(rf"\b(?:{_CURRENCY})\b|\b(?:currency|denominated in)\s*:?\s*([A-Z]{{3}})\b|[€£₹]")
_DATE_TOKEN = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}"
    r"|[A-Za-z]{3,9} \d{1,2}(?:,)? \d{4}|\d{1,2} [A-Za-z]{3,9} \d{4})\b"
)
_PRICE_LABELS = {
    "subtotal": r"(?:sub[ -]?total|total(?: quoted)?(?: price)?|base price)",
    "extended price": r"(?:extend(?:ed|s)(?: (?:price|total|amount))?|extension|line (?:price|total)|lump sum|total)",
    "unit price": r"(?:unit (?:price|rate|cost)|base|rate|@)",
    "quantity": r"(?:qty|quantity)",
    "minimum quantity": r"(?:minimum(?: quantity)?|qty|quantity)",
}


def _source_values(quote: str, field: str, unit: str | None = None) -> set[Decimal]:
    # Identify field labels before falling back to an isolated amount. Equipment ratings,
    # percentages and incidental numbers in prose do not establish a quoted price.
    quote = _DATE_TOKEN.sub(" ", quote)
    if field in {"quantity", "extended price", "unit price"} and quote.count("|") >= 4:
        cells = quote.strip().strip("|").split("|")
        index = {"quantity": 2, "extended price": -1, "unit price": -2}[field]
        if field != "unit price" or len(cells) >= 6:
            quote = cells[index].strip()
            cell = True
    labeled, amounts, money, threshold = set(), set(), set(), set()
    cell = False
    for token in _VALUE.finditer(quote):
        before, after = quote[:token.start()], quote[token.end():]
        value = Decimal(token["number"].replace(",", "")) * {
            "k": 1000, "m": 1000000, "": 1,
        }[(token["scale"] or "").lower()]
        percent = bool(re.match(r"\s*%", after))
        if field == "percentage":
            if percent:
                labeled.add(value)
            continue
        if percent:
            continue
        label = _PRICE_LABELS.get(field)
        if label and re.search(rf"(?:\b|(?=@)){label}\s*(?:[:=@]\s*|of\s+)?(?:{_CURRENCY}\s*|[$€£₹]\s*)?$", before, re.I):
            labeled.add(value)
        units = re.match(r"\s+([\w]+(?: [\w]+)?)", after)
        if field in {"quantity", "minimum quantity"}:
            if field == "quantity" and re.search(rf"(?:\b(?:base|rate|price|at|for)\s*|@\s*|(?:{_CURRENCY})\s*|[$€£₹]\s*)$", before, re.I):
                continue  # a price per unit, not a quantity
            if field == "minimum quantity" and re.match(r"\s*(?:\+|or more\b|and (?:above|up|over)\b)", after, re.I):
                threshold.add(value)
                continue
            if field == "minimum quantity" and re.search(r":\s*$", before):
                continue  # an amount quoted after the threshold, not the threshold itself
            if ((field == "minimum quantity" and re.match(r"\s*\+", after))
                    or (unit and units and any(_unit(u) == _unit(unit)
                                               for u in (units[1], units[1].split()[0])))):
                labeled.add(value)
            if field == "quantity" and not before.strip() and not after.strip():
                labeled.add(value)
            continue
        if field == "unit price" and re.match(r"\s*(?:(?:" + _CURRENCY + r")\s*)?(?:each\b|per\b|/)", after, re.I):
            labeled.add(value)
        if re.search(rf"(?:\b(?:{_CURRENCY})\s*|[$€£₹]\s*)$", before, re.I) or re.match(
            rf"\s*(?:{_CURRENCY})\b", after, re.I
        ):
            money.add(value)
        if (token["scale"] or "," in token["number"] or not after.strip()
                or re.match(r"\s*[.;?!:]?(?:\s*$|\s*[;(])", after)):
            amounts.add(value)
    if threshold:
        return threshold
    if labeled or field in {"quantity", "minimum quantity", "percentage"}:
        return labeled
    if field == "unit price" and not cell:
        return set()  # an extension or lump sum in the excerpt is not a unit price
    return money or amounts


def _date_candidates(token: str) -> tuple[date | None, set[date]]:
    """(preferred reading, every plausible reading) of one date token.

    Numeric dates with both parts <= 12 are ambiguous: the US month-first reading is preferred; a part > 12 settles it.
    """
    raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", token.replace(",", " ")).strip()
    raw = re.sub(r"\bSept\b", "Sep", " ".join(raw.split()), flags=re.I)
    m = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", raw)
    if m:
        a, b, year = (int(x) for x in m.groups())
        readings = {}
        for key, (month, day) in {"us": (a, b), "eu": (b, a)}.items():
            try:
                readings[key] = date(year, month, day)
            except ValueError:
                continue
        options = set(readings.values())
        preferred = readings.get("us") or readings.get("eu")
        return preferred, options
    options = set()
    parsed = _parse_date_flexible(raw)
    if parsed:
        options.add(parsed)
    for fmt in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            options.add(datetime.strptime(raw, fmt).date())
        except ValueError:
            continue
    return (min(options) if options else None), options


def _expiry_values(quote: str) -> set[date]:
    values: set[date] = set()
    for token in _DATE_TOKEN.finditer(quote):
        values |= _date_candidates(token.group())[1]
    return values


def _transcription_findings(bid: CommercialBid, requirements: dict[str, BidRequirement],
                            as_of: date | None = None) -> list[AwardFinding]:
    findings = []

    def check(field, structured, observed, evidence, item_id=None):
        if structured is not None and observed and structured not in observed:
            stated = ", ".join(str(value) for value in sorted(observed))
            findings.append(_finding(
                bid.vendor, "evidence_conflict", "high",
                f"Structured {field} {structured} contradicts cited {stated} in \"{evidence.quote}\"",
                [evidence], item_id=item_id, blocking=True,
            ))

    def currency(evidence, item_id=None):
        codes = {"€": "EUR", "£": "GBP", "₹": "INR"}
        values = {m[1] or codes.get(m[0], m[0]) for m in _CURRENCY_CODE.finditer(evidence.quote)}
        # A bare dollar sign can denote USD, CAD, AUD and other dollar currencies.
        check("currency", bid.currency, values, evidence, item_id)

    def number(field, structured, evidence, item_id=None, unit=None):
        if structured is not None:
            check(field, structured, _source_values(evidence.quote, field, unit), evidence, item_id)

    number("subtotal", bid.quoted_subtotal, bid.subtotal_evidence)
    check("expiry", bid.valid_through, _expiry_values(bid.validity_evidence.quote), bid.validity_evidence)
    for clause_date, options, evidence in _clause_conflicts(bid, as_of):
        stated = ", ".join(str(value) for value in sorted(options))
        findings.append(_finding(
            bid.vendor, "evidence_conflict", "high",
            f"Structured expiry {bid.valid_through} contradicts cited {stated} in \"{evidence.quote}\"",
            [evidence], blocking=True,
        ))
    for evidence in _evidence_pool(bid):
        currency(evidence)
    for requirement in requirements.values():
        check("buyer quantity", requirement.quantity, _source_values(requirement.evidence.quote, "quantity", requirement.unit),
              requirement.evidence, requirement.id)
    for line in bid.lines:
        for field in ("quantity", "extended_price", "unit_price"):
            number(field.replace("_", " "), getattr(line, field), line.evidence, line.id, line.unit)
        if line.fixed_charge:
            number("fixed charge", line.fixed_charge.amount, line.fixed_charge.evidence, line.id)
        if line.volume_discount:
            for tier in line.volume_discount.thresholds:
                number("minimum quantity", tier.minimum_quantity, tier.evidence, line.id, line.volume_discount.unit)
                number("unit price", tier.unit_price, tier.evidence, line.id)
                number("percentage", tier.percentage_discount, tier.evidence, line.id)
                currency(tier.evidence, line.id)
    if bid.terms:
        for payment in bid.terms.payments:
            number("percentage", payment.percent, payment.evidence)
            check("payment date", payment.due_date, _expiry_values(payment.evidence.quote), payment.evidence)
        if bid.terms.lifecycle:
            for field in ("annual_energy", "annual_maintenance", "annual_other_operation", "end_of_life"):
                cost = getattr(bid.terms.lifecycle, field)
                number(field.replace("_", " "), cost.amount, cost.evidence)
                currency(cost.evidence)
    return findings


def _line_pricing(line: BidLine, requirement: BidRequirement | None) -> LinePricingAudit | None:
    """Reconcile a sourced quote, never synthesize prices missing from the actual bid."""
    if line.status != "included" or all(v is None for v in (line.unit_price, line.fixed_charge, line.volume_discount)):
        return None
    evidence = [line.evidence]
    if line.fixed_charge is not None:
        evidence.append(line.fixed_charge.evidence)
    volume = line.volume_discount
    if volume is not None:
        evidence.append(volume.evidence)

    def unresolved(reason: str) -> LinePricingAudit:
        return LinePricingAudit(status="needs_data", evidence=evidence, reason=reason)

    if line.extended_price is None:
        return unresolved("Confirm the supplier's extended price; a calculated extension is not a binding quote.")
    if (line.unit_price is not None or volume is not None) and (line.quantity is None or not _unit(line.unit)):
        return unresolved("Confirm the quoted quantity and unit of measure for this price schedule.")
    if volume is not None and line.unit_price is None:
        return unresolved("Confirm the baseline unit price before applying an all-units volume discount.")
    if volume is not None and (requirement is None or line.quantity != requirement.quantity or
                               _unit(volume.unit) != _unit(line.unit) or _unit(line.unit) != _unit(requirement.unit)):
        return unresolved("Volume tier not applied: buyer quantity, quoted quantity and tier unit must match exactly.")

    selected = None
    fixed = line.fixed_charge.amount if line.fixed_charge else Decimal(0)
    variable = line.quantity * line.unit_price if line.unit_price is not None else Decimal(0)
    discounted = variable
    if volume is not None:
        eligible = [tier for tier in volume.thresholds if tier.minimum_quantity <= line.quantity]
        if eligible:
            selected = eligible[-1]
            evidence.append(selected.evidence)
            if selected.unit_price is not None:
                if selected.unit_price > line.unit_price:
                    return unresolved("The displayed volume rate exceeds the baseline rate; confirm whether this is a surcharge.")
                discounted = line.quantity * selected.unit_price
            else:
                discounted = variable * (1 - selected.percentage_discount / 100)

    expected = (fixed + discounted).quantize(_CENT, rounding=ROUND_HALF_EVEN)
    gross_display = variable.quantize(_CENT, rounding=ROUND_HALF_EVEN)
    status = "reconciled" if expected == line.extended_price else "mismatch"
    return LinePricingAudit(
        status=status, gross_variable_price=gross_display,
        volume_savings=gross_display + fixed - expected, fixed_charge=fixed,
        computed_extended_price=expected, selected_threshold=selected, evidence=evidence,
        reason=None if status == "reconciled" else "Reconcile fixed charge and variable unit price or discount with the quoted extension.",
    )


def _payment_source_identity(payment: PaymentMilestone) -> tuple:
    """Use only the stated terms and literal source identity; don't infer equivalence."""
    evidence = payment.evidence
    return (payment.due_date, payment.percent, " ".join(evidence.document.split()), evidence.page,
            " ".join(evidence.quote.split()))


def _payment_schedule(bid: CommercialBid, as_of: date) -> tuple[list[DatedPayment], list[str]]:
    payments = bid.terms.payments if bid.terms else []
    if not payments:
        return [], []
    identities = [_payment_source_identity(payment) for payment in payments]
    if len(set(identities)) != len(identities):
        return [], [(
            "Cash-flow schedule withheld: a payment date and share repeat the same source excerpt. "
            "Confirm whether this is a duplicate or a separately documented installment."
        )]
    if sum((p.percent for p in payments), Decimal(0)) != 100:
        return [], ["Cash-flow schedule withheld: documented payment shares do not add to exactly 100%."]
    # Sort ties by source so a residual cent doesn't move between tied invoices
    # if the caller reorders their input. Keep due-date order even for final cents.
    payments = sorted(payments, key=_payment_source_identity)
    raw = [bid.quoted_subtotal * p.percent / 100 for p in payments]
    amounts = [amount.quantize(_CENT, rounding=ROUND_DOWN) for amount in raw]
    pennies = int((bid.quoted_subtotal - sum(amounts)) / _CENT)
    for i in sorted(range(len(raw)), key=lambda i: raw[i] - amounts[i], reverse=True)[:pennies]:
        amounts[i] += _CENT
    notes = []
    if any(payment.due_date < as_of for payment in payments):
        notes.append("At least one quoted payment date precedes the decision date. "
                     "Payment status is unknown; do not treat this schedule as the outstanding balance.")
    return [DatedPayment(due_date=p.due_date, subtotal_share=amount, currency=bid.currency, evidence=p.evidence)
            for p, amount in zip(payments, amounts)], notes


def _planning_fx_amount(subtotal: Decimal, rate: Decimal) -> Decimal | None:
    """Round the exact product to cents once, independent of the Decimal context."""
    if not subtotal.is_finite() or not rate.is_finite() or subtotal < 0 or rate <= 0:
        return None
    # The input models allow up to 14 and 10 whole digits respectively.
    if (subtotal and subtotal.adjusted() >= 14) or rate.adjusted() >= 10:
        return None
    cents = round(Fraction(subtotal) * Fraction(rate) * 100)
    return Decimal(f"{cents // 100}.{cents % 100:02d}")


def _planning_fx(bid: CommercialBid, request: BidLevelRequest) -> tuple[ConvertedPlanningSubtotal | None, list[str]]:
    if bid.currency == request.currency:
        return None, []
    matching = [x for x in request.fx_observations if x.from_currency == bid.currency and x.to_currency == request.currency
                and 0 <= (request.decision_as_of - x.observed_on).days <= request.fx_max_age_days]
    if not matching:
        return None, ["No current sourced conversion on the requested currency pair."]
    latest = max(x.observed_on for x in matching)
    candidates = [x for x in matching if x.observed_on == latest]
    cannot_convert = ["Planning conversion withheld: the subtotal or latest rate is outside the supported numeric range."]
    if any(not x.units_per_source_unit.is_finite() for x in candidates):
        return None, cannot_convert
    if len({x.units_per_source_unit for x in candidates}) != 1:
        return None, ["Planning conversion withheld: observations on the latest date conflict."]
    observation = min(candidates, key=lambda x: x.source)
    amount = _planning_fx_amount(bid.quoted_subtotal, observation.units_per_source_unit)
    if amount is None:
        return None, cannot_convert
    return ConvertedPlanningSubtotal(amount=amount, currency=request.currency, observation=observation), []


def _lifecycle(bid: CommercialBid, request: BidLevelRequest, workable: bool) -> tuple[LifecyclePlanningTotal | None, list[str]]:
    if request.lifecycle_years is None:
        return None, []
    data = bid.terms.lifecycle if bid.terms else None
    if not workable or request.required_basis is None or data is None:
        return None, ["Lifecycle planning withheld until all four costs and a comparable commercial basis are available."]
    if not request.lifecycle_usage_basis or " ".join(data.usage_basis.casefold().split()) != " ".join(request.lifecycle_usage_basis.casefold().split()):
        return None, ["Lifecycle planning withheld: operating costs do not use the buyer's common utilization basis."]
    annual = data.annual_energy.amount + data.annual_maintenance.amount + data.annual_other_operation.amount
    amount = bid.quoted_subtotal + request.lifecycle_years * annual + data.end_of_life.amount
    return LifecyclePlanningTotal(horizon_years=request.lifecycle_years, cost=amount, currency=bid.currency,
                                  usage_basis=data.usage_basis), []


def _discounted_planning(
    bid: CommercialBid,
    request: BidLevelRequest,
    dated_payments: list[DatedPayment],
    nominal_lifecycle: LifecyclePlanningTotal | None,
    workable: bool,
) -> tuple[DiscountedPlanningTotal | None, DiscountedPlanningTotal | None, list[str]]:
    assumption = request.planning_discount
    if assumption is None:
        return None, None, []
    if not workable or request.required_basis is None:
        return None, None, ["Discounted planning withheld until a firm, comparable quote on the buyer's stated commercial basis is available."]
    if not dated_payments or dated_payments[0].due_date < request.decision_as_of:
        return None, None, ["Discounted planning withheld: supply a complete dated 100% schedule with no past-due amounts."]
    with localcontext() as context:
        context.prec = 40
        growth = 1 + assumption.annual_rate
        payment_pv = sum(
            (payment.subtotal_share / growth ** (Decimal((payment.due_date - request.decision_as_of).days) / 365)
             for payment in dated_payments), Decimal(0)
        )
        subtotal = payment_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN)
        cited = [bid.subtotal_evidence, bid.validity_evidence, bid.terms.basis_evidence,
                 bid.terms.pricing_evidence, assumption.evidence, *[p.evidence for p in dated_payments]]
        def unique_sources(evidence: list[BidEvidence]) -> list[BidEvidence]:
            return list({(e.document, e.page, e.quote): e for e in evidence}.values())
        base = dict(currency=bid.currency, decision_date=request.decision_as_of, assumption=assumption,
                    quoted_subtotal_present_value=subtotal)
        cash = DiscountedPlanningTotal(**base, amount=subtotal, sources=unique_sources(cited))
        if nominal_lifecycle is None:
            return cash, None, []
        data = bid.terms.lifecycle
        years = nominal_lifecycle.horizon_years
        annual_costs = [data.annual_energy, data.annual_maintenance, data.annual_other_operation]
        annual_sum = sum(cost.amount for cost in annual_costs)
        operating_pv = sum(annual_sum / growth ** year for year in range(1, years + 1))
        end_pv = data.end_of_life.amount / growth ** years
        life = DiscountedPlanningTotal(
            **base, amount=(payment_pv + operating_pv + end_pv).quantize(_CENT, rounding=ROUND_HALF_EVEN),
            operating_cost_present_value=operating_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN),
            end_of_life_present_value=end_pv.quantize(_CENT, rounding=ROUND_HALF_EVEN),
            sources=unique_sources([*cited, *[c.evidence for c in annual_costs], data.end_of_life.evidence]),
            notice="Decision-date present value: quoted payment dates use actual days / 365; "
                   "operations and disposal are assumed at year end. Rounded components may differ "
                   "from the total by one cent. Planning only, not an offer or award score.",
        )
    return cash, life, []


# =============================================================================
# Estimator-grade award reasoning: normalization, hidden clauses, ranking
# =============================================================================

_GROUPS = {
    "freight": ("freight", "delivery", "shipping", "transport", "collection", "carriage", "haulage"),
    "startup": ("startup", "start-up", "start up", "commissioning", "acceptance test", "testing", "site test",
                "energization", "energisation", "energizing", "energising", "energize", "energise"),
    "installation": ("installation", "erection", "unloading", "offloading", "rigging", "set in place", "termination",
                     "terminating", "installing", "mounting", "hook-up", "hookup"),
    "training": ("training",),
    "spares": ("spare",),
    "tax": ("tax", "vat", "gst"),
    "duties": ("duty", "duties", "customs", "import"),
    "documentation": ("documentation", "manuals", "drawings", "as-built"),
}
_SEV = {"high": 3, "medium": 2, "low": 1}


def _groups(text: str) -> set[str]:
    low = " ".join(text.casefold().split())
    return {g for g, words in _GROUPS.items() if any(w in low for w in words)}


def _cite(e: BidEvidence) -> str:
    where = f"p. {e.page}" + (f", l. {e.line}" if e.line else "")
    return f'{e.document} ({where}): "{e.quote}"'


_CLAUSE_SPLIT = re.compile(r"(?<=[.;])\s+")
_FREIGHT_RULE = re.compile(
    r"\b(?:freight|delivery|shipping|transport(?:ation)?|unloading|offloading)\b[^.;]{0,40}\b(?:by|to be (?:arranged|provided|handled) by|is by|are by)\s+(?:others|buyer|owner|purchaser|customer)\b"
    r"|\bex[- ]?works\b|\bexw\b|\bfob (?:factory|works)\b"
    r"|\bbuyer (?:arranges|to arrange) (?:for )?(?:collection|freight|shipping|transport)", re.I)
_FACTORY_SLOT = re.compile(r"\bsubject to\s+(?:factory\s+|production\s+)?(?:slot|availability|capacity)\b", re.I)
_TEXT_RULES: list[tuple[str, str, re.Pattern, str, bool, bool]] = [
    # category, severity, pattern, message, blocking, needs_estimate
    ("freight_by_others", "high", _FREIGHT_RULE, "Freight/delivery is left to the buyer", False, True),
    ("factory_slot", "high", _FACTORY_SLOT,
     "Price or delivery is subject to a factory slot", True, False),
    ("escalation", "medium", re.compile(
        r"\bescalat\w*|\bprice (?:adjustment|variation|revision)\b|\b(?:index(?:ed)?|index[- ]linked)\b"
        r"|\bsubject to (?:material|commodity|copper|steel|raw[- ]material)\b", re.I),
     "Escalation / price-adjustment clause: exposure is unquantified", False, True),
    ("payment_terms", "medium", re.compile(
        r"\b(\d{1,3})\s*%\s*(?:advance|down ?payment|with (?:order|po)|on order)\b|\badvance payment\b", re.I),
     "Advance-payment term affects cash flow and credit exposure", False, False),
    ("liquidated_damages", "medium", re.compile(r"\bliquidated damages\b[^.;]*", re.I),
     "Liquidated-damages position differs from a full buyer remedy", False, False),
]
_ESCALATION_UNCAPPED = re.compile(
    r"\bno\s+(?:cap|caps|ceiling|limit|maximum|upper\s+limit|adjustment\s+formula|formula|index)\b|\buncapped\b"
    r"|\bwithout\s+(?:a\s+|any\s+)?(?:cap|ceiling|limit|formula|index)\b|\bopen[- ]ended\b|\bunlimited\b", re.I)
_FIRM_PRICE_REQUIRED = re.compile(
    r"\b(?:firm|fixed|lump[- ]sum|no\s+escalation|without\s+escalation|not\s+subject\s+to\s+(?:escalation|adjustment))\b", re.I)
_EXCLUSION = re.compile(r"\b(?:excludes?|excluding|excluded|not includ(?:e|ed)|not in (?:our|the) scope|by others|by (?:owner|buyer))\b", re.I)
_DEFERRAL = re.compile(
    r"\b(?:quoted|priced|charged|billed|invoiced|offered|supplied|provided|handled)\s+separately\b"
    r"|\bseparate(?:ly)?\s+(?:quote|quotation|price|pricing|charge|fee|proposal)\b"
    r"|\b(?:at|for|with|subject to)\s+(?:an?\s+)?(?:additional|extra|added)\s+(?:cost|charge|fee|price|expense)s?\b"
    r"|\b(?:additional|extra)\s+(?:cost|charge|fee)s?\b"
    r"|\bnot\s+(?:a\s+)?part\s+of\s+(?:this|the|our|my)\s+(?:proposal|offer|quote|quotation|bid|scope|price|base)\b"
    r"|\b(?:is|are|as an?|being|remains?)\s+optional\b|\boptional\s+(?:item|scope|extra|add[- ]?on)s?\b"
    r"|\bby\s+(?:the\s+)?(?:buyer|owner|purchaser|customer|client|others|third\s+part(?:y|ies))\b"
    r"|\bby\s+(?:the\s+)?(?:(?:buyer|owner|purchaser|customer|client)(?:'s|s'|’s)?\s+)?"
    r"(?:(?:electrical|mechanical|installation|civil|site|commissioning)\s+)?(?:contractors?|subcontractors?|electricians?)\b"
    r"|\b(?:buyer|owner|purchaser|customer|client)(?:'s|s'|’s)?\s+(?:responsibility|scope|account)\b"
    r"|\b(?:to be|will be)\s+(?:quoted|priced|advised|determined|agreed)\s+(?:later|separately|at a later)\b", re.I)
_NEGATED_DEFERRAL = re.compile(
    r"\b(?:no|without|free of|zero|nil)\s+(?:any\s+)?(?:additional|extra|separate)\b"
    r"|\bnot\s+(?:be\s+)?(?:quoted|priced|charged|billed)\s+separately\b|\bno\s+separate\b", re.I)
_EXTERNAL_AGREEMENT = re.compile(
    r"\b(?:under|via|through|covered\s+by|subject\s+to)\s+(?:(?:a|an|the)\s+)?"
    r"(?:[\w’'-]+\s+){0,7}(?:separate|independent|another)\s+(?:[\w’'-]+\s+){0,4}"
    r"(?:agreement|contract|purchase\s+order)\b"
    r"|\b(?:by|through|via)\s+(?:the\s+|a\s+)?separately\s+(?:contracted|engaged|retained)\s+"
    r"(?:[\w’'-]+\s+){0,3}(?:installers?|contractors?|subcontractors?|third[- ]part(?:y|ies))\b",
    re.I,
)
_EXTERNAL_AGREEMENT_NEGATED = re.compile(
    r"\b(?:not|never)\s+(?:be\s+)?(?:(?:furnished|performed|provided|supplied|handled|covered)\s+)?$", re.I)
_BASIS_DIMS = {"tax": r"(?:(?:sales|use|value[- ]added|goods and services|consumption)\s+)?tax(?:es)?|vat|gst|sales\s+tax",
               "duties": r"(?:import\s+|customs\s+)?dut(?:y|ies)|customs(?:\s+charges)?|tariffs?|levies",
               "freight": r"freight|shipping|carriage"}
_BASIS_EXCL_LEAD = r"(?:exclusive\s+of|excluding|excludes?|net\s+of|before|plus|ex)"
_BASIS_EXCL_TAIL = (r"(?:are\s+|is\s+|will\s+be\s+|to\s+be\s+|shall\s+be\s+)?(?:not\s+(?:included|incl\.?|part\s+of|covered|in(?:cluded)?\s+(?:the|this|our|above))|"
                    r"excluded|exclusive|extra|additional|(?:added|charged|invoiced|billed)\s+(?:separately|extra|on\s+top|at\s+cost)|"
                    r"payable\s+by\s+(?:the\s+)?(?:buyer|purchaser|customer|client|owner)|for\s+(?:the\s+)?(?:buyer|purchaser|customer|client|owner)'?s?\s+account|"
                    r"on\s+top|at\s+extra\s+cost|to\s+be\s+added)")
_GAP = r"(?:(?!\b(?:included|includes|including|incl)\b)[^.;:{}'" + '"' + r"])"  # a gap that never crosses "included" or structured-looking punctuation
_GAP30, _GAP45 = _GAP + "{0,30}?", _GAP + "{0,45}?"
_BASIS_NEGATION = re.compile(r"\b(?:no|not|nothing|none|without)\s+(?:any\s+)?(?:additional|extra|exclusions?|excluded)\b", re.I)
_EXW = re.compile(r"\bex[- ]?works\b|\bexw\b|\bfob\b|\bfca\b|\bex[- ]?factory\b", re.I)
_PRICE_SUBJECT = r"(?:(?:(?:the|our|this)\s+)?(?:quoted\s+)?(?:prices?|pricing|bid|quote|offer|subtotal|total)\s+|we\s+)?"
_EXCLUSION_VERB = r"(?:excludes?|excluding|do(?:es)?\s+not\s+include)"
_INCLUSION_THEN_EXCLUSION = re.compile(
    rf"^\s*{_PRICE_SUBJECT}(?:(?:shall|will)\s+)?includes?\b[^;]+?\b(?:and|but)\s+"
    rf"(?=(?:also\s+)?{_EXCLUSION_VERB}\b)", re.I)
_EXCLUSION_THEN_INCLUSION = re.compile(
    rf"^(?P<exclusion>\s*{_PRICE_SUBJECT}{_EXCLUSION_VERB}\b[^;]+?)"
    r"\b(?:and|but)\s+(?:also\s+)?includes?\b[^;]+$", re.I)


def _exclusion_text(clause: str) -> str:
    # Keep the full clause for citations and other risk checks.
    leading_inclusion = _INCLUSION_THEN_EXCLUSION.match(clause)
    if leading_inclusion and not _EXCLUSION.search(leading_inclusion.group()):
        clause = clause[leading_inclusion.end():]
    trailing_inclusion = _EXCLUSION_THEN_INCLUSION.match(clause)
    if trailing_inclusion and not _EXCLUSION.search(clause, trailing_inclusion.end("exclusion")):
        return trailing_inclusion["exclusion"].strip()
    return clause


def _basis_claims(clause: str) -> list[tuple[str, str]]:
    """(dimension, state) pairs a clause asserts about tax, duties or freight; empty when it only restates inclusion."""
    clause = _exclusion_text(clause)
    claims: list[tuple[str, str]] = []
    pass_excl = not re.search(
        r"\bnot\s+(?:be\s+)?(?:excluded|additional|extra)\b|\bno\s+(?:additional|extra)\s+(?:tax|dut|freight|charge)", clause, re.I)
    low = " ".join(clause.split())
    for dim, words in _BASIS_DIMS.items():
        word = rf"\b(?:{words})\b"
        if pass_excl and (
                re.search(rf"\b{_BASIS_EXCL_LEAD}\b{_GAP30}{word}", low, re.I)
                or re.search(rf"{word}{_GAP45}\b{_BASIS_EXCL_TAIL}\b", low, re.I)):
            if not (_BASIS_NEGATION.search(low) and not re.search(rf"{word}{_GAP45}\bnot\s+included", low, re.I)):
                claims.append((dim, "excluded"))
    if pass_excl and _EXW.search(clause):
        claims.append(("freight", "excluded"))
    return list(dict.fromkeys(claims))


_COMMON_DIMS = ("tax", "duties", "freight")
_COMMON_WORDS = frozenset(
    "tax taxes vat gst sales use value added goods and services consumption duty duties customs import tariff tariffs levies "
    "freight shipping carriage delivery excluded excluding excludes exclude exclusive not included include of from the this our all "
    "any applicable prices price quoted quote bid pricing are is be to by buyer owner purchaser customer client others account "
    "for charges charge net ex extra additional on top will shall payable at cost separately added a an in above stated".split())


def _common_basis_dims(request: BidLevelRequest) -> frozenset[str]:
    """Dimensions the RFQ excludes and every firm bid also records as excluded: a bare statement of them is not an exception."""
    rb = request.required_basis
    firm = [b for b in request.bids if b.terms is not None and b.terms.pricing == "firm"]
    if rb is None or not firm or len(firm) != len(request.bids):
        return frozenset()
    return frozenset(d for d in _COMMON_DIMS
                     if getattr(rb, d) == "excluded" and all(getattr(b.terms.basis, d) == "excluded" for b in firm))


def _pure_common_basis(clause: str, common: frozenset[str]) -> bool:
    """True when the clause only restates a tax/duty/freight term the RFQ itself sets and nothing else."""
    if not common:
        return False
    claims = _basis_claims(clause)
    if not claims or any(state != "excluded" or dim not in common for dim, state in claims):
        return False
    if _groups(clause) - {"tax", "duties", "freight"} or re.search(r"\b(?:except|other than|but|and\s+(?:also\s+)?excludes?)\b", clause, re.I):
        return False
    return not [w for w in re.findall(r"[a-z]+", clause.casefold()) if w not in _COMMON_WORDS]


_INCLUDED_HERE = re.compile(
    r"\b(?:included|performed|furnished|provided|supplied|covered|carried out|executed)\s+(?:in|under|within|by|as part of)\s+"
    r"(?:this|the|our|my)\s+(?:contract|proposal|offer|quote|quotation|bid|scope|price|package)\b"
    r"|\bby\s+(?:the\s+)?(?:vendor|supplier|seller|bidder|us|ourselves)\b", re.I)
_OTHER_CONTRACT = re.compile(
    r"\b(?:under|per|pursuant\s+to|via|through|covered\s+by|within|in\s+accordance\s+with)\s+(?:the\s+)?"
    r"(?:(?:separate|existing|other|another|related|parallel)\s+)?(?:contract|subcontract|po|p\.o\.|purchase\s+order|agreement|work\s+order|task\s+order|package|order)\s*"
    r"(?:no\.?|number|id|ref\.?|#|:)?\s*(?P<id>[A-Za-z0-9][A-Za-z0-9._/-]*\d[A-Za-z0-9._/-]*)", re.I)
_OTHER_PARTY = re.compile(
    r"\bby\s+(?:the\s+)?(?:(?:owner|buyer|purchaser|customer|client|employer)(?:'s|’s|s')?\s+)?(?:[\w-]+\s+){0,3}"
    r"(?:agency|contractors?|subcontractors?|consultants?|firms?|party|parties|team|laborator(?:y|ies)|labs?|engineers?|trades?|installers?|integrators?|others)\b"
    r"|\bby\s+(?:the\s+)?division\s+\d+\b|\bby\s+others\b", re.I)


def _norm_id(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _other_scope_owner(clause: str, package_id: str | None) -> tuple[str, str] | None:
    """(kind, label) when the clause assigns work to a named other contract, PO or party; None for this contract."""
    if _INCLUDED_HERE.search(clause):
        return None
    m = _OTHER_CONTRACT.search(clause)
    if m and not _EXTERNAL_AGREEMENT_NEGATED.search(clause[:m.start()]):
        ident = m.group("id").rstrip(".,")
        if package_id and (_norm_id(ident) == _norm_id(package_id) or _norm_id(package_id) in _norm_id(ident)):
            return None
        return ("contract", ident)
    m = _OTHER_PARTY.search(clause)
    if m and not _EXTERNAL_AGREEMENT_NEGATED.search(clause[:m.start()]):
        return ("party", " ".join(m.group(0).split()))
    return None


_SEPARATE_PROCUREMENT = re.compile(
    r"\b(?:purchased|procured|bought|ordered|contracted|engaged|retained|let|awarded|acquired|arranged|sourced|tendered)\s+"
    r"(?:directly\s+|independently\s+)?(?:separately|independently|direct(?:ly)?\s+(?:by|from|with|through)\s+(?:the\s+)?(?:owner|buyer|client|employer))\b"
    r"|\bseparate(?:ly)?\s+(?:procurement|purchase|purchasing|contract(?:ed)?|award(?:ed)?|tender|bid|buy)\b"
    r"|\b(?:owner|buyer|client|employer)[- ](?:direct|furnished|purchased|procured)\b"
    r"|\b(?:direct(?:ly)?\s+(?:from|with)|purchased\s+(?:from|through|by))\s+(?:the\s+)?(?:owner|buyer|client|employer)(?:'s|’s|s')?\b", re.I)
_PROCUREMENT_NEGATED = re.compile(r"\b(?:not|never|no|without|nor|neither)\s+(?:be\s+|been\s+|being\s+)?(?:[\w-]+\s+)?$", re.I)
_ALT_CONDITION = re.compile(
    r"\b(?:only\s+if|solely\s+if|only\s+when|only\s+upon|only\s+with|if\s+and\s+only\s+if|provided\s+that|contingent\s+(?:up)?on|"
    r"conditioned\s+(?:up)?on|conditional\s+(?:up)?on|dependent\s+(?:up)?on|subject\s+to|if|when|upon|once)\b[^.;]{0,90}?"
    r"\b(?:add(?:itive)?[- ]alternates?|alternates?|alt\.?|bid\s+options?|options?)\b"
    r"|\b(?:included|provided|furnished|performed|covered|priced)\s+(?:only\s+)?(?:in|under|within|with|by)\s+(?:the\s+)?(?:add(?:itive)?[- ]?)?alternates?\b", re.I)
_ALT_NEGATED = re.compile(
    r"\b(?:regardless\s+of|irrespective\s+of|independent(?:ly)?\s+of|whether\s+or\s+not|notwithstanding|without\s+(?:regard\s+to|any|requiring)|"
    r"not\s+(?:dependent|contingent|conditional|subject)|no\s+alternates?|deduct(?:ive)?)\b", re.I)
_ALT_REF = re.compile(r"\b(?:alternates?|alt\.?)\s*(?:no\.?|number|#)?\s*(?P<id>[A-Za-z]{0,3}-?\d+[A-Za-z]?)\b", re.I)


def _conditional_inclusion(clause: str) -> tuple[str, str] | None:
    """Scope that is bought apart from this contract (owner-direct, separate procurement) or exists only if an add
    alternate is exercised. Negated wording ("not purchased separately", "included regardless of alternates") is ignored."""
    for m in _SEPARATE_PROCUREMENT.finditer(clause):
        if not _PROCUREMENT_NEGATED.search(clause[:m.start()]):
            return ("procurement", " ".join(m.group(0).split()))
    if _ALT_CONDITION.search(clause) and not _ALT_NEGATED.search(clause):
        ref = _ALT_REF.search(clause)
        return ("alternate", ref.group("id") if ref else "")
    return None


def _alternate_resolved(label: str, bid: CommercialBid, alternates, clause_groups, groups_of) -> bool:
    """True when the buyer accepted an add alternate that this clause names (or, unnamed, that a bid alternate line covers)."""
    for d in alternates:
        if not d.accepted or d.direction != "add" or (d.vendor is not None and d.vendor.casefold() != bid.vendor.casefold()):
            continue
        item = _norm_id(d.item_id)
        if label:
            ident = _norm_id(label)
            if item.endswith(ident) or ident in item:
                return True
        else:
            line = next((x for x in bid.lines if x.id == d.item_id and x.status == "alternate"), None)
            if line and groups_of(f"{line.id} {line.evidence.quote}") & clause_groups:
                return True
    return False


_SHORT_VALIDITY = re.compile(r"\b(?:valid|validity|firm|open)\b[^.;]{0,25}?\b(\d{1,3})\s*(?:calendar |working |business )?days\b", re.I)
_WARRANTY = re.compile(r"\bwarrant\w*\b[^.;]{0,60}?(\d{1,3})\s*months?\b", re.I)
_WARRANTY_START = re.compile(r"\bfrom\s+(shipment|delivery|commissioning|energi[sz]ation|start-?up|installation)\b", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


_NEGATED_EXCLUSION = re.compile(
    r"\b(?:no|nothing|none|not)\b[^.;]{0,30}\b(?:excluded|exclusions?|excepted)\b|\bwithout (?:any )?exclusions?\b", re.I)
_DATE_PAT = (r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}"
             r"|[A-Za-z]{3,9} \d{1,2},? \d{4}|\d{1,2} [A-Za-z]{3,9},? \d{4})")
_LAPSE_VERB = r"(?:expires?|expired|expiry|expiration|lapses?|lapsed|voids?|void)"
_EXPIRY_CUES = [
    re.compile(r"\b" + _LAPSE_VERB + r"\b(?:\s+date)?\s*(?:on|at|by|is|after|:|-)?\s*(" + _DATE_PAT + ")", re.I),
    re.compile(r"\b(?:valid|validity|open|firm|held|holds?|good|honou?red|effective)\b[^.;]{0,25}?\b(?:until|till|through|thru|to|up to|by)\s+(" + _DATE_PAT + ")", re.I),
    re.compile(r"\bvalidity\s*(?:date)?\s*[:=-]\s*(" + _DATE_PAT + ")", re.I),
]
_EXPIRY_DAYS = re.compile(
    r"\b(?:valid|validity|open|firm|held|holds?|good|honou?red)\b[^.;]{0,40}?\b(\d{1,3})\s*(?:calendar |working |business )?days?\s+(?:from|after|of)\s+"
    r"(?:the\s+)?(?:[A-Za-z]+\s+){0,2}?(" + _DATE_PAT + ")", re.I)


def _clause_expiry_items(clause: str) -> list[tuple[date, frozenset[date]]]:
    """(preferred date, every plausible reading) the clause says the offer lapses (explicit date, or N days from a date)."""
    if re.search(r"warrant", clause, re.I):
        return []
    clause = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", clause)
    found: list[tuple[date, frozenset[date]]] = []
    for m in _EXPIRY_DAYS.finditer(clause):
        preferred, options = _date_candidates(m.group(2))
        if preferred:
            days = timedelta(days=int(m.group(1)))
            found.append((preferred + days, frozenset(d + days for d in options)))
    for pattern in _EXPIRY_CUES:
        for m in pattern.finditer(clause):
            preferred, options = _date_candidates(m.group(1))
            if preferred:
                found.append((preferred, frozenset(options)))
    return found


def _clause_expiries(clause: str) -> list[date]:
    return [d for d, _ in _clause_expiry_items(clause)]


def _clause_expiry_evidence(bid: CommercialBid) -> list[tuple[date, BidEvidence]]:
    return [(d, ev) for d, _, ev in _clause_expiry_detail(bid)]


def _clause_expiry_detail(bid: CommercialBid) -> list[tuple[date, frozenset[date], BidEvidence]]:
    out = []
    for source in _evidence_pool(bid):
        for ev in _clause_evidence(source):
            for d, options in _clause_expiry_items(ev.quote):
                out.append((d, options, ev))
    return out


def _evidence_pool(bid: CommercialBid) -> list[BidEvidence]:
    pool = [bid.subtotal_evidence, bid.validity_evidence, *bid.clauses]
    if bid.terms:
        pool += [bid.terms.pricing_evidence, bid.terms.basis_evidence, *bid.terms.exclusions]
        pool += [p.evidence for p in bid.terms.payments if p.evidence]
        if bid.terms.warranty:
            pool.append(bid.terms.warranty.evidence)
    for line in bid.lines:
        pool.append(line.evidence)
        if line.fixed_charge:
            pool.append(line.fixed_charge.evidence)
    unique = {}
    for e in pool:
        unique.setdefault((e.document, e.page, e.line, e.quote), e)
    return list(unique.values())


def _clause_evidence(e: BidEvidence) -> list[BidEvidence]:
    """Split a quote into clauses; the cited line is the physical line within a multi-line quote."""
    physical_lines = e.quote.splitlines() or [e.quote]
    out = []
    for n, physical in enumerate(physical_lines, start=1):
        line_no = e.line if e.line else (n if len(physical_lines) > 1 else None)
        for clause in _CLAUSE_SPLIT.split(physical):
            clause = " ".join(clause.split())
            if clause:
                out.append(BidEvidence(document=e.document, page=e.page, quote=clause, line=line_no))
    return out


def _finding(vendor, category, severity, message, evidence, *, item_id=None, blocking=False, needs_estimate=False):
    ev = list(evidence)
    return AwardFinding(vendor=vendor, category=category, severity=severity, message=message, evidence=ev,
                        citations=[_cite(e) for e in ev], item_id=item_id, blocking=blocking, needs_estimate=needs_estimate)



# Commercial terms that change the buyer's risk. Any hit blocks an automatic award until a person accepts it
# (request.accepted_terms). Each finding cites the clause that triggered it.
_RISK_RULES: list[tuple[str, re.Pattern, str]] = [
    ("liability_cap", re.compile(
        r"\blimitation of liability\b|\blimit(?:s|ed|ing)?\b[^.;]{0,30}\bliabilit(?:y|ies)\b"
        r"|\bliabilit(?:y|ies)\b[^.;]{0,60}\b(?:limited|capped|shall not exceed|will not exceed|not to exceed|not exceed)\b"
        r"|\bcap(?:ped)?\b[^.;]{0,25}\bliabilit(?:y|ies)\b", re.I),
     "Limitation of liability"),
    ("consequential_damages", re.compile(
        r"\b(?:consequential|indirect|incidental|special|punitive)\b[^.;]{0,50}\b(?:damages|loss(?:es)?)\b[^.;]{0,0}", re.I),
     "Consequential/indirect damages position modified"),
    ("ld_change", re.compile(
        r"(?:\bliquidated damages\b|\bLDs?\b)[^.;]*\b(?:cap|capped|limit|limited|maximum|max|not exceed|sole|exclusive|waive[sd]?|"
        r"not apply|no longer|deleted|removed|excluded|reduced|in lieu)\b"
        r"|\b(?:no|without|waive[sd]?|delete[sd]?|remove[sd]?)\b[^.;]{0,30}(?:\bliquidated damages\b|\bLDs?\b)", re.I),
     "Liquidated damages changed or capped"),
    ("payment_condition", re.compile(
        r"\bcredit\s+(?:approval|check|review|application)\b|\bsubject to\b[^.;]{0,20}\bcredit\b"
        r"|\b(?:\d{1,3}(?:\.\d+)?\s*%|non-?refundable)\s+deposit\b|\bdeposit\b[^.;]{0,30}\b(?:required|due|before|prior to|upon|with)\b"
        r"|\b(?:required|requires)\b[^.;]{0,20}\bdeposit\b|\bpayment (?:in advance|before (?:shipment|delivery|release))\b"
        r"|\bprepay\w*|\bcash in advance\b|\bpay(?:ment)? in full (?:with|before|prior)\b", re.I),
     "Payment or credit condition"),
    ("buyer_terms_override", re.compile(
        r"\b(?:our|seller'?s|supplier'?s|vendor'?s|company'?s|contractor'?s)\s+(?:standard\s+|general\s+)?"
        r"(?:terms(?:\s+(?:and|&)\s+conditions)?|conditions\s+of\s+sale)\b[^.;]{0,50}\b(?:apply|applies|govern|governs|prevail|"
        r"supersede|control|take precedence|shall apply|will apply)\b"
        r"|\bsubject to\b[^.;]{0,15}\b(?:our|seller'?s|supplier'?s|vendor'?s)\s+(?:standard\s+)?(?:terms|conditions)\b"
        r"|\bin lieu of\b[^.;]{0,60}\b(?:terms|conditions|purchase order|contract|rfq|specification)\b"
        r"|\b(?:supersede|override|replace)s?\b[^.;]{0,50}\b(?:buyer'?s|purchaser'?s|customer'?s|your|purchase order|rfq)\b"
        r"|\bin place of\b[^.;]{0,30}\b(?:buyer'?s|your|purchaser'?s|customer'?s)\b", re.I),
     "Buyer terms replaced or overridden"),
    ("warranty_reduction", re.compile(
        r"\bwarrant\w*\b[^.;]{0,60}\b(?:reduced|shortened|parts only|materials only|excludes? (?:labou?r|installation|field service)|"
        r"limited to (?:the )?(?:repair|replacement|parts|materials)|void(?:ed)? if|does not cover|not cover)\b"
        r"|\bdisclaim\w*\b[^.;]{0,40}\bwarrant\w*|\bno (?:express )?warrant(?:y|ies)\b|\bas[- ]is\b"
        r"|\bin lieu of (?:all |any )?(?:other |express |implied )*warrant\w*", re.I),
     "Warranty reduced or disclaimed"),
]
_RISK_CATEGORIES = {c for c, _, _ in _RISK_RULES}
_CONSEQ_ACTION = re.compile(
    r"\b(?:waive[sd]?|exclud\w*|disclaim\w*|not (?:be )?liable|no liability|in no event|release[sd]?|not responsible|"
    r"limit\w*|shall not|will not)\b", re.I)
_MONEY_IN_TEXT = re.compile(r"(?:[$€£]|\b(?:usd|eur|gbp|cad)\b)\s*([\d][\d,]*(?:\.\d+)?)\s*(k|m|mm|million|thousand)?", re.I)
_PCT_OF_CONTRACT = re.compile(
    r"(\d+(?:\.\d+)?)\s*%\s*(?:of\s+(?:the\s+)?)?(?:total\s+|aggregate\s+)?(?:contract|order|purchase|po\b|price|value|fees?)", re.I)


def _cap_reaches_contract_value(clause: str, subtotal: Decimal) -> bool:
    """True only when the clause states a liability cap at or above the quoted contract value (no inference otherwise)."""
    m = _PCT_OF_CONTRACT.search(clause)
    if m:
        return Decimal(m.group(1)) >= 100
    m = _MONEY_IN_TEXT.search(clause)
    if m:
        amount = Decimal(m.group(1).replace(",", ""))
        amount *= {"k": 1000, "thousand": 1000, "m": 10**6, "mm": 10**6, "million": 10**6}.get((m.group(2) or "").lower(), 1)
        return amount >= subtotal
    return False


def _risk_term_hit(category: str, pattern: re.Pattern, clause: str, subtotal: Decimal) -> bool:
    if not pattern.search(clause):
        return False
    if category == "liability_cap":
        if re.search(r"\b(?:unlimited|uncapped|without limit)\b|\bnot (?:be )?limited\b", clause, re.I):
            return False
        return not _cap_reaches_contract_value(clause, subtotal)
    if category == "ld_change":
        # A stated cap at or above the customary 10% of contract value is the ordinary LD position (still reported by
        # the liquidated_damages finding); a smaller or unstated cap, a sole-remedy clause or a waiver changes buyer risk.
        pct = _PCT.search(clause)
        only_cap = re.search(r"\b(?:cap|capped|limit|limited|maximum|max|not exceed)\b", clause, re.I) and not re.search(
            r"\b(?:sole|exclusive|waive[sd]?|not apply|no longer|deleted|removed|excluded|reduced|in lieu|no liquidated|without)\b",
            clause, re.I)
        if only_cap and pct and Decimal(pct.group(1)) >= 10:
            return False
    if category == "consequential_damages":
        return bool(_CONSEQ_ACTION.search(clause))
    if category == "warranty_reduction" and re.search(r"\bas[- ]is\b", clause, re.I) and "warrant" not in clause.casefold():
        return False
    return True


def _scan_bid_text(bid: CommercialBid, requirements: dict[str, BidRequirement],
                   cell_status: dict[str, str], as_of: date | None = None,
                   freight_priced_by_buyer_basis: bool = False, common_basis: frozenset[str] = frozenset(),
                   package_id: str | None = None, alternates=()) -> tuple[list[AwardFinding], dict[str, AwardFinding], dict]:
    """Return findings, findings that qualify a priced requirement, and parsed warranty/LD facts."""
    findings: list[AwardFinding] = []
    conditions: dict[str, AwardFinding] = {}
    facts: dict = {}
    req_groups = {k: _groups(f"{k} {r.item}") for k, r in requirements.items()}
    firm_required = any(_FIRM_PRICE_REQUIRED.search(f"{r.item} {r.evidence.quote}") for r in requirements.values())
    seen: set[tuple] = set()

    def emit(cat, sev, msg, ev, *, mapped=None, blocking=False, estimate=False, also=()):
        key = (cat, ev.document, ev.page, ev.line, ev.quote)
        if key in seen:
            return
        seen.add(key)
        f = _finding(bid.vendor, cat, sev, msg, [ev], item_id=mapped, blocking=blocking, needs_estimate=estimate)
        findings.append(f)
        for item in (mapped, *also):
            if item:
                conditions.setdefault(item, f)

    own_line = {id(line.evidence): line.id for line in bid.lines}
    for source in _evidence_pool(bid):
        for ev in _clause_evidence(source):
            clause = ev.quote
            low = clause.casefold()
            if _pure_common_basis(clause, common_basis):
                continue  # the RFQ sets this basis and every firm bid agrees: nothing is unpriced
            mapped_to = next((k for k, g in req_groups.items() if g & _groups(clause)), None)
            handled_freight = False
            for cat, sev, pattern, message, blocking, estimate in _TEXT_RULES:
                m = pattern.search(clause)
                if not m:
                    continue
                if cat == "payment_terms" and m.group(1) and int(m.group(1)) < 20:
                    continue
                if cat == "liquidated_damages":
                    cap = _PCT.search(clause)
                    message = (f"Liquidated damages capped at {cap.group(1)}%: compare with buyer exposure"
                               if cap and re.search(r"cap|limit|max", clause, re.I)
                               else "Liquidated damages stated: confirm cap and trigger")
                    facts.setdefault("ld", []).append((message, ev))
                if cat == "freight_by_others":
                    handled_freight = True
                    mapped = next((k for k, g in req_groups.items() if "freight" in g), None)
                    if mapped and cell_status.get(mapped) in {"excluded", "silent"}:
                        continue  # already normalized as excluded and plugged
                    # Freight left to the buyer while the buyer basis wants delivered cost leaves the price unpriced.
                    emit(cat, sev, message, ev, mapped=mapped,
                         blocking=blocking or (not mapped and freight_priced_by_buyer_basis),
                         estimate=estimate and not mapped)
                    continue
                if cat == "escalation":
                    # Escalation with no cap or formula is open-ended exposure, and any escalation contradicts a buyer
                    # requirement for a firm or fixed price: either way the quote is not a firm price.
                    blocking = bool(_ESCALATION_UNCAPPED.search(clause) or firm_required)
                emit(cat, sev, message, ev, blocking=blocking, estimate=estimate)
            for risk_cat, risk_pattern, risk_label in _RISK_RULES:
                if _risk_term_hit(risk_cat, risk_pattern, clause, bid.quoted_subtotal):
                    emit(risk_cat, "high", f"{risk_label} needs acceptance by a person before award: \"{clause}\"",
                         ev, blocking=True)
            excluded_scope = _exclusion_text(clause)
            if (_EXCLUSION.search(excluded_scope) and not _NEGATED_EXCLUSION.search(excluded_scope)
                    and not handled_freight and not _pure_common_basis(excluded_scope, common_basis)):
                if "warrant" in excluded_scope.casefold():
                    emit("warranty_exclusion", "medium", "Warranty exclusion stated", ev)
                else:
                    # A clause can exclude several required items ("installation and commissioning").
                    excluded_groups = _groups(excluded_scope)
                    live = [k for k, g in req_groups.items()
                            if g & excluded_groups and cell_status.get(k) not in {"excluded", "silent"}]
                    covered = any(g & excluded_groups for g in req_groups.values())
                    if live:
                        # A carve-out inside a priced line's own text stays a high-risk condition; an exclusion stated
                        # elsewhere (general clauses, exclusion lists) leaves the required item unpriced.
                        stated_elsewhere = [k for k in live if own_line.get(id(source)) != k]
                        names = ", ".join(f"'{k}'" for k in live)
                        emit("hidden_exclusion", "high",
                             (f"Bid text excludes required item(s) {names} that the buyer requires: cost is unpriced"
                              if stated_elsewhere else
                              f"Hidden exclusion qualifies required item {names} priced as included"),
                             ev, mapped=live[0], also=live[1:], blocking=bool(stated_elsewhere), estimate=True)
                    elif not covered:
                        emit("hidden_exclusion", "high", "Exclusion of scope outside the buyer's list: cost is unpriced",
                             ev, estimate=True)
            agreement = _EXTERNAL_AGREEMENT.search(clause)
            if agreement and not _EXTERNAL_AGREEMENT_NEGATED.search(clause[:agreement.start()]):
                subject = clause[:agreement.start()]
                subject_groups = _groups(subject)
                external = [key for key, req in requirements.items()
                            if key == own_line.get(id(source)) or req_groups[key] & subject_groups
                            or req.item.casefold() in subject.casefold()]
                if not external:
                    emit("external_scope", "high", "Confirm which buyer scope is furnished under the separate agreement.",
                         ev, blocking=True, estimate=True)
                for key in external:
                    finding = _finding(bid.vendor, "external_scope", "high",
                                       f"{requirements[key].item}: confirm the cost and responsibility under the separate agreement.",
                                       [ev], item_id=key)
                    findings.append(finding)
                    conditions[key] = finding
            deferral_hit = False
            if (not agreement and _DEFERRAL.search(clause) and not _NEGATED_DEFERRAL.search(clause) and not _NEGATED_EXCLUSION.search(clause)
                    and "warrant" not in low and not handled_freight):
                # Whole-item deferral ("quoted separately", "at additional cost", "by the buyer's electrical contractor")
                # leaves a required item unpriced even when its line carries a price.
                deferred = [k for k, g in req_groups.items()
                            if g & _groups(clause) and cell_status.get(k) not in {"excluded", "silent"}]
                if deferred:
                    deferral_hit = True
                    names = ", ".join(f"'{k}'" for k in deferred)
                    emit("hidden_exclusion", "high",
                         f"Bid text defers required item(s) {names} (separately priced, optional or by others): cost is unpriced",
                         ev, mapped=deferred[0], also=deferred[1:], blocking=True, estimate=True)
            owner = None if (agreement or deferral_hit or handled_freight) else _other_scope_owner(clause, package_id)
            if owner is None and not (agreement or deferral_hit or handled_freight):
                owner = _conditional_inclusion(clause)
                if owner and owner[0] == "alternate" and _alternate_resolved(owner[1], bid, alternates, _groups(clause), _groups):
                    owner = None
            if owner is not None and not _NEGATED_DEFERRAL.search(clause) and "warrant" not in low:
                assigned = [k for k, g in req_groups.items()
                            if (g & _groups(clause) or requirements[k].item.casefold() in low or own_line.get(id(source)) == k)
                            and cell_status.get(k) not in {"excluded", "silent"}]
                if assigned:
                    kind, label = owner
                    if kind == "procurement":
                        where = f"a separate procurement ('{label}')"
                    elif kind == "alternate":
                        where = f"an add alternate that the buyer has not accepted ({label or 'unnumbered'})"
                    elif kind == "contract":
                        where = f"contract/PO '{label}'" + (f", which is not the buyer's package '{package_id}'" if package_id
                                 else " (no buyer package ID was supplied to compare it with)")
                    else:
                        where = f"'{label}'"
                    names = ", ".join(f"'{k}'" for k in assigned)
                    emit("external_scope", "high",
                         f"Required item(s) {names} are assigned to {where}: scope ownership and cost are unresolved",
                         ev, mapped=assigned[0], also=assigned[1:], blocking=True, estimate=True)
            if bid.terms is not None:
                for dim, state in _basis_claims(clause):
                    if getattr(bid.terms.basis, dim) != state:
                        emit("basis_mismatch", "high",
                             f"Bid text says {dim} is {state} but the structured basis records {dim} "
                             f"{getattr(bid.terms.basis, dim)}: delivered cost is unpriced or contradictory",
                             ev, blocking=True, estimate=True)
            if as_of is not None:
                for lapse, options in _clause_expiry_items(clause):
                    if bid.valid_through in options:
                        continue
                    note = (f" (ambiguous numeric date, read month-first; the other reading is "
                            f"{', '.join(str(d) for d in sorted(options - {lapse}))})") if len(options) > 1 else ""
                    if lapse < as_of:
                        emit("price_expired", "high",
                             f"Offer lapsed on {lapse}{note}, {(as_of - lapse).days} day(s) before the decision date: the price is not firm",
                             ev, blocking=True)
                    elif (lapse - as_of).days <= 14 or min(options) < as_of:
                        emit("price_expiring", "medium",
                             f"Offer lapses on {lapse}{note}, {(lapse - as_of).days} day(s) after the decision date; award in time or extend", ev)
            v = _SHORT_VALIDITY.search(clause)
            if v and int(v.group(1)) <= 30:
                emit("short_validity", "medium", f"Price valid only {v.group(1)} days: confirm issue date and extension to award", ev)
            w = _WARRANTY.search(clause)
            if w and "warranty" not in facts:
                start = _WARRANTY_START.search(clause)
                facts["warranty"] = (int(w.group(1)), start.group(1).casefold() if start else None, ev)
    if bid.terms and bid.terms.warranty and "warranty" not in facts:
        t = bid.terms.warranty
        facts["warranty"] = (t.months, " ".join(t.coverage_start.casefold().split()) or None, t.evidence)
    return findings, conditions, facts


def _to_request_currency(review: BidReview, request: BidLevelRequest, amount: Decimal) -> Decimal | None:
    if review.bid.currency == request.currency:
        return amount
    fx = review.converted_planning_subtotal
    return _planning_fx_amount(amount, fx.observation.units_per_source_unit) if fx else None


def _dedupe(evidence) -> list[BidEvidence]:
    return list({(x.document, x.page, x.line, x.quote): x for x in evidence}.values())


def _basis_contradictions(bid: CommercialBid) -> list[tuple[str, str, BidEvidence]]:
    """Clauses asserting a tax, duties or freight basis that the structured basis does not record."""
    if bid.terms is None:
        return []
    return [(dim, state, ev) for source in _evidence_pool(bid) for ev in _clause_evidence(source)
            for dim, state in _basis_claims(ev.quote) if getattr(bid.terms.basis, dim) != state]


def _lapsed_clause(bid: CommercialBid, as_of: date) -> list[tuple[date, BidEvidence]]:
    return [(d, e) for d, options, e in _clause_expiry_detail(bid)
            if d < as_of and bid.valid_through not in options]


def _clause_conflicts(bid: CommercialBid, as_of: date | None) -> list[tuple[date, frozenset[date], BidEvidence]]:
    """Clause dates that cannot be the structured valid_through (lapsed ones are reported as expiries)."""
    return [(d, options, e) for d, options, e in _clause_expiry_detail(bid)
            if bid.valid_through not in options and (as_of is None or d >= as_of)
            and e.quote != bid.validity_evidence.quote]


_ALTERNATE_LABEL = re.compile(r"^\s*(?:optional\s+alternate|alternate|optional)\s*:", re.I)


def _base_requirements(request: BidLevelRequest) -> dict[str, BidRequirement]:
    """Identify buyer-labeled alternates only when the source and every quoted line agree."""
    base_priced = {line.id for bid in request.bids for line in bid.lines if line.status != "alternate"}
    required = {}
    for item in request.requirements:
        excerpt = re.sub(rf"^\s*{re.escape(item.id)}\s*(?:\||:|[–—])\s*", "", item.evidence.quote, flags=re.I)
        if item.id in base_priced or not (_ALTERNATE_LABEL.match(item.item) and _ALTERNATE_LABEL.match(excerpt)):
            required[item.id] = item
    return required or {item.id: item for item in request.requirements}


def _alternate_decision(request: BidLevelRequest, bid: CommercialBid, item_id: str) -> AlternateDecision | None:
    matches = [decision for decision in request.alternates if decision.item_id == item_id
               and (decision.vendor is None or decision.vendor.casefold() == bid.vendor.casefold())]
    return next((decision for decision in matches if decision.vendor is not None), matches[0] if matches else None)


def _award(request: BidLevelRequest, reviews: list[BidReview], requirements: dict[str, BidRequirement],
           conflicts: dict[str, list[AwardFinding]], qualifications: dict[str, list[BidEvidence]]) -> AwardRecommendation:
    cur = request.currency
    by_vendor = {r.bid.vendor: r for r in reviews}
    common_basis = _common_basis_dims(request)
    text_reviews = {
        rv.bid.vendor: _scan_bid_text(
            rv.bid, requirements, {key: row.status for key, row in rv.rows.items()}, request.decision_as_of,
            bool(request.required_basis and request.required_basis.freight == "included"),
            common_basis, request.package_id, request.alternates)
        for rv in reviews
    }
    # Peer prices (request currency) for plugs: any bid's included, matched, non-mismatched line.
    peers: dict[str, list[tuple[Decimal, BidEvidence, str]]] = {k: [] for k in requirements}
    for rv in reviews:
        if (conflicts[rv.bid.vendor] or qualifications[rv.bid.vendor] or _lapsed_clause(rv.bid, request.decision_as_of)
                or _basis_contradictions(rv.bid)):
            continue
        for key in requirements:
            row = rv.rows[key]
            if key in text_reviews[rv.bid.vendor][1]:
                continue
            ln = row.line
            if (ln and ln.status == "included" and ln.extended_price is not None and row.matches_quantity_and_unit
                    and not (row.pricing_audit and row.pricing_audit.status == "mismatch")):
                amount = _to_request_currency(rv, request, ln.extended_price)
                if amount is not None:
                    peers[key].append((amount, ln.evidence, rv.bid.vendor))
    allowance = {a.item_id: a for a in request.allowances}

    rankings: list[AwardRanking] = []
    all_findings: list[AwardFinding] = []
    facts_by_vendor: dict[str, dict] = {}
    optimistic: dict[str, Decimal | None] = {}
    accepted_risk: dict[str, list[str]] = {}
    for rv in reviews:
        bid = rv.bid
        vendor = bid.vendor
        findings = list(conflicts[vendor])
        text_findings, conditions, facts = text_reviews[vendor]
        facts_by_vendor[vendor] = facts
        for f in text_findings:
            ok = next((t for t in request.accepted_terms
                       if t.vendor.casefold() == vendor.casefold() and t.category == f.category), None)
            if ok and f.blocking and f.category in _RISK_CATEGORIES:
                f.blocking, f.severity = False, "medium"
                f.message = f"Accepted by {ok.accepted_by}: {f.message}"
                accepted_risk.setdefault(vendor, []).append(f"{f.category} accepted by {ok.accepted_by}")
        findings += text_findings
        # arithmetic
        if rv.subtotal_difference:
            lines_ev = [r.line.evidence for r in rv.rows.values() if r.line and r.line.status == "included"]
            findings.append(_finding(vendor, "arithmetic", "high",
                f"Re-added line items = {rv.repriced_subtotal} but stated subtotal = {bid.quoted_subtotal} "
                f"(difference {rv.subtotal_difference}); leveled on the re-added lines",
                [bid.subtotal_evidence, *lines_ev[:3]], blocking=True))
        elif rv.repriced_subtotal is None:
            findings.append(_finding(vendor, "arithmetic", "high", "Included lines lack extended prices; subtotal cannot be re-added",
                                     [bid.subtotal_evidence], blocking=True, needs_estimate=True))
        for key, row in rv.rows.items():
            a = row.pricing_audit
            if a and a.status != "reconciled":
                findings.append(_finding(vendor, "arithmetic", "high", f"{key}: {a.reason}", a.evidence[:3], item_id=key, blocking=True))
        # validity
        days = (bid.valid_through - request.decision_as_of).days
        if days < 0:
            findings.append(_finding(vendor, "price_expired", "high",
                f"Price expired {-days} day(s) before the decision date ({bid.valid_through})", [bid.validity_evidence], blocking=True))
        elif days <= 14:
            findings.append(_finding(vendor, "price_expiring", "medium",
                f"Price expires {days} day(s) after the decision date ({bid.valid_through}); place the award in time or extend validity",
                [bid.validity_evidence]))
        # currency
        if bid.currency != cur:
            fx = rv.converted_planning_subtotal
            if fx:
                o = fx.observation
                fx_ev = BidEvidence(document=o.source, page=1,
                                    quote=f"{o.from_currency}->{o.to_currency} {o.units_per_source_unit} observed {o.observed_on}")
                findings.append(_finding(vendor, "fx", "medium",
                    f"Quoted in {bid.currency}; converted to {cur} at {o.units_per_source_unit}. FX movement is buyer risk until priced in {cur}",
                    [bid.subtotal_evidence, fx_ev]))
            else:
                findings.append(_finding(vendor, "fx", "high",
                    f"Quoted in {bid.currency}; no current sourced {bid.currency}->{cur} rate, so cost is not comparable",
                    [bid.subtotal_evidence], blocking=True, needs_estimate=True))
        if bid.terms:
            if bid.terms.pricing != "firm":
                findings.append(_finding(vendor, "price_condition", "high", f"Pricing is {bid.terms.pricing}, not firm",
                                         [bid.terms.pricing_evidence], blocking=True))
            if request.required_basis:
                for dim in ("tax", "freight", "duties"):
                    got, want = getattr(bid.terms.basis, dim), getattr(request.required_basis, dim)
                    if got != want:
                        findings.append(_finding(vendor, "basis_mismatch", "high",
                            f"{dim.capitalize()} is {got} but the buyer basis is {want}: delivered cost is unpriced",
                            [bid.terms.basis_evidence], blocking=True, needs_estimate=True))
        elif request.required_basis is not None:
            findings.append(_finding(vendor, "basis_mismatch", "high",
                                     "Provide a sourced tax, freight and duties basis matching the buyer's basis",
                                     [bid.subtotal_evidence], blocking=True))
        for q in qualifications[vendor]:
            if not any(q.quote == e.quote for f in findings if f.category in {"factory_slot", "price_condition"} for e in f.evidence):
                findings.append(_finding(vendor, "price_condition", "high", f'Conditional price wording: "{q.quote}"', [q], blocking=True))
        # normalize scope and plug gaps
        cells: list[ScopeCell] = []
        plug_total = Decimal(0)
        gaps: list[str] = []
        for key, req in requirements.items():
            row = rv.rows[key]
            ln = row.line
            amount = ln.extended_price if ln and ln.status == "included" else None
            cond = conditions.get(key)
            if cond and cond.category == "external_scope":
                cell = ScopeCell(item_id=key, status="conditional", bid_amount=amount, reason=cond.message)
                if row.status in {"excluded", "silent"} and key in allowance:
                    a = allowance[key]
                    cell.plug_amount, cell.plug_basis, cell.plug_sources = a.amount, "buyer_allowance", [a.evidence]
                    plug_total += a.amount
                else:
                    cond.blocking = True
                    cond.needs_estimate = True
                    cell.plug_basis = "needs_estimate"
                cells.append(cell)
                continue
            if row.status == "included" and row.matches_quantity_and_unit and amount is not None:
                if cond:
                    cells.append(ScopeCell(item_id=key, status="conditional", bid_amount=amount,
                                           reason=f"Priced as included but bid text qualifies it: {cond.message}"))
                else:
                    cells.append(ScopeCell(item_id=key, status="included", bid_amount=amount,
                                           reason="Priced; quantity and unit match the buyer scope"))
                continue
            if row.status == "included":
                reason = "Quoted quantity/unit differs from the buyer scope or the price is missing"
                findings.append(_finding(vendor, "scope_mismatch", "high", f"{req.item}: {reason.lower()}",
                                         [ln.evidence], item_id=key, blocking=True))
                cells.append(ScopeCell(item_id=key, status="conditional", reason=reason, bid_amount=amount))
                continue
            status = {"excluded": "excluded", "silent": "not_stated"}.get(row.status, "conditional")
            reason = {"excluded": "Bid text excludes this item", "not_stated": "Bid is silent on this item",
                      "conditional": f"Line is {row.status}; not part of the base price"}[status]
            cell = ScopeCell(item_id=key, status=status, reason=reason)
            if conflicts[vendor] or qualifications[vendor]:
                cells.append(cell)
                continue
            if key in allowance:
                a = allowance[key]
                cell.plug_amount, cell.plug_basis, cell.plug_sources = a.amount, "buyer_allowance", [a.evidence]
            else:
                pool = [p for p in peers[key] if p[2] != vendor]
                if pool:
                    cell.plug_amount = median(p[0] for p in pool)
                    cell.plug_basis = "sourced_peer"
                    cell.plug_sources = [p[1] for p in pool]
                else:
                    cell.plug_basis = "needs_estimate"
                    gaps.append(key)
            if cell.plug_amount is not None:
                plug_total += cell.plug_amount
            if status in {"excluded", "not_stated"}:
                how = {"buyer_allowance": "buyer allowance", "sourced_peer": "another bid's priced line",
                       "needs_estimate": "needs estimate"}[cell.plug_basis]
                findings.append(_finding(vendor, "scope_gap", "medium", f"{req.item}: {reason.lower()}; leveled with {how}",
                                         [ln.evidence] if ln else [bid.subtotal_evidence], item_id=key))
            if status == "conditional":
                findings.append(_finding(vendor, "conditional_scope", "high", f"{req.item}: line is {row.status}",
                                         [ln.evidence] if ln else [bid.subtotal_evidence], item_id=key))
            cells.append(cell)
        for cond in conditions.values():
            if cond not in findings:
                findings.append(cond)
        alt_total = Decimal(0)
        alt_applied: list[str] = []
        quoted_ids = {line.id for line in bid.lines}
        for item in request.requirements:
            if item.id in requirements or item.id in quoted_ids:
                continue
            decision = _alternate_decision(request, bid, item.id)
            if decision and decision.accepted:
                findings.append(_finding(vendor, "alternate", "high",
                    f"Alternate {item.id} is accepted by the buyer but missing from the bid",
                    [item.evidence, bid.subtotal_evidence], blocking=True, needs_estimate=True))
        for line in bid.lines:
            if line.status != "alternate" or line.id in requirements:
                continue
            d = _alternate_decision(request, bid, line.id)
            if d is not None and d.accepted:
                amt = _to_request_currency(rv, request, line.extended_price) if line.extended_price is not None else None
                if amt is None:
                    findings.append(_finding(vendor, "alternate", "high",
                        f"Alternate {line.id} is accepted by the buyer but has no comparable price: add it before ranking",
                        [line.evidence], item_id=None, blocking=True, needs_estimate=True))
                    continue
                signed = amt if d.direction == "add" else -amt
                alt_total += signed
                alt_applied.append(f"{line.id}: {'+' if signed >= 0 else '-'}{abs(signed)} ({d.direction}, accepted)")
                findings.append(_finding(vendor, "alternate", "low",
                    f"Accepted {d.direction} alternate {line.id} ({signed} {cur}) is included in the leveled total",
                    [line.evidence] + ([d.evidence] if d.evidence else [])))
            else:
                findings.append(_finding(vendor, "alternate", "low",
                    f"Alternate {line.id} is listed but not accepted by the buyer, so it is not added to the leveled total",
                    [line.evidence]))
        base = rv.repriced_subtotal
        base_conv = _to_request_currency(rv, request, base) if base is not None else None
        stated_conv = _to_request_currency(rv, request, bid.quoted_subtotal)
        cost = base_conv + plug_total + alt_total if base_conv is not None and not gaps and not conflicts[vendor] else None
        optimistic[vendor] = (min(base_conv, stated_conv) + plug_total + alt_total
                              if base_conv is not None and stated_conv is not None and not gaps else None)
        needs_est = [f"{g}: no sourced peer price or buyer allowance" for g in gaps] + \
                    [f"{f.category}: {f.message}" for f in findings if f.needs_estimate]
        rankings.append(AwardRanking(rank=0, vendor=vendor, currency=cur, stated_subtotal=bid.quoted_subtotal,
                                     repriced_subtotal=base, leveled_cost=cost, plug_total=plug_total, alternates_total=alt_total,
                                     alternates_applied=alt_applied, needs_estimate=needs_est,
                                     fx=rv.converted_planning_subtotal, scope=cells))
        all_findings += findings

    # cross-bid warranty / liquidated-damages differences
    warranties = {v: f["warranty"] for v, f in facts_by_vendor.items() if "warranty" in f}
    if len({w[0] for w in warranties.values()}) > 1:
        best = max(w[0] for w in warranties.values())
        for v, (months, start, ev) in sorted(warranties.items()):
            if months < best:
                all_findings.append(_finding(v, "warranty_difference", "medium",
                    f"Warranty {months} months vs {best} months offered by another bid"
                    + (f" (from {start})" if start else ""), [ev]))
    with_ld = [v for v, f in facts_by_vendor.items() if "ld" in f]
    if with_ld and len(with_ld) < len(reviews):
        for v in sorted(set(by_vendor) - set(with_ld)):
            all_findings.append(_finding(v, "ld_difference", "low",
                "No liquidated-damages position in the supplied text while other bids state one", [by_vendor[v].bid.subtotal_evidence]))
    by_rank = {r.vendor: r for r in rankings}
    for r in rankings:
        mine = [f for f in all_findings if f.vendor == r.vendor]
        r.risk_score = sum(_SEV[f.severity] for f in mine)
        r.blockers = sorted({f.message for f in mine if f.blocking})
        if r.leveled_cost is None and not r.blockers:
            r.blockers = ["Leveled cost cannot be completed: " + "; ".join(r.needs_estimate or ["amount missing"])]
        if len(rankings) == 1 and r.plug_total and not r.blockers:
            # With one bid there is no peer price, and a buyer allowance is a budget, not the bidder's offer.
            r.blockers = ["Required scope is carried only by a planning allowance or plug, not by the bidder's own "
                          "price; obtain a firm priced inclusion before award."]
        r.awardable = not r.blockers and r.leveled_cost is not None

    # TCO and NPV where cash-flow data exists (reuse the existing calculators)
    basis = "leveled_cost"
    if request.lifecycle_years and request.planning_discount and request.lifecycle_usage_basis:
        wacc = float(request.planning_discount.annual_rate)
        norm = lambda s: " ".join(s.casefold().split())
        inputs = []
        for r in rankings:
            rv = by_vendor[r.vendor]
            lc = rv.bid.terms.lifecycle if rv.bid.terms else None
            if lc and r.leveled_cost is not None and norm(lc.usage_basis) == norm(request.lifecycle_usage_basis):
                inputs.append(BidTCOInput(
                    vendor=r.vendor, capex_price=r.leveled_cost, currency=cur,
                    energy_consumption_kw=float(lc.annual_energy.amount),
                    annual_maintenance_cost=lc.annual_maintenance.amount + lc.annual_other_operation.amount,
                    spares_package_cost=lc.end_of_life.amount))
        if len(inputs) >= 2:
            # energy_consumption_kw carries the annual energy cost; rate/hours/load factor of 1 pass it through.
            params = TCOParameters(evaluation_years=request.lifecycle_years, annual_wacc=wacc, electricity_rate_per_kwh=1.0,
                                   annual_operating_hours=1.0, load_factor=1.0)
            for res in rank_bids_by_tco(inputs, params).results:
                by_rank[res.vendor].tco_total = res.total_tco
            if all(r.tco_total is not None for r in rankings if r.awardable):
                basis = "tco"
        npv_inputs = []
        for r in rankings:
            rv = by_vendor[r.vendor]
            if not conflicts[r.vendor] and rv.payment_cash_flow and rv.bid.currency == cur and rv.bid.quoted_subtotal and \
                    all(p.due_date >= request.decision_as_of for p in rv.payment_cash_flow):
                npv_inputs.append(BidCashFlowInput(
                    vendor=r.vendor, total_price=rv.bid.quoted_subtotal, currency=cur,
                    milestones=[PaymentMilestone(
                        label=p.due_date.isoformat(), percentage=float(p.subtotal_share / rv.bid.quoted_subtotal * 100),
                        month_offset=(p.due_date - request.decision_as_of).days / 30.4375) for p in rv.payment_cash_flow]))
        if npv_inputs:
            try:
                for res in compare_bid_cashflows(npv_inputs, wacc).results:
                    by_rank[res.vendor].npv_total = res.npv_total
            except ValueError:
                pass

    def cmp(r: AwardRanking) -> Decimal | None:
        return r.tco_total if basis == "tco" and r.tco_total is not None else r.leveled_cost

    rankings.sort(key=lambda r: (bool(qualifications[r.vendor]), cmp(r) is None, cmp(r) or Decimal(0),
                                 r.risk_score, r.vendor.casefold()))
    for i, r in enumerate(rankings, 1):
        r.rank = i
    cands = [r for r in rankings if r.awardable]
    pct = request.award_uncertainty_pct / 100
    clar = _clarifications(all_findings, rankings)
    findings_for = lambda v: [f for f in all_findings if f.vendor == v]
    blocking_ev = lambda r, n=4: _dedupe(e for f in findings_for(r.vendor) if f.blocking for e in f.evidence)[:n]

    def band(*rs: AwardRanking) -> Decimal:
        return ((cmp(rs[0]) or Decimal(0)) * pct + sum((r.plug_total for r in rs), Decimal(0)) / 4).quantize(_CENT)  # 25% of plugged scope is uncertain

    reasons: list[AwardReason] = []

    def add(text, evid):
        ev = _dedupe(evid)
        reasons.append(AwardReason(number=len(reasons) + 1, text=text, evidence=ev, citations=[_cite(x) for x in ev]))

    if not cands:
        conds = [f"{r.vendor}: {b}" for r in rankings for b in r.blockers]
        for r in rankings:
            add(f"{r.vendor} cannot be awarded: {'; '.join(r.blockers)}.", blocking_ev(r) or [by_vendor[r.vendor].bid.subtotal_evidence])
        return AwardRecommendation(
            decision="no_award_until_resolved", headline="No award until at least one bid is comparable, firm and complete.",
            no_award_conditions=conds, reasons=reasons, ranking=rankings, findings=all_findings, clarifications=clar,
            currency=cur, needs_human=True, needs_human_reasons=["No bid is comparable as submitted."],
            confidence=0.2, confidence_basis="No bid is awardable as submitted; the ranking is provisional.")

    low = min(cmp(r) for r in cands)
    near = [r for r in cands if cmp(r) - low <= band(next(x for x in cands if cmp(x) == low))]
    leader = min(near, key=lambda r: (r.risk_score, cmp(r), r.vendor.casefold()))
    others = [r for r in cands if r is not leader]
    runner = min(others, key=lambda r: (cmp(r), r.risk_score, r.vendor.casefold())) if others else None
    b = band(leader, *([runner] if runner else []))
    lead_cost = cmp(leader)
    blocked_cheaper = [r for r in rankings if not r.awardable and optimistic.get(r.vendor) is not None
                       and optimistic[r.vendor] < lead_cost - b]
    L = by_vendor[leader.vendor]
    if blocked_cheaper:
        conds = [f"{r.vendor}: {x}" for r in blocked_cheaper for x in r.blockers]
        for r in blocked_cheaper:
            if conflicts[r.vendor]:
                add(f"{r.vendor} reported a lower price than {leader.vendor}; reconcile its transcribed values before award.",
                    blocking_ev(r))
                continue
            add(f"{r.vendor} could be cheaper than the best awardable bid ({leader.vendor}, {lead_cost} {cur}): "
                f"at best {optimistic[r.vendor]} {cur}, more than the {b} {cur} uncertainty band below it, "
                f"but it is not comparable: {'; '.join(r.blockers)}.", blocking_ev(r))
        add(f"Fallback if they do not clear: {leader.vendor} at {lead_cost} {cur}.", [L.bid.subtotal_evidence])
        return AwardRecommendation(
            decision="no_award_until_resolved",
            headline=f"No award until {', '.join(r.vendor for r in blocked_cheaper)} clarify; fallback is {leader.vendor} at {lead_cost} {cur}.",
            runner_up=leader.vendor,
            runner_up_reason=f"{leader.vendor} is the lowest awardable leveled cost, but a cheaper bid may be valid after clarification.",
            no_award_conditions=conds, reasons=reasons, ranking=rankings, findings=all_findings, clarifications=clar,
            currency=cur, comparison_basis=basis, uncertainty_band=b, needs_human=True,
            needs_human_reasons=["Cheaper bid(s) not yet comparable: " + ", ".join(r.vendor for r in blocked_cheaper)],
            confidence=0.4, confidence_basis=f"A cheaper bid is blocked by {len(conds)} fixable issue(s); the award changes if they clear.")

    label = "TCO" if basis == "tco" else "leveled cost"
    cost_gap = cmp(runner) - lead_cost if runner else None
    within = runner is not None and abs(cost_gap) <= b
    # Too close to call: the two lowest totals are inside the decision band, or the gap is smaller than the amounts
    # still open (plugged scope, unpriced tax/freight/scope of unknown size).
    top = [r for r in (leader, runner) if r is not None]
    open_items = [f"{r.vendor}: {x}" for r in top for x in r.needs_estimate]
    open_items += [f"{r.vendor}: plugged scope {', '.join(c.item_id for c in r.scope if c.plug_amount is not None)} "
                   f"({r.plug_total} {cur})" for r in top if r.plug_total]
    open_amount = sum((r.plug_total for r in top), Decimal(0))
    unpriced_floor = (lead_cost * Decimal("0.05")).quantize(_CENT) if any(r.needs_estimate for r in top) else Decimal(0)
    if runner is not None and (within or abs(cost_gap) <= max(open_amount, unpriced_floor)):
        why = []
        if within:
            why.append(f"the gap to {runner.vendor} ({abs(cost_gap)} {cur}) is inside the {b} {cur} decision band "
                       f"({request.award_uncertainty_pct}% of cost plus a quarter of plugged scope)")
        elif runner is not None and abs(cost_gap) <= max(open_amount, unpriced_floor):
            why.append(f"the gap ({abs(cost_gap)} {cur}) is smaller than the open amounts "
                       f"({max(open_amount, unpriced_floor)} {cur}, including unpriced items of unknown size)")
        text = (f"Too close to call given open items: {leader.vendor} {lead_cost} {cur} vs {runner.vendor} {cmp(runner)} {cur}; "
                + "; ".join(why) + (". Open items: " + "; ".join(open_items) if open_items else "") + ".")
        add(text, [L.bid.subtotal_evidence, by_vendor[runner.vendor].bid.subtotal_evidence]
            + [e for f in all_findings if f.vendor in {r.vendor for r in top} and (f.needs_estimate or f.blocking)
               for e in f.evidence][:4])
        return AwardRecommendation(
            decision="no_award_until_resolved",
            headline=f"No award: too close to call given open items ({leader.vendor} vs {runner.vendor}).",
            runner_up=runner.vendor, runner_up_reason=f"{runner.vendor} is within the decision band of {leader.vendor}.",
            no_award_conditions=["Too close to call given open items: " + (", ".join(open_items) or "price gap inside the decision band")],
            reasons=reasons, ranking=rankings, findings=all_findings, clarifications=clar, currency=cur,
            comparison_basis=basis, cost_gap=cost_gap, uncertainty_band=b, needs_human=True,
            needs_human_reasons=["Too close to call given open items" + (": " + "; ".join(open_items) if open_items else "")
                                 + "; a person must decide on risk, commercial terms and open items."],
            confidence=0.4, confidence_basis="Price gap is inside the decision band or smaller than the open amounts; the ranking is not decisive.")
    plugs = [c for c in leader.scope if c.plug_amount is not None]
    lf = findings_for(leader.vendor)
    nh: list[str] = []
    if within:
        nh.append(f"Gap to {runner.vendor} ({cost_gap} {cur}) is within the uncertainty band ({b} {cur}); decide on risk and commercial terms.")
    if accepted_risk.get(leader.vendor):
        nh.append(f"{leader.vendor} carries risk terms accepted by a person: " + "; ".join(accepted_risk[leader.vendor]) + ".")
    carve_outs = [f for f in lf if f.category == "hidden_exclusion" and f.item_id]
    if carve_outs:
        nh.append(f"{leader.vendor}'s priced text carves out required scope ({'; '.join(f.item_id for f in carve_outs)}): "
                  "confirm the item is fully included before award.")
    if leader.needs_estimate:
        nh.append(f"{leader.vendor} has unpriced items needing estimate: {'; '.join(leader.needs_estimate)}.")
    if leader.plug_total:
        nh.append(f"{leader.vendor}'s leveled cost includes {leader.plug_total} {cur} of plugged scope that must be confirmed.")

    single = len(reviews) == 1
    if single:
        nh.append("Only one bid was supplied: there is no competitive price comparison. Confirm the price is reasonable "
                  "and that a single-bid award is acceptable.")
        add(f"Single bid from {leader.vendor}: {lead_cost} {cur} {label}. Scope, arithmetic, validity and clause checks "
            "found no blocking hold; no price ranking or lowest-price claim is possible.", [L.bid.subtotal_evidence])
    else:
        add(f"{leader.vendor} has the lowest comparable {label}: {lead_cost} {cur}"
            + (f" vs {runner.vendor} {cmp(runner)} {cur} (gap {cost_gap})" if runner else "") + ".",
            [L.bid.subtotal_evidence] + ([by_vendor[runner.vendor].bid.subtotal_evidence] if runner else []))
    inc = [c for c in leader.scope if c.status == "included"]
    txt = f"Scope: {len(inc)} of {len(leader.scope)} required items are priced as included by {leader.vendor}"
    if plugs:
        txt += "; gaps are plugged at " + ", ".join(f"{c.item_id}={c.plug_amount} ({c.plug_basis})" for c in plugs)
    add(txt + ".", [e for c in plugs for e in c.plug_sources] + [r.line.evidence for r in L.rows.values() if r.line][:3])
    add(f"Arithmetic: line items re-add to the stated subtotal {L.bid.quoted_subtotal} {L.bid.currency} with no unit x quantity mismatch.",
        [L.bid.subtotal_evidence])
    add(f"Validity: price is held through {L.bid.valid_through} ({(L.bid.valid_through - request.decision_as_of).days} days after the decision date).",
        [L.bid.validity_evidence])
    if leader.fx:
        o = leader.fx.observation
        add(f"Currency: converted {L.bid.currency} to {cur} at {o.units_per_source_unit} (source {o.source}, observed {o.observed_on}).",
            [L.bid.subtotal_evidence])
    if lf:
        add(f"Residual risk on {leader.vendor} (score {leader.risk_score}): " + "; ".join(f"{f.category} ({f.severity})" for f in lf[:5])
            + "; see clarifications.", [e for f in lf[:3] for e in f.evidence])
    else:
        add(f"No hidden exclusions, conditions or term differences found in the supplied text for {leader.vendor}.", [L.bid.subtotal_evidence])
    if leader.npv_total is not None:
        add(f"Payment-schedule NPV at the buyer discount rate: {leader.npv_total} {cur}.", [p.evidence for p in L.payment_cash_flow])
    for r in rankings:
        if r is not leader and not r.awardable:
            add(f"{r.vendor} was not recommended: {'; '.join(r.blockers)}.",
                blocking_ev(r, 3) or [by_vendor[r.vendor].bid.subtotal_evidence])
    if single:
        rr = "No other bid was supplied."
    elif runner is None:
        rr = "No other bid is awardable as submitted."
    elif cost_gap >= 0:
        rr = f"{runner.vendor} lost on {label}: {cmp(runner)} vs {lead_cost} {cur} (gap {cost_gap})."
    else:
        rr = (f"{runner.vendor} is cheaper by {-cost_gap} {cur}, within the uncertainty band, but carries more risk "
              f"(score {runner.risk_score} vs {leader.risk_score}).")
    high = sum(f.severity == "high" for f in lf)
    conf = 0.95 - 0.1 * min(len(plugs), 3) - 0.1 * high - (0.15 if within else 0) - (0.1 if leader.needs_estimate else 0) \
        - (0.1 if runner is None else 0)
    return AwardRecommendation(
        decision="noncompetitive_review" if single else "award", competitive=not single,
        headline=(f"Single bid from {leader.vendor} at {lead_cost} {cur}: no blocking scope or clause hold; "
                  "no price ranking is possible (human sign-off needed)." if single else
                  f"Recommend award to {leader.vendor} at {lead_cost} {cur} leveled (human sign-off needed)."),
        recommended_vendor=leader.vendor, runner_up=runner.vendor if runner else None, runner_up_reason=rr, reasons=reasons,
        ranking=rankings, findings=all_findings, clarifications=clar, currency=cur, comparison_basis=basis, cost_gap=cost_gap,
        uncertainty_band=b, needs_human=bool(nh), needs_human_reasons=nh,
        confidence=round(max(0.2, min(CONFIDENCE_CAP_UNSETTLED if nh else 0.95, conf)), 2),
        confidence_basis=(f"Start 0.95; {len(plugs)} plugged item(s), {high} high finding(s) on the leader"
                          + (", gap within the uncertainty band" if within else "") + (", unpriced gaps" if leader.needs_estimate else "")
                          + (", no runner-up" if runner is None else "") + f"; {sum(len(v) for v in clar.values())} open clarification(s)."))


_ASK = {
    "external_scope": "Confirm who contracts the required work and provide a priced inclusion or a sourced buyer allowance",
    "scope_gap": "Price the item or confirm who supplies it (a delivered price for freight)",
    "arithmetic": "Reconcile the arithmetic and re-issue a corrected price schedule",
    "price_expired": "Confirm the price in writing with a new validity date",
    "price_expiring": "Confirm validity covers the award and PO date, or extend it",
    "short_validity": "State the issue date and extend validity to the award date",
    "fx": "Quote in the buyer currency, or state the FX basis and when the rate is fixed",
    "price_condition": "Withdraw or price the stated condition so the quote is firm",
    "factory_slot": "Confirm a factory slot and delivery date without condition",
    "escalation": "State the escalation formula, index, cap and window, or hold the price firm",
    "hidden_exclusion": "Price the excluded scope or confirm who supplies it",
    "freight_by_others": "Provide a delivered price or a firm freight quote",
    "basis_mismatch": "Re-quote on the buyer tax, freight and duties basis",
    "scope_mismatch": "Confirm quantity, unit and price for the required item",
    "conditional_scope": "Confirm the qualified or alternate item as base scope with a firm price",
    "payment_terms": "Confirm payment terms and advance-payment security",
    "liquidated_damages": "Confirm the liquidated-damages cap and delay trigger against the buyer's contract",
    "ld_difference": "State the liquidated-damages position",
    "warranty_difference": "Confirm warranty length, start trigger and exclusions against the best offer",
    "warranty_exclusion": "Confirm or remove the warranty exclusion",
    "liability_cap": "Raise the liability cap to at least the contract value, or have a named person accept the cap",
    "consequential_damages": "Restore the buyer's consequential-damages position, or have a named person accept the waiver",
    "ld_change": "Restore the buyer's liquidated-damages terms, or have a named person accept the change",
    "payment_condition": "Remove the credit-approval or deposit condition, or have a named person accept it",
    "buyer_terms_override": "Withdraw the supplier's terms in lieu of the buyer's terms, or have a named person accept them",
    "warranty_reduction": "Restore the specified warranty, or have a named person accept the reduction",
}


def _clarifications(findings: list[AwardFinding], rankings: list[AwardRanking]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in findings:
        base = _ASK.get(f.category)
        if base:
            msg = f"{base}. Ref: {f.citations[0] if f.citations else f.message}"
            if msg not in out.setdefault(f.vendor, []):
                out[f.vendor].append(msg)
    for r in rankings:
        for item in r.needs_estimate:
            if ": no sourced peer" in item:
                msg = f"Provide a price for required item '{item.split(':')[0]}' (no sourced peer price or buyer allowance exists)"
                if msg not in out.setdefault(r.vendor, []):
                    out[r.vendor].append(msg)
    return out


@measured
def level_bids(request: BidLevelRequest) -> LeveledBids:
    """Audit itemized base bids and compare complete, same-basis prices. Plugs are estimates.

    One bid is accepted for scope and clause review; it gets the same holds and clarifications but no price ranking.
    """
    items = {item.id: item for item in request.requirements}
    if len(items) != len(request.requirements):
        raise ValueError("Required item IDs must be unique.")
    if len({bid.vendor.casefold() for bid in request.bids}) != len(request.bids):
        raise ValueError("Use a unique vendor label for each bid revision being compared.")

    reviews = []
    requirements = _base_requirements(request)
    commercial_mode = request.required_basis is not None or any(
        b.terms or any(line.status == "included" and (line.fixed_charge is not None or line.volume_discount is not None)
                       for line in b.lines)
        for b in request.bids
    )
    peers: dict[str, list[tuple[Money, BidEvidence]]] = {item: [] for item in requirements}
    qualifications_by_vendor = {}
    conflicts_by_vendor = {}
    for bid in request.bids:
        lines = {line.id: line for line in bid.lines}
        if len(lines) != len(bid.lines):
            raise ValueError(f"{bid.vendor} repeats an item ID.")
        included = [line.extended_price for line in bid.lines if line.status == "included"]
        calculated = sum(included, Decimal(0)) if all(price is not None for price in included) else None
        difference = calculated - bid.quoted_subtotal if calculated is not None else None
        conflicts = conflicts_by_vendor[bid.vendor] = _transcription_findings(bid, items, request.decision_as_of)
        holds = [finding.message for finding in conflicts]
        if difference is None:
            holds.append("Resolve missing extended prices before checking the subtotal.")
        elif difference:
            holds.append("Reconcile the re-added subtotal with the supplier's stated subtotal.")
        if bid.valid_through < request.decision_as_of:
            holds.append("Request refreshed bid validity.")
        for lapse, source in _lapsed_clause(bid, request.decision_as_of):
            holds.append(f"Offer lapsed on {lapse} ({source.document}, p. {source.page}): request refreshed bid validity.")
        if bid.currency != request.currency:
            holds.append(f"Confirm a bid on the requested {request.currency} currency basis.")
        extra = sorted(lines.keys() - items.keys())
        if extra:
            holds.append("Confirm non-required quoted items: " + ", ".join(extra))
        audits = {line.id: _line_pricing(line, items.get(line.id)) for line in bid.lines}
        for line_id, audit in audits.items():
            if audit is not None and audit.status != "reconciled":
                holds.append(f"{line_id}: {audit.reason}")
        if commercial_mode:
            if bid.terms is None:
                holds.append("Request a sourced tax, freight and duties basis and price conditions.")
            elif request.required_basis is None:
                holds.append("Choose a common buyer tax, freight and duties basis before comparison.")
            elif bid.terms.basis != request.required_basis:
                holds.append("Quoted tax, freight or duties basis does not match the buyer's basis.")
            if bid.terms is not None and bid.terms.pricing != "firm":
                holds.append("Confirm an unconditional quote price for the requested scope.")
            if bid.terms is not None and bid.terms.exclusions:
                holds.append("Review the sourced commercial exclusions before comparing award prices.")
        for dim, state, source in _basis_contradictions(bid):
            holds.append(f"Bid text says {dim} is {state} but the structured basis differs ({source.document}, p. {source.page}): {source.quote}")
        qualifications = qualifications_by_vendor[bid.vendor] = _pricing_qualifications(bid)
        if qualifications:
            holds.extend(
                f"Resolve apparent price condition before comparison ({source.document}, p. {source.page}): {source.quote}"
                for source in qualifications
            )
        rows = {}
        for key, item in items.items():
            offer = lines.get(key)
            matches = bool(offer and offer.quantity == item.quantity and _unit(offer.unit) == _unit(item.unit))
            cell = MatrixCell(status=offer.status if offer else "silent", line=offer,
                              matches_quantity_and_unit=matches, pricing_audit=audits.get(key))
            rows[key] = cell
            if key not in requirements:
                continue
            if not offer or offer.status != "included":
                holds.append(f"{item.item}: {cell.status}, confirm scope and price.")
            elif not matches:
                holds.append(f"{item.item}: resolve the offered quantity and unit.")
        # An individual price can look complete even if another required line
        # is missing. Only whole, comparable offers can anchor a planning plug.
        if not holds:
            for key in requirements:
                row = rows[key]
                offer = row.line
                if offer is not None and offer.extended_price is not None:
                    peers[key].append((offer.extended_price, offer.evidence))
        converted, fx_notes = _planning_fx(bid, request) if not conflicts else (None, [])
        flow, cash_notes = _payment_schedule(bid, request.decision_as_of)
        lifecycle, lifecycle_notes = _lifecycle(bid, request, not holds)
        cash_pv, life_pv, discount_notes = _discounted_planning(bid, request, flow, lifecycle, not holds)
        reviews.append(BidReview(bid=bid, rows=rows, repriced_subtotal=calculated,
                                 subtotal_difference=difference, comparable_subtotal=calculated if not holds else None,
                                 holds=holds, converted_planning_subtotal=converted, payment_cash_flow=flow,
                                 commercial_notes=fx_notes + cash_notes + lifecycle_notes + discount_notes,
                                 lifecycle_planning_total=lifecycle, discounted_cash_flow=cash_pv,
                                 discounted_lifecycle=life_pv))

    for review in reviews:
        if (qualifications_by_vendor[review.bid.vendor] or conflicts_by_vendor[review.bid.vendor]
                or review.subtotal_difference != 0
                or review.bid.currency != request.currency
                or review.bid.valid_through < request.decision_as_of
                or _lapsed_clause(review.bid, request.decision_as_of)
                or _basis_contradictions(review.bid)):
            continue
        base_rows = {key: review.rows[key] for key in requirements}
        if any(row.status in {"qualified", "alternate"} or (row.status == "included" and not row.matches_quantity_and_unit)
               for row in base_rows.values()):
            continue
        if any(line.id not in items for line in review.bid.lines):
            continue
        if commercial_mode and (request.required_basis is None or review.bid.terms is None
                                or review.bid.terms.basis != request.required_basis or review.bid.terms.pricing != "firm"
                                or review.bid.terms.exclusions):
            continue
        if any(row.pricing_audit and row.pricing_audit.status != "reconciled" for row in review.rows.values()):
            continue
        missing = [key for key, row in base_rows.items() if row.status in {"excluded", "silent"}]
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
    award = _award(request, reviews, requirements, conflicts_by_vendor, qualifications_by_vendor)
    quoted = sorted(review.bid.quoted_subtotal for review in reviews if review.bid.currency == request.currency)
    if len(quoted) >= 2 and len(quoted) == len(reviews):
        low, second = quoted[:2]
        gap = second - low
        award.quoted_subtotal_gap = gap
        if second:
            award.quoted_subtotal_gap_pct = (100 * gap / second).quantize(Decimal("0.1"))
        if low:
            award.quoted_subtotal_gap_pct_of_low = (100 * gap / low).quantize(Decimal("0.1"))
    if award.decision == "award":
        needs_human.append("A named buyer must sign off before award.")
    awardable = sorted((rank for rank in award.ranking if rank.awardable),
                       key=lambda rank: (rank.leveled_cost, rank.vendor.casefold()))
    return LeveledBids(
        requirements=request.requirements, reviews=reviews,
        decision_as_of=request.decision_as_of,
        comparable_vendors_by_price=[r.bid.vendor for r in comparable],
        awardable_vendors_by_price=[rank.vendor for rank in awardable],
        confidence=round(min(clean / len(reviews), award.confidence), 3),
        confidence_basis=(
            f"{clean}/{len(reviews)} bids reconcile arithmetic, currency, validity and required scope without a hold, "
            f"limited by the award confidence ({award.confidence}); "
            "the price comparison applies only to the comparable subset."
        ),
        needs_human=needs_human + [f"Award: {m}" for m in (award.needs_human_reasons if award else [])],
        award=award,
        limitations=[
            "Award reasoning is deterministic and cites only transcribed bid text, buyer allowances and sourced FX; gaps without a sourced plug are marked needs estimate, never invented. Risk scores rank findings, they are not priced.",
            "Prices are transcribed evidence, not offers. Without a buyer and supplier basis only itemized subtotals are compared; no tax jurisdiction or freight charges are inferred.",
            "Dated payment shares apply to the quoted subtotal only. Sourced exchange conversions are planning estimates and cannot qualify a foreign-currency bid.",
            "Nominal lifecycle requires a common usage basis and all cost categories. Optional present values use sourced buyer discount assumptions and full dated payment schedules; neither view models escalation or ranks awards.",
            "Planning plugs are medians of prices from at least two complete, comparable bids and cannot qualify a bid for award.",
            "Volume schedules apply only to an exact buyer/quote quantity on an all-units line basis. Fixed charges are not discounted; final extensions use half-even cent rounding.",
            "No technical compliance, delivery date or vendor pre-qualification is assessed here.",
            *(["A single bid supports scope, clause and arithmetic review only; no price ranking or competitiveness claim is made."]
              if len(request.bids) == 1 else []),
        ],
    )


# =============================================================================
# T7.3: Cash-Flow / NPV Comparison Across Payment Milestones & WACC
# =============================================================================

class MilestoneCashFlow(BaseModel):
    label: str
    percentage: float
    month_offset: float
    nominal_amount: Decimal
    present_value: Decimal


class BidCashFlowInput(BaseModel):
    vendor: Text
    total_price: Money
    currency: Currency
    milestones: Annotated[list[PaymentMilestone], Field(min_length=1)]

    @model_validator(mode="after")
    def require_cash_flow_milestones(self):
        for m in self.milestones:
            if m.label is None or m.percentage is None or m.month_offset is None:
                raise ValueError("Cash-flow milestones need label, percentage and month_offset.")
        return self


class CashFlowNPVResult(BaseModel):
    vendor: str
    currency: str
    annual_wacc: float
    nominal_total: Decimal
    npv_total: Decimal
    financing_delta: Decimal
    weighted_avg_payment_month: float
    milestones: list[MilestoneCashFlow]


class CashFlowComparisonResult(BaseModel):
    annual_wacc: float
    results: list[CashFlowNPVResult]
    ranked_vendors_by_npv: list[str]


def compute_cashflow_npv(
    bid: BidCashFlowInput,
    annual_wacc: float,
) -> CashFlowNPVResult:
    """Discount a bid's milestone payment schedule to present value using annual WACC."""
    if annual_wacc < 0 or annual_wacc >= 1.0:
        raise ValueError("annual_wacc must be in [0.0, 1.0).")
    total_pct = sum(m.percentage for m in bid.milestones)
    if abs(total_pct - 100.0) > 0.05:
        raise ValueError(f"{bid.vendor} payment milestones sum to {total_pct:.2f}%, expected 100%.")

    rows: list[MilestoneCashFlow] = []
    npv_sum = Decimal("0")
    weighted_months = 0.0

    for m in bid.milestones:
        frac = Decimal(str(m.percentage)) / Decimal("100")
        nominal = (bid.total_price * frac).quantize(Decimal("0.01"))
        discount_factor = (1.0 + annual_wacc) ** (m.month_offset / 12.0)
        pv = (nominal / Decimal(str(discount_factor))).quantize(Decimal("0.01"))
        npv_sum += pv
        weighted_months += (m.percentage / 100.0) * m.month_offset
        rows.append(MilestoneCashFlow(
            label=m.label,
            percentage=m.percentage,
            month_offset=m.month_offset,
            nominal_amount=nominal,
            present_value=pv,
        ))

    return CashFlowNPVResult(
        vendor=bid.vendor,
        currency=bid.currency,
        annual_wacc=annual_wacc,
        nominal_total=bid.total_price,
        npv_total=npv_sum,
        financing_delta=bid.total_price - npv_sum,
        weighted_avg_payment_month=round(weighted_months, 2),
        milestones=rows,
    )


def compare_bid_cashflows(
    bids: list[BidCashFlowInput],
    annual_wacc: float,
) -> CashFlowComparisonResult:
    """Compare competing bids on an NPV-adjusted cash-flow basis."""
    if not bids:
        raise ValueError("Supply at least one bid for cash-flow comparison.")
    currencies = {b.currency for b in bids}
    if len(currencies) > 1:
        raise ValueError(f"All bids must share one currency for cash-flow comparison; got {sorted(currencies)}.")
    results = [compute_cashflow_npv(b, annual_wacc) for b in bids]
    ranked = sorted(results, key=lambda r: (r.npv_total, r.vendor.casefold()))
    return CashFlowComparisonResult(
        annual_wacc=annual_wacc,
        results=results,
        ranked_vendors_by_npv=[r.vendor for r in ranked],
    )


# =============================================================================
# T7.10: Total Cost of Ownership (TCO) with Loss Capitalization, Energy, Maint & Spares
# =============================================================================

class TCOParameters(BaseModel):
    evaluation_years: Annotated[int, Field(ge=1, le=50)] = 15
    annual_wacc: Annotated[float, Field(ge=0.0, lt=1.0)] = 0.08
    no_load_loss_capitalization_per_kw: Annotated[float, Field(ge=0.0)] = 0.0
    load_loss_capitalization_per_kw: Annotated[float, Field(ge=0.0)] = 0.0
    electricity_rate_per_kwh: Annotated[float, Field(ge=0.0)] = 0.0
    annual_operating_hours: Annotated[float, Field(ge=0.0, le=8784.0)] = 8760.0
    load_factor: Annotated[float, Field(ge=0.0, le=1.0)] = 0.75


class BidTCOInput(BaseModel):
    vendor: Text
    capex_price: Money
    currency: Currency
    no_load_loss_kw: Annotated[float, Field(ge=0.0)] = 0.0
    load_loss_kw: Annotated[float, Field(ge=0.0)] = 0.0
    energy_consumption_kw: Annotated[float, Field(ge=0.0)] = 0.0
    annual_maintenance_cost: Money = Decimal("0")
    spares_package_cost: Money = Decimal("0")
    installation_and_freight_cost: Money = Decimal("0")


class BidTCOResult(BaseModel):
    vendor: str
    currency: str
    capex_component: Decimal
    loss_capitalization_cost: Decimal
    pv_energy_cost: Decimal
    pv_maintenance_cost: Decimal
    spares_and_ancillary_cost: Decimal
    total_tco: Decimal
    delta_vs_lowest: Decimal = Decimal("0")


class TCOComparisonResult(BaseModel):
    parameters: TCOParameters
    results: list[BidTCOResult]
    ranked_vendors_by_tco: list[str]
    lowest_tco_vendor: str


def _annuity_pv_factor(years: int, rate: float) -> float:
    if rate == 0.0:
        return float(years)
    return (1.0 - (1.0 + rate) ** (-years)) / rate


def compute_bid_tco(bid: BidTCOInput, params: TCOParameters) -> BidTCOResult:
    """Compute present-value Total Cost of Ownership including $/kW loss capitalization."""
    loss_cap = Decimal(str(
        bid.no_load_loss_kw * params.no_load_loss_capitalization_per_kw
        + bid.load_loss_kw * params.load_loss_capitalization_per_kw
    )).quantize(Decimal("0.01"))

    pv_factor = Decimal(str(_annuity_pv_factor(params.evaluation_years, params.annual_wacc)))
    annual_energy = Decimal(str(
        bid.energy_consumption_kw * params.annual_operating_hours * params.load_factor * params.electricity_rate_per_kwh
    ))
    pv_energy = (annual_energy * pv_factor).quantize(Decimal("0.01"))
    pv_maint = (bid.annual_maintenance_cost * pv_factor).quantize(Decimal("0.01"))
    ancillary = (bid.spares_package_cost + bid.installation_and_freight_cost).quantize(Decimal("0.01"))
    total = (bid.capex_price + loss_cap + pv_energy + pv_maint + ancillary).quantize(Decimal("0.01"))

    return BidTCOResult(
        vendor=bid.vendor,
        currency=bid.currency,
        capex_component=bid.capex_price,
        loss_capitalization_cost=loss_cap,
        pv_energy_cost=pv_energy,
        pv_maintenance_cost=pv_maint,
        spares_and_ancillary_cost=ancillary,
        total_tco=total,
    )


def rank_bids_by_tco(bids: list[BidTCOInput], params: TCOParameters) -> TCOComparisonResult:
    """Evaluate and rank competing bids by Total Cost of Ownership."""
    if not bids:
        raise ValueError("Supply at least one bid for TCO ranking.")
    currencies = {b.currency for b in bids}
    if len(currencies) > 1:
        raise ValueError(f"All bids must share one currency for TCO comparison; got {sorted(currencies)}.")
    results = [compute_bid_tco(b, params) for b in bids]
    min_tco = min(r.total_tco for r in results)
    for r in results:
        r.delta_vs_lowest = (r.total_tco - min_tco).quantize(Decimal("0.01"))
    ranked = sorted(results, key=lambda r: (r.total_tco, r.vendor.casefold()))
    return TCOComparisonResult(
        parameters=params,
        results=results,
        ranked_vendors_by_tco=[r.vendor for r in ranked],
        lowest_tco_vendor=ranked[0].vendor,
    )


# =============================================================================
# T7.11: Warranty Duration, Start-Trigger & Exclusion Comparison
# =============================================================================

WarrantyStartTrigger = Literal[
    "shipment",
    "delivery",
    "commissioning",
    "beneficial_use",
    "substantial_completion",
    "unknown",
]


class WarrantyTerms(BaseModel):
    vendor: Text
    duration_months: Annotated[int, Field(ge=0)]
    start_trigger: WarrantyStartTrigger = "unknown"
    max_shelf_life_months: Annotated[int, Field(ge=0)] | None = None
    includes_labor: bool = True
    includes_parts: bool = True
    includes_travel_freight: bool = False
    exclusions: list[str] = Field(default_factory=list)
    response_sla_hours: int | None = None
    evidence: BidEvidence | None = None


class WarrantyBenchmarkBasis(BaseModel):
    required_duration_months: Annotated[int, Field(ge=1)] = 12
    preferred_start_trigger: WarrantyStartTrigger = "commissioning"
    project_storage_delay_months: Annotated[int, Field(ge=0)] = 0
    require_labor: bool = True
    require_parts: bool = True
    disallowed_exclusions: list[str] = Field(default_factory=list)


class WarrantyReview(BaseModel):
    vendor: str
    stated_duration_months: int
    start_trigger: WarrantyStartTrigger
    effective_operating_months: int
    meets_duration: bool
    gap_months: int
    missing_coverage: list[str] = Field(default_factory=list)
    flagged_exclusions: list[str] = Field(default_factory=list)
    holds: list[str] = Field(default_factory=list)
    compliant: bool


class WarrantyComparisonResult(BaseModel):
    basis: WarrantyBenchmarkBasis
    reviews: list[WarrantyReview]
    compliant_vendors: list[str]
    ranked_vendors_by_coverage: list[str]


def compare_warranties(
    warranties: list[WarrantyTerms],
    basis: WarrantyBenchmarkBasis,
) -> WarrantyComparisonResult:
    """Compare vendor warranties normalizing for start-trigger, site storage delay, and exclusions."""
    reviews: list[WarrantyReview] = []
    disallowed = [d.strip().lower() for d in basis.disallowed_exclusions if d.strip()]

    for w in warranties:
        # If warranty starts at shipment or delivery, site storage/installation consumes operating warranty
        if w.start_trigger in {"shipment", "delivery"}:
            effective = max(0, w.duration_months - basis.project_storage_delay_months)
        elif w.start_trigger == "unknown":
            effective = max(0, w.duration_months - basis.project_storage_delay_months)
        else:
            effective = w.duration_months

        if w.max_shelf_life_months is not None and w.start_trigger in {"commissioning", "beneficial_use", "substantial_completion"}:
            # e.g., "12 months from commissioning or 18 months from shipment, whichever is earlier"
            cap_operating = max(0, w.max_shelf_life_months - basis.project_storage_delay_months)
            effective = min(effective, cap_operating)

        gap = max(0, basis.required_duration_months - effective)
        meets_duration = effective >= basis.required_duration_months

        missing_cov: list[str] = []
        if basis.require_labor and not w.includes_labor:
            missing_cov.append("labor")
        if basis.require_parts and not w.includes_parts:
            missing_cov.append("parts")

        flagged_excl = [
            excl for excl in w.exclusions
            if any(bad in excl.lower() for bad in disallowed)
        ]

        holds: list[str] = []
        if w.start_trigger == "unknown":
            holds.append("Confirm warranty start trigger.")
        if not meets_duration:
            holds.append(f"Effective operating warranty ({effective} mo) is {gap} mo below required {basis.required_duration_months} mo.")
        if missing_cov:
            holds.append(f"Warranty excludes required coverage: {', '.join(missing_cov)}.")
        if flagged_excl:
            holds.append(f"Disallowed warranty exclusions present: {'; '.join(flagged_excl)}.")

        reviews.append(WarrantyReview(
            vendor=w.vendor,
            stated_duration_months=w.duration_months,
            start_trigger=w.start_trigger,
            effective_operating_months=effective,
            meets_duration=meets_duration,
            gap_months=gap,
            missing_coverage=missing_cov,
            flagged_exclusions=flagged_excl,
            holds=holds,
            compliant=not holds,
        ))

    ranked = sorted(
        reviews,
        key=lambda r: (not r.compliant, -r.effective_operating_months, len(r.holds), r.vendor.casefold()),
    )
    return WarrantyComparisonResult(
        basis=basis,
        reviews=reviews,
        compliant_vendors=[r.vendor for r in reviews if r.compliant],
        ranked_vendors_by_coverage=[r.vendor for r in ranked],
    )


# =============================================================================
# T7.1 Adapter: Build CommercialBid from ExtractedCommercialTerms
# =============================================================================

def build_bid_from_extracted_terms(
    terms: ExtractedCommercialTerms,
    *,
    default_valid_through: date | None = None,
) -> CommercialBid:
    """Convert ExtractedCommercialTerms into a CommercialBid for `level_bids`."""
    if not terms.vendor:
        raise ValueError("ExtractedCommercialTerms is missing vendor.")
    if not terms.currency:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing currency.")
    if terms.quoted_subtotal is None:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing quoted_subtotal.")
    valid_dt = terms.valid_through or default_valid_through
    if valid_dt is None:
        raise ValueError(f"{terms.vendor}: ExtractedCommercialTerms is missing valid_through.")

    doc_ev = BidEvidence(
        document=terms.document,
        page=1,
        quote=f"Vendor: {terms.vendor}; Currency: {terms.currency}; Subtotal: {terms.quoted_subtotal}",
    )
    val_ev = BidEvidence(
        document=terms.document,
        page=1,
        quote=f"Valid through: {valid_dt.isoformat()}",
    )
    bid_lines: list[BidLine] = []
    for ln in terms.lines:
        bid_lines.append(BidLine(
            id=ln.item_id,
            status=ln.status,
            quantity=ln.quantity,
            unit=ln.unit,
            extended_price=ln.extended_price,
            evidence=BidEvidence(document=terms.document, page=1, quote=ln.quote),
        ))

    return CommercialBid(
        vendor=terms.vendor,
        currency=terms.currency,
        quoted_subtotal=terms.quoted_subtotal,
        subtotal_evidence=doc_ev,
        valid_through=valid_dt,
        validity_evidence=val_ev,
        lines=bid_lines,
    )
