# Harbor Exchange: late transformer recovery

This synthetic acceptance case exercises the actual HTTP case and revision
workflow. The source packet and its expected outcomes were hashed before
the first run. It is not a blind benchmark, live delivery data, engineering
approval, or an Amber integration claim.

1. Existing transformer readiness is week 73 and switchgear is week 44
   (`schedule.json`). Adding nine weeks of installation and testing gives
   modeled energization in week 82. The buyer requests 20 weeks of recovery
   (`manifest.json`).
2. Quayside's substitute quotes 27 weeks from the week-5 purchase order
   (`alternate-a.txt`, p. 1; `schedule.json`), giving conditional transformer
   readiness in week 32. Switchgear then controls the week-44 handoff and
   makes week 53 the modeled energization, 29 weeks earlier than baseline.
   The handoff weeks in the decision API are not the energization dates.
3. Revision A's 3,200 kg section plus 300 kg rigging is 3,500 kg, above
   the 3,300 kg freight elevator limit (`alternate-a.txt` and
   `receiving.txt`, p. 1). It cannot use that route as documented.
   The assistant separately asks for rated-load heat loss against the
   buyer's 17 kW cooling allowance (`receiving.txt`, p. 1).
4. Revision B changes only the shipping section to 2,750 kg
   (`alternate-b.txt`, p. 1). The 3,050 kg gross lift passes the elevator
   payload check, not the entire handling plan. Dates do not change.
   The revision diff keeps the heat-loss question open. The schedule fit
   is met on the quoted dates, but buyer action remains **ask** and no
   purchase plan is selected until cooling is checked. Prior revision
   history remains intact.

The first run returned a switch recommendation in B even though the
cooling question remained unresolved. The fix preserves the dated option
and its schedule fit, attaches the documented cooling-limit citation to
the missing-loss finding, and blocks a switch or combined switch/expedite
buyer recommendation for this specific release gate. It does not
downgrade supplier-date arithmetic, turn every informational gap into a
blocker, or interfere with an expedite of the existing order. A separate
positive control supplies 15 kW at rated load and verifies that the 17 kW
gate clears without the hold. Even that result is not purchase approval.

Run `uv run --locked pytest -q tests/test_harbor_transformer_acceptance.py`.
In the workbench, choose **Fictional Harbor Exchange: late transformer
package** and apply revision **B**. Read the schedule fit separately from
the buyer action and the still-open finding.
