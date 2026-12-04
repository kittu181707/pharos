# Practitioner review packet

## Before showing the Pharos brief

Use the [target-tradeoff package](../samples/buyer/target-tradeoff/) and its buyer scope, supplier facts and dates. The documents are synthetic. Ask the reviewer to record a decision independently for each target before opening the workbench.

| Question | Two weeks | Four weeks |
| --- | --- | --- |
| Would you keep, expedite, switch or ask for evidence? | | |
| Which PO line controls completion? | | |
| What recovery could you commit to on conservative dates? | | |
| Who would you call first, and what would you ask? | | |
| What evidence is missing before you would spend? | | |

Give the reviewer the two versioned briefs after their raw-document answers are recorded. Ask whether either brief would change their action or next call, what information they had to go looking for, and which condition they would insist remain open. If measuring time, record the actual minutes for each step.

Record date, reviewer role, package hash or repository SHA, and any conflicts or assumptions. Publish names and quotations only with the reviewer's permission. The current release has no completed practitioner review.

## Fresh independent buying decisions

Have a labeler who did not tune the rules select 10–15 unfamiliar packages and define the expected action, controlling PO lines, conservative recovery, owner and evidence requirements before seeing any predictions. Include a firm original-order expedite with a blocked alternate, keep with slack, a tightening deadline, competing expedites, scope and currency conflicts, quote expiry, and at least one unfamiliar public manufacturer layout. Keep the label files outside model inputs. Use the [sealed run instructions](BLIND_EVAL.md#procedure-for-the-next-sealed-evaluation). The 11-case Round 2 set has now been scored: 6/11 on the first run and 10/11 in a post-hoc regression. The open task is independent practitioner adjudication of those labels and the next-call wording, not another model-authored label pass.

## Adjudicate the seven archived recovery cases

Run `uv run --locked python eval/export_recovery_adjudication.py .cache/recovery-adjudication`. The export contains the original input bytes, a hash list and a blank worksheet. Hand the reviewer only this export for their first pass. Capture the deadline, substitute-only dates, best feasible schedule, buyer action, proposed PO-line actions and next call separately.

After the reviewer records their first pass, show the existing labels and Pharos responses. Ask them to categorize each disagreement as a problem in the label, a problem in the answer, or a genuinely unresolved evidence question. Record the reason and the source page for each. Publish the adjudication separately from the archived labels. The adjudication still requires an independent practitioner.
