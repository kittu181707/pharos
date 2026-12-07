# Recovery quotes with unmatched supplier scope

`level_recovery_quote` compares stated supplier scope IDs to the buyer's
required IDs. An unmatched supplier row does not satisfy buyer scope or enter
the leveled incremental total. Previously an unmatched qualification could
disappear: a synthetic offer listed freight as included and a separate
`freight-surcharge` line as qualified, yet produced a clean price. Now the
review retains the original row, source and any proposed add-on in
`unmatched_offers`, issues a review hold, and withholds the leveled total.

The hold distinguishes extra included work (check its basis in the base price),
qualifications (resolve the condition and impact), and exclusions (check the
effect on required scope and any charge). The recovery planner carries the
supplier's cited source into the option's open conditions. Required-scope
coverage still measures the buyer's requirements only, so full coverage does
not override an unmatched-row hold.

The tool does not infer that the ID is a typo, substitute, harmless optional
item, or separate award line. Confirm the scope and commercial basis against
the original quote before comparing. This is a structured-input check; it does
not authenticate supplier statements, interpret every qualification in a
document, or authorize an award.
