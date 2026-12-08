"""Level one recovery offer against the buyer's required scope."""

import hashlib
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, ClassVar, Literal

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

    review_owner: ClassVar[str] = "buyer_procurement"

    def review_signals(self):
        out = []
        silent = sum(f.status == "silent" for f in self.findings)
        if silent:
            out.append(("missing_evidence", f"{silent} required scope item(s) are not addressed by the quote."))
        open_rows = sum(f.status in {"excluded", "qualified"} for f in self.findings)
        if open_rows:
            out.append(("hold", f"{open_rows} required scope item(s) are excluded or qualified."))
        if self.unmatched_offers:
            out.append(("hold", f"{len(self.unmatched_offers)} supplier scope row(s) match no required item."))
        if self.base_price is None:
            out.append(("missing_evidence", "No documented base premium."))
        return out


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


# =============================================================================
# T7.1: Arbitrary Quotation Text / Table Commercial Term Extraction Adapter
# =============================================================================

class ExtractedMilestone(BaseModel):
    label: str
    percentage: float
    month_offset: float | None = None
    raw: str


class ExtractedCommercialLine(BaseModel):
    line_number: int
    item_id: str
    description: str
    quantity: Decimal | None = None
    unit: str | None = None
    unit_price: Decimal | None = None
    extended_price: Decimal | None = None
    status: Literal["included", "excluded", "qualified", "alternate"] = "included"
    quote: str


class ExtractedCommercialTerms(BaseModel):
    vendor: str | None = None
    document: str
    sha256: str
    currency: str | None = None
    quoted_subtotal: Decimal | None = None
    valid_through: date | None = None
    incoterm: str | None = None
    payment_terms_raw: str | None = None
    payment_milestones: list[ExtractedMilestone] = Field(default_factory=list)
    warranty_months: int | None = None
    warranty_trigger: str | None = None
    warranty_raw: str | None = None
    lines: list[ExtractedCommercialLine] = Field(default_factory=list)
    unparsed_lines: list[str] = Field(default_factory=list)
    needs_human: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)


_MONEY_RE = re.compile(r"(?:USD|EUR|GBP|AED|SAR|INR|SGD|CAD|AUD)?\s*[\$\€\£]?\s*([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{1,2})?|[0-9]+(?:\.[0-9]{1,2})?)")
_CURRENCY_CODE_RE = re.compile(r"\b(USD|EUR|GBP|AED|SAR|INR|SGD|CAD|AUD)\b")
_INCOTERM_RE = re.compile(r"\b(EXW|FCA|FAS|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)\b", re.I)
_MILESTONE_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%\s*([^,;]+)", re.I)
_WARRANTY_RE = re.compile(
    r"(\d{1,3})\s*(?:months?|mos?\.?)\s*(?:from|after|upon)?\s*(commissioning|shipment|delivery|beneficial\s+use|substantial\s+completion)?",
    re.I,
)


def _parse_decimal(raw: str) -> Decimal | None:
    m = _MONEY_RE.search(raw.strip())
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def _parse_date_flexible(raw: str) -> date | None:
    s = raw.strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d-%b-%Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", s)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            return None
    return None


def _guess_month_offset(label: str) -> float | None:
    low = label.lower()
    if any(k in low for k in ("po", "order", "advance", "award", "signing", "down")):
        return 0.0
    if any(k in low for k in ("drawing", "submittal", "engineering")):
        return 1.0
    if any(k in low for k in ("fat", "factory test", "witness")):
        return 4.0
    if any(k in low for k in ("ship", "dispatch", "ex-works", "fob")):
        return 5.0
    if any(k in low for k in ("deliver", "site", "arrival")):
        return 6.0
    if any(k in low for k in ("commission", "sat", "handover", "acceptance", "beneficial")):
        return 7.0
    if "retention" in low:
        return 12.0
    m = re.search(r"net\s*(\d+)", low)
    if m:
        return round(int(m.group(1)) / 30.0, 2)
    return None


def _normalize_line_status(raw: str) -> Literal["included", "excluded", "qualified", "alternate"]:
    low = (raw or "").strip().lower()
    if any(k in low for k in ("excl", "not incl", "by others", "omitted")):
        return "excluded"
    if any(k in low for k in ("qual", "clarif", "subject to", "tbd")):
        return "qualified"
    if any(k in low for k in ("alt", "option", "substitute")):
        return "alternate"
    return "included"


