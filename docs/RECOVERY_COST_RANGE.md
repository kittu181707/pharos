# Recovery: sourced cost range scenario

A standalone structured expedite option in `schedule.options` can supply a
`cost_range` alongside its explicit quote `id` and `source`. The source must
cite the same offer and location, including its current validity and cost bounds.
Matching the citation only links caller claims; it does not authenticate the
quote, establish that it is executable, or verify that the assumption is true.

```json
{
  "id": "expedite-order-1",
  "type": "expedite",
  "line": "order-1",
  "new_week": 42,
  "new_week_conservative": 45,
  "source": "Supplier quote Q1 rev 2 p3",
  "valid_until": "2027-01-10",
  "cost_range": {
    "quote_id": "expedite-order-1",
    "currency": "USD",
    "source": "Supplier quote Q1 rev 2 p3",
    "scope": "full_incremental_cost",
    "low": "9000.01",
    "high": "25000.02",
    "assumption": "Includes production and delivery at either modeled date; assumes normal handling."
  }
}
```

Supply the decision as-of date and an applicable named contractual delay term.
The option must not have a fixed or malformed premium, separate scope review,
open conditions, or conflicting or unconfirmed quote validity. Bounds must
be nonnegative, ordered and in the delay term currency; amounts use at most
12 integral and two fractional digits. Currency conversion, substitutions,
bundles and separate components are not modeled. The tool does not infer a
cost range from documents or replace a conflicting price with a range.

`delay_exposure.cost_range_scenario` preserves the caller-supplied endpoints,
citation, and assumption. For each of the existing best and conservative
completion scenarios independently, it reports gross avoided delay exposure
minus the high cost as the lower net endpoint, and minus the low cost as the
upper endpoint. The endpoint numbers are exact decimal strings. The same cost
bounds are assumed applicable at both dates, not a forecast or probability.
If an applicable exposure exists but the range is not admissible, the nested
diagnostic reports `needs_data` without endpoints. Expired offers and unknown
completion milestones do not produce a cost-range calculation.

No range changes the firm incremental cost, scalar net benefit or ROI, rank,
buyer action, award eligibility, or commitments. A sourced fixed-price quote
is still needed for a priced recommendation.
