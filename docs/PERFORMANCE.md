# MCP tool performance

The reported host was an Intel i7-1355U with 16 GB RAM. The runtime was Windows 11 (Windows-11-10.0.26300-SP0) with Python 3.12.13.

Each tool received 20 sequential calls with its sample payload through FastMCP's in-process dispatcher. Timing includes argument handling, tool execution, and FastMCP output conversion. Registry setup, payload preparation, output schema validation, and transport are outside the timed interval. The first call is included. Case state uses in-memory SQLite.

Latency uses nearest-rank percentiles over successful calls. Output size is the range of compact UTF-8 structured JSON sizes. A successful call returns a schema-valid result without an execution error. The result status records application outcomes such as human review or an unavailable specialist.

Model API fees and model calls are totals across the measured calls. Local compute and infrastructure costs are outside this measurement. The run checks returned usage telemetry and guards model entry points against unexpected inference.

The media row uses the opt-in local stdio registry in-process. Its photo request disables object detection and pose analysis. All other rows use the default registry.

An unavailable result measures the MCP wrapper's response when it finds no compatible delegate. The document-tool rows use text and schedule JSON from the buyer sample package.

| Tool | p50 (ms) | p95 (ms) | Output (B) | Model calls | Model API (USD) | Successful | Result status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `assess_delivery_risk` | 0.447 | 0.815 | 1218–1220 | 0 | 0.00 | 20/20 | — |
| `assess_stage_path` | 0.391 | 1.071 | 809–810 | 0 | 0.00 | 20/20 | — |
| `check_elevator_load` | 0.385 | 0.783 | 722–723 | 0 | 0.00 | 20/20 | within_weight_limit (20) |
| `check_standards_and_multilingual` | 1.349 | 2.391 | 684–685 | 0 | 0.00 | 20/20 | unavailable (20) |
| `check_submittal` | 45.812 | 61.145 | 3790–3791 | 0 | 0.00 | 20/20 | — |
| `compare_substitution` | 45.552 | 55.764 | 20372–20374 | 0 | 0.00 | 20/20 | — |
| `create_adjudication_packet` | 1.032 | 2.951 | 679–682 | 0 | 0.00 | 20/20 | unavailable (20) |
| `discover_vendors` | 3.522 | 6.826 | 8505–8507 | 0 | 0.00 | 20/20 | candidates_found (20) |
| `estimate_arrival` | 0.449 | 1.076 | 1114–1115 | 0 | 0.00 | 20/20 | conditional_on_quoted_terms (20) |
| `evaluate_bid_tco_npv` | 1.405 | 2.952 | 582–583 | 0 | 0.00 | 20/20 | unavailable (20) |
| `find_alternatives` | 42.017 | 50.720 | 3098–3099 | 0 | 0.00 | 20/20 | — |
| `forecast_lead_time` | 1.640 | 3.901 | 5487–5488 | 0 | 0.00 | 20/20 | estimated (20) |
| `import_project_schedule` | 1.414 | 2.214 | 1578–1579 | 0 | 0.00 | 20/20 | imported_for_review (20) |
| `ingest_jobsite_media` | 2.072 | 9.806 | 1511–1515 | 0 | 0.00 | 20/20 | needs_human (20) |
| `level_bids` | 2.297 | 3.363 | 15189–15190 | 0 | 0.00 | 20/20 | — |
| `level_recovery_quote` | 0.403 | 0.863 | 1027–1028 | 0 | 0.00 | 20/20 | — |
| `link_procurement_records` | 0.481 | 0.666 | 1574–1575 | 0 | 0.00 | 20/20 | — |
| `prequalify_vendor` | 3.527 | 6.389 | 5927–5930 | 0 | 0.00 | 20/20 | pass_with_flags (20) |
| `preview_expedite` | 0.638 | 1.134 | 2385–2386 | 0 | 0.00 | 20/20 | ready_for_review (20) |
| `recovery_brief` | 60.304 | 69.886 | 19785–19786 | 0 | 0.00 | 20/20 | — |
| `screen_consequences` | 61.304 | 72.228 | 2634 | 0 | 0.00 | 20/20 | — |
| `simulate_schedule_risk` | 0.818 | 4.996 | 1650–1653 | 0 | 0.00 | 20/20 | needs_human (20) |
| `trace_decision_provenance` | 1.073 | 9.059 | 635–638 | 0 | 0.00 | 20/20 | unavailable (20) |

Run from the repository root with `python -m eval.tool_latency_benchmark`. See [the JSON results](../eval/results/tool_latency.json) for machine-readable measurements.
