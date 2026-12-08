# Amber procurement pipeline

Amber replays a sample 5 MVA transformer purchase for a data center. It shortlists vendors from the bundled registry, screens the shortlisted qualification packets, levels passing vendors' bids, and checks the leading comparable bid's submittal. It then compares the baseline and proposed schedule at a joint handoff. A local decision brief combines the price comparison, compliance counts, schedule recovery, citations, and open review items.

Each specialist call uses a real MCP client session connected to the Pharos server over an in-process memory transport. Pydantic adapters validate the native structured results and use the returned keys to select buyer-supplied records. The trace keeps each call's input, output, source references, and the fields used for the next handoff.

| From | Structured fields | To |
| --- | --- | --- |
| `discover_vendors` | `candidates[].legal_name` selects a packet. `request.category` sets the required category. | `prequalify_vendor` |
| `prequalify_vendor` | `status` gates inclusion. `vendor` selects a bid, and the latest passing `as_of` sets the leveling date. | `level_bids` |
| `level_bids` | The award decision and `awardable_vendors_by_price` gate the handoff. The corresponding `reviews[].bid` selects the offer's model and submittal. | `check_submittal` |
| `check_submittal` | `requirements[].verdict` gates schedule assessment. `offered_model` and the alternate document's `name` select the quoted readiness record. The model identifies the schedule line. | `assess_delivery_risk` |
| `assess_delivery_risk` | `baseline` and `proposed` supply milestone weeks and schedule actions. `potential_recovery_weeks` and `recovery_target_status` supply the target comparison. The lead bid, compliance result, citations and review items come from the earlier steps. | Local `decision_brief` |

The buyer RFQ and baseline schedule supply facts independent of the specialist chain. Qualification checks the sample registration, ISO 9001 certificate and manufacturing capacity excerpts. The brief retains review items even when these checks pass. With a certificate withheld, pre-qualification returns `needs_data` with a human review item. The pipeline records the hold before bid leveling and writes a trace with a null decision.

## Run from the worktree root

```powershell
$env:PYTHONPATH = (Get-Location).Path
$python = 'C:/pharos-venvs/int/Scripts/python.exe'
& $python examples/amber_procurement_pipeline.py --out (Join-Path $env:TEMP 'amber-trace.json')
& $python examples/amber_procurement_pipeline.py --thin-evidence --out (Join-Path $env:TEMP 'amber-thin.json')
& $python -m pytest -q -p no:cacheprovider tests/test_amber_pipeline.py tests/test_interfaces.py
```

The console reports each step's status, evidence confidence, human review flag, and elapsed time. The JSON trace retains the underlying review messages and citations.

## Trace excerpt

Selected fields from the normal run's `decision` object.

```json
{
  "status": "review_required",
  "vendor": "Northline Power Systems",
  "offered_model": "SAMPLE-NL-5000",
  "baseline_milestone_week": 18,
  "proposed_milestone_week": 15,
  "potential_recovery_weeks": 3,
  "recovery_target_status": "met_on_stated_dates"
}
```
