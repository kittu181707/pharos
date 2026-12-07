# Kaya Track 03: Commercial and recovery proof (about 75 seconds)

From the repository root after copying in the accompanying example, run:

```sh
.venv/bin/python examples/judge_commercial_proof.py
```

From the current Pharos checkout, the sibling can be checked without copying:

```sh
.venv/bin/python ../pharos-kaya-commercial/examples/judge_commercial_proof.py
```

This opens a real MCP stdio session and asserts the tool outputs against the bundled
synthetic fixtures. The bid exercise and the recovery exercise are **two separate
cases**. Bid scores or planning estimates are not passed into the recovery tool.

1. **Commercial leveling, 30 seconds.** Show `comparable_vendors`: Barton and
   Cinder, each $116,000. Aster says $108,000, but show
   `aster_comparable_usd: null` and read Aster p. 2: “Freight to site excluded;
   buyer arranges collection.” Barton/Cinder p. 2 freight lines ($6,000/$9,000)
   produce the $7,500 planning plug. Aster's $115,500 remains planning-only,
   even though still cheaper. The bid data are transcribed examples, not an
   independently validated quotation PDF review.
2. **Sourced recovery, 45 seconds.** Change only the target, 2 to 4 weeks. At
   2 weeks, `buyer_action: switch`, `buyer_plan_id: substitute`, $15,000
   premium (T-17, `alternate.txt` line 13). Read the release check: confirm
   order, price and configuration. At 4 weeks, the modeled combination is
   $57,000, but `buyer_action: ask` and `buyer_plan_id: null`. The next call is
   to the switchgear vendor for written factory slot confirmation (SG-42,
   `schedule.json` lines 23–26). This is not an award or proof of delivery.

Do not present either leg as live vendor data, expert validation, or Amber
access. The program checks zero model calls; that does not mean zero operating
cost. The commercial leg uses the fixture's declared as-of date, not today's date.
