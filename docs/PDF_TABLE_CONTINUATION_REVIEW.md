# Review for table continuations without column binding

A multi-model table can end midstream. If the next page says it is a
continuation but lists a row such as `Total losses 5 40 10 kW` without a
usable same-page model header, none of those values can be assigned to the
offered model. Plain-text fallback previously read the last number as a
standalone loss claim. The reviewer now holds the affected parameter and
quotes the continuation heading and numeric row from the original page.
An unbound continuation for the same parameter also holds a formerly
definitive earlier comparison; an unrelated parameter is not affected.

A usable same-page table still takes its own column order and units, even
when they differ from the preceding page. The prior page's presence is
used only to detect that an explicit continuation is plausible, never to
supply a model mapping or a unit. Tests use generated, native multipage PDFs
with readable text, not a natural manufacturer fixture.

Scope: a recognized preceding multi-model table, an explicit continued
table heading near the top of the next readable page, and a nearby block of
simple numeric rows with supported parameter labels. Units may be stated
or missing; no numeric values or units are assigned to unbound cells.
No arbitrary row or column carry-over, unmarked continuations, merged-cell
reconstruction, detached headers, OCR verification, or graphical layout
interpretation are claimed.
