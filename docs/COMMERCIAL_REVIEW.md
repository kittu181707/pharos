# Commercial review and recovery

## Quote intake: preserve evidence before leveling

Run `uv run --locked python -m pharos.bid_documents quotation.pdf` locally to review price, validity, payment, warranty, freight/tax and exclusion snippets. Results keep source hashes and page numbers, disclose missing native text, and mark OCR-only snippets for human comparison with the original. This is a review tool, not general-purpose item or pricing extraction. It does not make incomplete quotations executable or clear scope based on OCR.

For expedited offers, the existing preview accepts explicitly labeled terms in lines or two-column pipe text. It withholds the draft if it detects material qualifications outside captured conditions, repeated terms, or relevant terms from quoted/forwarded history. Review the original before case import. This does not parse arbitrary negotiations or decide whether a reply is legally binding.

## Bid leveling

The existing `level_bids` operation accepts up to 50 bids. Supply directly comparable item requirements and source passages, plus optional unit price when the quote actually gives one. The engine reconciles quantity × unit price and re-adds only included base rows. It does not convert inches, feet and metres into each other or guess quantities, optional scope, or a supplier's pricing mechanism.

### Mixed and volume-based prices

A sourced `fixed_charge` is added separately to the variable line price, or may document an explicit fixed-only item. A `volume_discount` must use the explicit `all_units_in_this_line` basis and strictly increasing minimum quantities. Each threshold carries its own evidence and chooses exactly one replacement unit price or percentage off the stated base unit rate. The highest eligible tier applies to the **variable** price only; it never discounts the fixed charge. A tier is not applied to a different quote quantity or unit. The audit shows which tier and source were used and reconciles the cent-rounded extension; it does not fill in an extension the vendor did not quote.

Do not use this model for cumulative vendor spend, multi-line package quantities, or marginal/block pricing. Even a reconciled line cannot enter award-price comparison absent a firm quote, matching commercial basis, complete scope, current validity, consistent currency, and reconciliation with the supplier's stated extension and overall subtotal.

Commercial basis is opt-in for legacy requests. When any bid supplies commercial terms or the buyer specifies a `required_basis`, request all three sourced tax, freight and duties treatments (`included`, `excluded`, or `not_applicable`) and a genuine firm price. A mismatched or missing basis, conditional price or separately captured exclusion holds award-price comparison. These are scope/basis labels, not calculated tax obligations. Named warranty coverage start, period in months and exclusions stay visible separately; they do not clear engineering or qualification findings.

Optional dated payments are percentages of the quoted subtotal. Exact shares must add to 100%; deterministic cent allocation preserves the subtotal. This is a schedule of transcribed cash flows, not proof of payment or a forecast of tax, interest or cash commitments.

Optional lifecycle scenarios require a buyer horizon and common utilization basis, and a comparable bid with documented annual maintenance, energy, other operating, and end-of-life costs. Use an explicitly sourced zero rather than omitting a category. The result is initial quoted cost plus named annual costs × years plus end-of-life cost. It assumes constant nominal cost and excludes discounting, escalation or external projections. It is not included in the price ranking.

### FX reference observations

```sh
uv run --locked python -m pharos.bid_fx --xml eurofxref-daily.xml --to USD --from EUR GBP
# Or retrieve the fixed public ECB daily endpoint without transmitting bid details:
uv run --locked python -m pharos.bid_fx --live --to USD --from EUR GBP
```

Apply the output `fx_observations` to the bid request. The cross-rate uses reference units per EUR and cites the common publication date and source. The buyer may set a maximum observation age; future/stale values and conflicting latest rates cannot be used. Converted subtotals are planning only and never qualify a foreign-currency bid. The [ECB notes](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.eu.html) explicitly discourage using the rates for transactions. If the endpoint is inaccessible, use the saved official XML; local inputs are identified by their content hash.

## Recovery clarification and exposure

For a supplier with no documented start-relative lead time, the next question asks for a committed on-site date or a cited lead time and its trigger. A claim that an item is in stock does not establish arrival. Preserve the original sealed Round 2 report; subsequent replays are regressions, not fresh blind tests.

`delay_cost_per_week` may use a sourced single named completion milestone with one of:

- `flat_uncapped_per_late_week`: `amount`.
- `flat_capped_per_late_week`: `amount` and total `cap`.
- `tiered_per_late_week`: two or more `tiers`, each with an inclusive `through_late_week` and `amount_per_week`; the final tier is open-ended (null). A total `cap` is optional.

All terms require the contractual due week, currency and citation. Tiers apply marginally, and fractional late weeks are prorated. Avoided exposure is calculated as baseline penalty less scenario penalty, so a cap applies to both before their difference. Net values require full incremental cost on the same currency basis. Modelled exposure is conditional on solution dates and approvals. Unmapped milestones and incomparable currencies stay on hold.

## Not independently established

No autonomous bid award, comprehensive multi-layout bid table extraction, legal validation of contract language, independent estimator or procurement-manager evaluation, automatic supplier inbox monitoring, multi-milestone penalty aggregation or observed real-world procurement recovery. Synthetic exercise of dozens of bids is a scale sanity check, not evidence that dozens of unstructured real bids can be automatically normalized.

### Supplier quote revisions (local review)

`pharos.supplier_replies.reassess_supplier_reply` compares one previously reviewed expedite
excerpt and one newly supplied raw reply. Pass the buyer's receipt dates, the decision
date, and the prior quote ID. The reply must state `Revision of: <quote ID>`,
`PO line: <line ID>`, and `Quote status: Replacement` or `Quote status: Withdrawn`.
A replacement must repeat the four accepted terms: on-site readiness, incremental
expedite premium, quote expiry, and conditions. The result cites original reply lines
and hashes both excerpts; changes compare delivery ranges, premium and currency,
expiry, and conditions. Linked, incomplete, conditional, expired, or ambiguous replies
suppress reliance on the old offer pending review. A wrong-line or unidentified
reply does not reassess it. Withdrawal has no replacement candidate. Multiple
same-day messages require manual ordering. The function does not authenticate the
sender or receipt dates, save revisions, alter case state, monitor mail, contact a
supplier, or promote a quote into an award; confirmation and case import remain separate.
