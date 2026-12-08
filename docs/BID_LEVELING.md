# Bid leveling and award recommendation

`level_bids` audits itemized prices against the buyer's required scope.
`comparable_vendors_by_price` orders bids by comparable itemized subtotal and may
include bids with commercial award blockers. `awardable_vendors_by_price` orders
commercially cleared bids by leveled cost. Use `award.decision` to check for a
decision-wide hold and `award.recommended_vendor` for the recommendation.

## What the award block contains

| Field | Meaning |
| --- | --- |
| `decision` | `award`, or `no_award_until_resolved` when bids are not comparable or a cheaper bid is blocked by fixable issues |
| `recommended_vendor`, `runner_up`, `runner_up_reason` | winner and why the next bid lost |
| `reasons[]` | numbered; each carries `evidence` (document / page / line / quote) and rendered `citations` |
| `ranking[]` | per bid: `leveled_cost` (request currency), `plug_total`, `needs_estimate`, `risk_score`, `blockers`, `awardable`, optional `tco_total` / `npv_total`, and `scope[]` |
| `scope[]` | per required item: `included`, `excluded`, `not_stated` or `conditional`, with a plug amount and `plug_basis` = `sourced_peer`, `buyer_allowance` or `needs_estimate` |
| `findings[]` | hidden exclusions and conditions with severity, `blocking` flag and citations |
| `clarifications` | questions to send to each bidder, each quoting the source clause |
| `confidence`, `confidence_basis`, `needs_human`, `needs_human_reasons`, `uncertainty_band`, `cost_gap` | calibration and hand-off |

## How it works

1. **Normalize scope.** An excluded or silent item is plugged with the median of other
   bids' priced, quantity/unit-matched lines (converted with sourced FX) or with a
   buyer `allowances` entry. With neither, the item is `needs_estimate` and the bid has no
   leveled cost. A priced line whose own text carves scope out ("excludes startup of ...") is
   `conditional`.
2. **Scan bid text** (every evidence quote plus optional `bids[].clauses[]`): freight by others /
   ex-works, exclusions, factory-slot conditions (blocking), escalation, short validity
   ("valid 15 days"), advance payments (20%+), liquidated-damages caps, warranty length
   differences. Findings cite `document`, `page` and `line` (`line` is optional on evidence; it
   is derived for multi-line quotes).
3. **Arithmetic.** Re-added subtotal vs stated subtotal (leveled on the re-added lines), unit x
   quantity and volume tiers (existing audit). A mismatch is blocking.
4. **Currency.** Foreign bids use the cited `fx_observations`; no current rate means blocked.
5. **TCO and NPV.** When `lifecycle_years`, `lifecycle_usage_basis`, `planning_discount` and bid
   lifecycle terms exist, `rank_bids_by_tco` is used and the comparison basis becomes `tco`.
   Dated payment schedules feed `compare_bid_cashflows` for `npv_total`.
6. **Decide.** Among awardable bids, take those within the uncertainty band of the cheapest
   and prefer lower risk score. If a blocked bid could, once clarified, beat the leader by more
   than the band, the decision is `no_award_until_resolved`. `needs_human` is set when the gap
   to the runner-up is inside the band, or the winner carries plugs or unpriced items.
   Band = `award_uncertainty_pct` (default 3%) of the cheapest cost + 25% of plugged scope.

## Worked example

Four required items (switchgear, delivery, commissioning/testing, training), USD buyer,
decision date 2026-12-08, EUR/USD 1.08 (ECB, 2026-12-05):

| Bid | Stated | What the estimator finds | Leveled (USD) |
| --- | --- | --- | --- |
| Apex | 445,000 | Clean; LD capped at 10%, 24 months warranty | 445,000 |
| Brix | 455,000 | Freight by others (plugged), training silent (plugged), "excludes startup of protection relays" on commissioning (p. 2, l. 17) | 468,860 |
| Cobalt | 460,000 EUR | FX, "valid 15 days", copper escalation, 12 month warranty | 496,800 |
| Delta | 446,000 | Lines re-add to 452,000 (arithmetic error) | blocked |
| Echo | 441,000 | Price expired 2026-12-01; 30% advance payment | blocked |

Result: **award Apex**. Brix is the runner-up and lost by 23,860 on leveled cost. Delta and Echo are
not recommended and each receives a clarification quoting the offending line. If Echo
were refreshed at a materially lower price the output would switch to
`no_award_until_resolved` with Apex as the fallback. Backward compatibility: request fields
`allowances`, `award_uncertainty_pct` and `bids[].clauses` are optional additions.

## Expert holds (too close to call, risk terms, alternates)

- Too close to call: when the two lowest leveled totals are within the decision band (`award_uncertainty_pct`, default 3%, plus a quarter of plugged scope), or the gap is smaller than the plugged or unpriced amounts, the award is held ("Too close to call given open items") and the open items are named.
- Risk-changing terms block an automatic award until a named person accepts them (`accepted_terms`): liability caps below contract value, consequential-damages waivers, liquidated-damages waivers/caps below 10%, credit-approval or deposit conditions, supplier terms in lieu of the buyer's, and warranty reductions. Each finding cites the clause.
- Alternates: bid lines with status `alternate` are added to (or deducted from) the leveled total only when `alternates` records the buyer's acceptance (`direction` add or deduct); otherwise they are listed and not added.
