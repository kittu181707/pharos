# Native logistics threshold conflicts

A project limit is a decision boundary, not a nominal rating. For a 3,000 kg
gross lift, quoted freight elevator limits of 3,001 kg and 2,999 kg are not
interchangeable. Previously the native field resolver collapsed the two because
they were within its general 0.2% nominal-value deduplication band. The first
quote then controlled the screen and recovery results.

For native elevator capacity, slab loading limit, door width and height,
overhead clearance, and cooling capacity, only floating-point unit-conversion
roundoff is ignored. Distinct normalized limits mark the field as conflicting,
retain both source quotes and values, and prevent the screen and recovery tools
from issuing a conclusion for that constraint. This is an abstention, not a
finding that the equipment fails or a selection of the more favorable quote.
Equivalent mixed-unit values can still corroborate a result; the existing
nominal tolerance for non-limit fields is unchanged.

The synthetic regressions cover valid values on either side of all six
boundaries, both conflict orders, quote provenance, mixed-unit equivalence and
preserved nominal rating deduplication. This does not identify the correct
route, opening, or site load limit, alter scanner coverage, or independently
authenticate documents. It does not change the handling or gross-lift input
resolvers, which describe the load rather than a project limit.
