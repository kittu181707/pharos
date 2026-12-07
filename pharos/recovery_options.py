"""Select quote sets for a joint handoff without stacking mutually exclusive offers."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Literal, TypedDict

from .schedule import ReadyDate


class QuotePrice(TypedDict):
    amount: float
    currency: str
    source: str


class QuoteValidity(TypedDict):
    valid_until: str
    decision_as_of: str | None
    source: str
    status: Literal["current", "expired", "needs_as_of"]


@dataclass(frozen=True)
class ExpediteQuote:
    id: str
    line: str
    description: str
    best: ReadyDate
    conservative: ReadyDate
    price: QuotePrice | None
    validity: QuoteValidity | None = None


def _choose(groups: list[list[ExpediteQuote]], base_prices: list[QuotePrice | None]) -> list[tuple[ExpediteQuote, ...]]:
    """Retain the best candidate on each quoted currency basis and any unresolved basis."""
    def priority(quote: ExpediteQuote) -> tuple:
        return (len(quote.best.open_conditions), quote.price["amount"] if quote.price else 0,
                quote.conservative.week, quote.best.week, quote.id)

    choices: list[tuple[ExpediteQuote, ...]] = []
    base_currency = {price["currency"] for price in base_prices if price}
    currencies = {q.price["currency"] for group in groups for q in group if q.price}
    if all(base_prices) and len(base_currency) <= 1:
        for currency in sorted(base_currency or currencies):
            same = [[q for q in group if q.price and q.price["currency"] == currency] for group in groups]
            if all(same):
                choices.append(tuple(min(group, key=priority) for group in same))

    # Preserve an unresolved challenger so a known quote cannot win simply
    # because the alternative's price or currency basis was incomplete.
    by_certainty = [min(group, key=lambda q: (len(q.best.open_conditions), q.conservative.week, q.id))
                    for group in groups]
    if not all(base_prices) or len(base_currency) > 1:
        choices.append(tuple(by_certainty))
    else:
        unresolved = None
        for index, group in enumerate(groups):
            other_currencies = base_currency | {
                q.price["currency"] for i, q in enumerate(by_certainty) if q.price and i != index
            }
            for quote in group:
                if quote.price is None or len(other_currencies | {quote.price["currency"]}) > 1:
                    candidate = list(by_certainty)
                    candidate[index] = quote
                    if unresolved is None or sum(len(q.best.open_conditions) for q in candidate) < sum(
                        len(q.best.open_conditions) for q in unresolved
                    ):
                        unresolved = candidate
        if unresolved is not None:
            choices.append(tuple(unresolved))
    return choices


def plan_quote_sets(
    baseline: dict[str, int],
    quotes: list[ExpediteQuote],
    target_handoff: int | None,
    *,
    fixed_ready: tuple[int, int] | None = None,
    base_prices: list[QuotePrice | None] | None = None,
) -> list[tuple[ExpediteQuote, ...]]:
    """Find plans for the target and earliest handoff, on firm and conditional dates.

    Each line can use at most one quote. At a fixed deadline, lines with enough
    slack need no expedite and each remaining line can be priced independently.
    The caller supplies the substitute's fixed dates separately from expediteable
    lines. Input prices are incremental and must use a common currency basis.
    """
    by_line: dict[str, list[ExpediteQuote]] = defaultdict(list)
    for quote in sorted(quotes, key=lambda q: q.id):
        if quote.line in baseline and quote.best.week < baseline[quote.line]:
            by_line[quote.line].append(quote)
    if not by_line:
        return []

    candidates: dict[tuple[str, ...], tuple[ExpediteQuote, ...]] = {}
    for bound in ("firm", "conservative", "best"):
        def date(quote: ExpediteQuote) -> int:
            return quote.best.week if bound == "best" else quote.conservative.week

        usable = {
            line: [q for q in group if bound != "firm" or not q.best.open_conditions]
            for line, group in by_line.items()
        }
        fixed = fixed_ready[0 if bound == "best" else 1] if fixed_ready else 0
        earliest = max([fixed] + [
            min([week] + [date(q) for q in usable.get(line, [])]) for line, week in baseline.items()
        ])
        for cutoff in dict.fromkeys([target_handoff, earliest]):
            if cutoff is None or cutoff < fixed:
                continue
            groups = [[q for q in usable.get(line, []) if date(q) <= cutoff]
                      for line, week in sorted(baseline.items()) if week > cutoff]
            if not groups or not all(groups):
                continue
            for bundle in _choose(groups, base_prices or []):
                candidates[tuple(q.id for q in bundle)] = bundle
    return list(candidates.values())