def extract_commercial_terms(
    text: str,
    *,
    document: str = "quote.txt",
    vendor_hint: str | None = None,
) -> ExtractedCommercialTerms:
    """Extract structured commercial terms and line-item tables from arbitrary quotation text."""
    digest = hashlib.sha256(text.encode()).hexdigest()
    vendor = vendor_hint
    currency: str | None = None
    subtotal: Decimal | None = None
    valid_through: date | None = None
    incoterm: str | None = None
    payment_raw: str | None = None
    milestones: list[ExtractedMilestone] = []
    warranty_months: int | None = None
    warranty_trigger: str | None = None
    warranty_raw: str | None = None
    lines: list[ExtractedCommercialLine] = []
    unparsed: list[str] = []

    raw_lines = text.splitlines()
    table_header: list[str] | None = None

    for idx, raw_line in enumerate(raw_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue

        # 1. Pipe-delimited table row
        if "|" in stripped and stripped.count("|") >= 2:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r"[-:\s]+", c) for c in cells if c):
                continue
            joined_low = " ".join(cells).lower()
            if table_header is None and any(h in joined_low for h in ("item", "description", "qty", "quantity", "price", "amount")):
                table_header = [c.lower() for c in cells]
                continue
            if len(cells) >= 3:
                item_id = cells[0] or f"line-{idx}"
                desc = cells[1] if len(cells) > 1 else item_id
                qty = _parse_decimal(cells[2]) if len(cells) > 2 else None
                unit = cells[3] if len(cells) > 3 and cells[3] and not _MONEY_RE.fullmatch(cells[3]) else "each"
                ext_price = _parse_decimal(cells[-1])
                unit_price = _parse_decimal(cells[-2]) if len(cells) >= 5 else None
                if ext_price is None and len(cells) >= 2:
                    ext_price = _parse_decimal(cells[-2])
                status_cell = cells[-1] if any(k in cells[-1].lower() for k in ("incl", "excl", "qual", "alt", "by others")) else ""
                if status_cell and len(cells) >= 2:
                    ext_price = _parse_decimal(cells[-2])
                status = _normalize_line_status(status_cell or joined_low)
                lines.append(ExtractedCommercialLine(
                    line_number=idx, item_id=item_id, description=desc,
                    quantity=qty, unit=unit, unit_price=unit_price, extended_price=ext_price,
                    status=status, quote=stripped,
                ))
                continue

        # 2. Key: Value metadata lines
        if ":" in stripped:
            key, _, val = stripped.partition(":")
            k_low = key.strip().lower()
            v_str = val.strip()
            if k_low in {"vendor", "supplier", "bidder", "company"} and not vendor:
                vendor = v_str
                continue
            if k_low in {"currency", "curr"} and not currency:
                cm = _CURRENCY_CODE_RE.search(v_str.upper())
                if cm:
                    currency = cm.group(1)
                continue
            if k_low in {"subtotal", "quoted subtotal", "total", "total price", "bid total", "base price"}:
                cm = _CURRENCY_CODE_RE.search(v_str.upper())
                if cm and not currency:
                    currency = cm.group(1)
                parsed_amt = _parse_decimal(v_str)
                if parsed_amt is not None:
                    subtotal = parsed_amt
                continue
            if k_low in {"valid through", "validity", "valid until", "quote expiry", "expiration"}:
                dt = _parse_date_flexible(v_str)
                if dt:
                    valid_through = dt
                continue
            if k_low in {"incoterm", "incoterms", "delivery terms", "shipping terms"}:
                im = _INCOTERM_RE.search(v_str)
                if im:
                    incoterm = im.group(1).upper()
                continue
            if k_low in {"payment terms", "payment", "milestones", "payment schedule"}:
                payment_raw = v_str
                for pm in _MILESTONE_RE.finditer(v_str):
                    lbl = pm.group(2).strip()
                    milestones.append(ExtractedMilestone(
                        label=lbl, percentage=float(pm.group(1)),
                        month_offset=_guess_month_offset(lbl), raw=pm.group(0).strip(),
                    ))
                continue
            if k_low in {"warranty", "warranty terms"}:
                warranty_raw = v_str
                wm = _WARRANTY_RE.search(v_str)
                if wm:
                    warranty_months = int(wm.group(1))
                    if wm.group(2):
                        warranty_trigger = re.sub(r"\s+", "_", wm.group(2).strip().lower())
                continue

        # Fallback inline currency / incoterm detection
        if currency is None:
            cm = _CURRENCY_CODE_RE.search(stripped.upper())
            if cm:
                currency = cm.group(1)
        if incoterm is None:
            im = _INCOTERM_RE.search(stripped)
            if im:
                incoterm = im.group(1).upper()

    if subtotal is None and lines:
        priced = [ln.extended_price for ln in lines if ln.status == "included" and ln.extended_price is not None]
        if priced:
            subtotal = sum(priced, Decimal(0))

    needs_human: list[str] = []
    if not vendor:
        needs_human.append("Confirm vendor name.")
    if not currency:
        needs_human.append("Confirm quote currency.")
    if subtotal is None:
        needs_human.append("Confirm quoted subtotal.")
    if valid_through is None:
        needs_human.append("Confirm bid validity date.")
    if not lines:
        needs_human.append("No itemized commercial table rows were parsed.")

    captured = sum(x is not None for x in (vendor, currency, subtotal, valid_through)) + (1 if lines else 0)
    confidence = round(captured / 5.0, 3)

    return ExtractedCommercialTerms(
        vendor=vendor,
        document=document,
        sha256=digest,
        currency=currency,
        quoted_subtotal=subtotal,
        valid_through=valid_through,
        incoterm=incoterm,
        payment_terms_raw=payment_raw,
        payment_milestones=milestones,
        warranty_months=warranty_months,
        warranty_trigger=warranty_trigger,
        warranty_raw=warranty_raw,
        lines=lines,
        unparsed_lines=unparsed,
        needs_human=needs_human,
        confidence=confidence,
    )
