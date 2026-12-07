# Model review: competing quantities in a citation

Pharos's optional model can propose a source-backed **review lead** for a
missing field. A valid page and verbatim line are necessary but not
sufficient: the line also needs to isolate the proposed field and value.

The numeric alias fallback previously counted only occurrences of the
provider's selected unit. An authentic line such as “Total thermal
dissipation: 5.2 kW; standby configuration: 1250 W.” could therefore attach
5.2 kW as a review lead even though the same citation included a second
same-dimension figure. The fallback now counts compatible quantity units for
apparent power, impedance, thermal dissipation and lead/dispatch time. It
rejects competing entries in the cited line even if they use different units
or appear to be duplicate conversions. Other dimensions, such as apparent
power on a thermal-loss line, do not trigger this rule. A reviewer resolves
which source quantity applies.

Existing deterministic facts remain authoritative. A clean quote may attach
a `needs_review` candidate only; a rejected quote or unavailable provider
leaves the field missing and does not change the comparison. Cached
responses are revalidated, and the cache policy version changed so old
entries cannot skip the new check.

Regression tests use inert mocked responses through the real review and
comparison paths. The check does not reconcile distinct pages, arbitrary
tables or unfamiliar units and proves no real-model accuracy.
