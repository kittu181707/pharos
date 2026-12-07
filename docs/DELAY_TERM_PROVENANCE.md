# Disputed delay terms

When the uploaded schedule contains a delay term, recovery does not silently replace it with a different term supplied in either `project_facts.delay_cost_per_week` or `project_facts.schedule.delay_cost_per_week`. A conflict with the uploaded term withholds penalties, net benefit, ROI, and cost-range results. It names the conflicting sources for reconciliation and withholds any recommendation to commit recovery spend. The schedule still reports the modeled dates and whether they meet the target: a disputed financial term is not a changed handoff date.

An identical caller value does not change the calculation. The caller-facts path remains supported when no uploaded term is provided. To clear a dispute, remove the conflicting caller input or align it to the controlling document; use a revised uploaded schedule to change the documented term.

The local regression checks a USD 25,000 weekly term due week 91 versus a USD 60,000 caller term due week 88. With completion moving from week 92 to 90 and a USD 30,000 premium, the latter previously changed the modeled net from negative USD 5,000 to positive USD 90,000. It also covers different currencies and rate structures. These scenarios do not establish which contract is enforceable, who signed it, or the amount legally owed.
