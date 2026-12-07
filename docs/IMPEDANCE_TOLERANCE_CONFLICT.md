# Conflicting transformer impedance tolerances

A buyer specification may repeat the same nominal impedance while attaching two different inline relative percentage tolerances. Previously, the first tolerance controlled. For example, 6.00% was accepted against nominal 5.75% when ±7.5% appeared before ±1%, although the tighter clause ends at 5.8075%.

The deterministic submittal evaluator now reports a conflict and retains both source quotes, independently of clause order. It does not pick the first, narrower, or more convenient band. Even a value inside both bands does not resolve which clause is issued. Repeating the same parsed tolerance or the nominal without another explicit tolerance does not constitute a conflict.

This regression checks an existing supported inline form, using local reproducible examples. It is not a general contractual tolerance interpreter and does not establish resolution of absolute percentage-point units, decimal-comma tolerances, standalone or footnoted bands, asymmetric ranges, or conflicting clause authority. Obtain clarification before establishing an acceptance band.
