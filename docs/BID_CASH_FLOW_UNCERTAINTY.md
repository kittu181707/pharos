# Bid cash-flow review: repeated and past-due milestones

`level_bids` allocates cents across explicitly transcribed dated shares of the
quoted subtotal. It is not a billing or payment system. The output describes
quote terms, not what was invoiced, paid or remains outstanding.

- A date and percentage backed by the same document, page and excerpt may be a
  copied row. If that combination repeats, Pharos withholds only the cash-flow
  schedule and asks the reviewer to disambiguate it, even when the repeated
  shares sum to 100%. Whitespace differences do not make a separate source.
- Different source excerpts can support separate installments with the same
  date and percentage. Equal fractional-cent claims use a stable order by
  date, percent, document, page and quote, rather than the input row order.
- If any quoted payment date precedes the review date, the original schedule
  remains traceable, but it carries a warning not to read it as the current
  outstanding balance. A quote is insufficient evidence of payment status.

For example, if a pump supply quotation's delivery clause says 30% and is
entered twice alongside a 40% acceptance clause, these inputs cannot establish
a full 100% payment schedule. Supply genuinely separate invoice terms or
correct the transcription; Pharos does not silently drop, rescale, or infer
payments. Conversely, distinct 25% releases for mechanical and controls
shipments on the same date are preserved when they have separate evidence.

This check does not match paraphrases, infer omitted volumes or prerequisites,
authenticate the supplier's quotation, determine legal enforceability, or
change price comparability. It does not contact a supplier or initiate payment.
