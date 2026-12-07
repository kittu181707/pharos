# Author note

**Author.** An independent AI agent (DeepSeek V4.1 Flash Free), working only from the public documentation listed below. The agent had no access to the Pharos source tree, tests, prior result files, or the tool itself while authoring this set.

**Date.** 2026-12-02.

**Files read.** `README.md`, `docs/INPUTS.md`, `docs/SPECIALISTS.md`, `docs/BLIND_EVAL.md`, the public example scenarios in `blind/` (used only for file naming, `labels.json` shapes, field names and verdict vocabulary), plus the public API schemas `schemas/case_input.schema.json` and `schemas/decision_result.schema.json` for documented output vocabulary. No file under `pharos/`, `tests/` or `eval/results/` was opened, and the tool was not run.

**Contents.** 12 packages, 29 scenarios:

- 15 `check_submittal`: brindle 3 (transformer key-value, European decimal comma, footnote/missing), cobalt 3 (switchgear key-value, Unit-column table, one-model-per-row catalogue), driftwood 3 (transformer catalogue, image-only page, conflicting values), evercrest 3 (short tons/lb, wrapped headers and prose, MVA and voltage range), flint 3 (switchgear lb/kg, Standard-versus-Offered table, footnote).
- 7 `decide`: granite 2 (keep-with-slack, binding constraint elsewhere), hollowbrook 2 (valid switch, unknown approval), ironwood 2 (unreadable evidence, cost above contractual benefit), juniper 1 (elevator route and remediation weeks).
- 7 `find_alternatives`: larkspur 3 (transformer CSV, datasheets, switchgear CSV), mossbank 3 (MVA/kV datasheets, exact impedance, footnote datasheet), nightjar 1 (no supported candidate).

**Difficulty categories covered.** Key-value sheets; multi-column tables with an explicit Unit column; one-model-per-row catalogues with distractor rows; wrapped headers; prose requirements; values only in footnotes; thousands separators; European decimal commas where the locale is declared; kV versus V; MVA versus kVA; lb, short tons and kg; "not less than", "maximum", "+/-7.5 %" and a voltage range; a field stated two different ways; a missing field; an image-only page with no text layer; keep-with-slack; a binding constraint on another PO line; a valid switch; an unknown approval anchor; unreadable evidence; a firm expedite whose cost exceeds the contractual exposure it avoids; a section weight below the elevator limit that still needs a crane because the documented gross lift is over it; and documented remediation weeks added after a route's ready week.

**Debatable calls.**

- Cost above benefit (`ironwood-02`): the time target is met, so `answer` is `yes`, but the complete premium is USD 12,000 above the avoided exposure and there is no open condition. The label therefore uses `buyer_action: keep`, `recommended_option_id: null` and keeps both lines. A reader who treats any date-meeting expedite as the recommended time-based option would instead use `ask` and `t1-rush`; the notes show the arithmetic so the choice can be reviewed.
- Valid switch (`hollowbrook-01`): `recommended_option_id` is `null` because the substitute is not one of the schedule's `options` entries. The action is `switch` and the next call is the alternate supplier. `line_actions` is omitted rather than inventing a switch vocabulary for a PO line.
- Unknown approval (`hollowbrook-02`) and unreadable evidence (`ironwood-01`): both use `answer: needs_data` and `max_recoverable_weeks: null` because the alternate cannot be placed on the project calendar. The baseline weeks are still shown in `notes`.
- Image-only pages (`driftwood-02`, `ironwood-01`): the pages are rendered as images with no text layer. The labels treat fields that appear only there as `unreadable` (submittal check) or unavailable for a calendar claim (decision), not as `missing` or "not stated".
- `juniper-01`: the crane route is ready at week 34 and the schedule documents 4 remediation weeks. The label adds the remediation after the route's ready week (effective week 38), following the documented conservative rule in `BLIND_EVAL.md`.
- European locale (`brindle-02`): both documents declare decimal comma and dot thousands at the top, so `2.600 kVA` is read as 2,600 kVA and `5,75 %` as 5.75 %.
