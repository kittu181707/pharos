# MCP tool performance

For the extended benchmark SLO and the in-process call count measured at this commit, see the [current scoreboard](EVALUATION.md#scoreboard-measured-at-this-commit). The per-tool timings below are archived.

The reported host was an Intel i7-1355U with 16 GB RAM. The runtime was Windows 11 (Windows-11-10.0.26300-SP0) with Python 3.12.13.

Each tool received 20 sequential calls with its sample payload through FastMCP's in-process dispatcher. Timing includes argument handling, tool execution, and FastMCP output conversion. Registry setup, payload preparation, output schema validation, and transport are outside the timed interval. The first call is included. Case state uses in-memory SQLite.

Latency uses nearest-rank percentiles over successful calls. Output size is the range of compact UTF-8 structured JSON sizes. A successful call returns a schema-valid result without an execution error. The result status records application outcomes such as human review or an unavailable specialist.

Model API fees and model calls are totals across the measured calls. Local compute and infrastructure costs are outside this measurement. The run checks returned usage telemetry and guards model entry points against unexpected inference.

The media row uses the opt-in local stdio registry in-process. Its photo request disables object detection and pose analysis. All other rows use the default registry. Public vendor discovery uses its offline response. Video tracking measures the missing-backend response with a file under a temporary media root and optional imports disabled.

The document-tool rows use text and schedule JSON from the buyer sample package.

| Tool | p50 (ms) | p95 (ms) | Output (B) | Model calls | Model API (USD) | Successful | Result status |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `assess_delivery_risk` | 0.193 | 0.393 | 1219–1220 | 0 | 0.00 | 20/20 | — |
| `assess_stage_path` | 0.185 | 0.287 | 809–810 | 0 | 0.00 | 20/20 | — |
| `check_elevator_load` | 0.162 | 0.256 | 722–723 | 0 | 0.00 | 20/20 | within_weight_limit (20) |
| `check_standards_and_multilingual` | 1.930 | 2.382 | 835–836 | 0 | 0.00 | 20/20 | needs_data (20) |
| `check_submittal` | 37.284 | 44.840 | 3790–3791 | 0 | 0.00 | 20/20 | — |
| `compare_substitution` | 33.281 | 42.999 | 20373–20374 | 0 | 0.00 | 20/20 | — |
| `create_adjudication_packet` | 0.797 | 1.227 | 3964–3965 | 0 | 0.00 | 20/20 | ok (20) |
| `discover_public_vendors` | 0.362 | 0.929 | 928–929 | 0 | 0.00 | 20/20 | unavailable_offline (20) |
| `discover_vendors` | 2.942 | 4.245 | 8506–8507 | 0 | 0.00 | 20/20 | candidates_found (20) |
| `estimate_arrival` | 0.442 | 2.002 | 1115 | 0 | 0.00 | 20/20 | conditional_on_quoted_terms (20) |
| `evaluate_bid_tco_npv` | 0.680 | 1.359 | 873–874 | 0 | 0.00 | 20/20 | ok (20) |
| `find_alternatives` | 41.611 | 53.023 | 3098–3099 | 0 | 0.00 | 20/20 | — |
| `forecast_lead_time` | 1.310 | 3.099 | 5487–5488 | 0 | 0.00 | 20/20 | estimated (20) |
| `import_project_schedule` | 1.624 | 2.784 | 1577–1579 | 0 | 0.00 | 20/20 | imported_for_review (20) |
| `ingest_jobsite_media` | 2.106 | 4.380 | 1512–1514 | 0 | 0.00 | 20/20 | needs_human (20) |
| `ingest_site_media` | 0.469 | 1.006 | 840–842 | 0 | 0.00 | 20/20 | — |
| `level_bids` | 2.723 | 4.153 | 15189–15190 | 0 | 0.00 | 20/20 | — |
| `level_recovery_quote` | 0.529 | 0.622 | 1026–1028 | 0 | 0.00 | 20/20 | — |
| `link_procurement_records` | 0.758 | 0.878 | 1574–1575 | 0 | 0.00 | 20/20 | — |
| `prequalify_vendor` | 2.768 | 5.376 | 5928–5930 | 0 | 0.00 | 20/20 | pass_with_flags (20) |
| `preview_expedite` | 0.461 | 0.730 | 2385–2386 | 0 | 0.00 | 20/20 | ready_for_review (20) |
| `recovery_brief` | 46.576 | 61.946 | 19785–19786 | 0 | 0.00 | 20/20 | — |
| `screen_consequences` | 50.020 | 71.661 | 2632–2634 | 0 | 0.00 | 20/20 | — |
| `simulate_schedule_risk` | 0.866 | 1.432 | 1652–1653 | 0 | 0.00 | 20/20 | needs_human (20) |
| `trace_decision_provenance` | 0.831 | 1.482 | 2380–2381 | 0 | 0.00 | 20/20 | ok (20) |
| `track_site_video` | 3.640 | 5.708 | 569–570 | 0 | 0.00 | 20/20 | unavailable (20) |

Run from the repository root with `python -m eval.tool_latency_benchmark`. See [the JSON results](../eval/results/tool_latency.json) for machine-readable measurements.
