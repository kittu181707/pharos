# Overall dimension units

The submittal parser converts each explicit dimension using its own unit.
For example, `2100 mm x 60 in x 2200 mm` means 2100 × 1524 × 2200 mm,
not 2100 × 60 × 2200 mm. A separate header or parenthesized suffix can
provide a common default for bare axes. A trailing unit alone remains a
common default where the other axes do not state a different unit. An
explicit per-axis unit takes precedence over a stated default.

A partly mixed group without a clear default, ambiguous digit grouping,
compound feet-and-inch strings, or nonpositive dimensions are held for
review rather than supplying a partial value. Other parsed statements do not
erase a detected ambiguity. The source line remains cited verbatim. The
same normalized geometry feeds submittal checks and the door/clearance
assessment.

Scope is the text parser for equipment dimension groups and explicitly labeled standalone axes. This does not
infer scales from drawings, interpret every locale, or support arbitrary
punctuation, axis labels or engineering tolerance conventions.
