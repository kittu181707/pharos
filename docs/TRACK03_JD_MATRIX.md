# Track 03 & Kaya Grand Challenge — Complete JD Traceability Matrix

This document maps **every requirement line** of the Track 03 & Kaya Grand Challenge JD to exact Pharos modules, MCP tools, FastAPI REST endpoints, JSON schemas, hardware/model/cost/latency measurements, and test suites.

---

## 1. "Specialists you could build"

| JD Specialist Area | Core & Extended Pharos Modules | MCP Tool(s) | FastAPI REST Endpoint(s) | JSON Schema(s) | Test File(s) |
| --- | --- | --- | --- | --- | --- |
| **Submittal & Spec Compliance** | `pharos/core.py`, `pharos/extract.py`, `pharos/tables.py`, `pharos/llm_extract.py` | `check_submittal`, `compare_substitution` | `POST /api/tools/check-submittal`, `POST /api/tools/compare` | `schemas/case_input.schema.json`, `schemas/submittal_check.schema.json`, `schemas/compare_result.schema.json` | `tests/test_check_submittal.py`, `tests/test_tables_switchgear.py`, `tests/test_llm_extract.py` |
| **Vendor Discovery & Prequalification** | `pharos/discovery.py`, `pharos/vendors.py` | `find_alternatives`, `discover_vendors`, `prequalify_vendor` | `POST /api/tools/find-alternatives`, `POST /api/tools/discover-vendors`, `POST /api/tools/prequalify-vendor` | `schemas/alternatives_result.schema.json`, `schemas/vendor_discovery_input.schema.json`, `schemas/vendor_discovery_result.schema.json`, `schemas/vendor_prequalification_input.schema.json`, `schemas/vendor_prequalification_result.schema.json` | `tests/test_discovery.py`, `tests/test_vendors.py` |
| **Change Impact & Site Logistics** | `pharos/screen.py`, `pharos/checks.py`, `pharos/exposure.py` | `screen_consequences`, `check_elevator_load` | `POST /api/tools/screen`, `POST /api/tools/check-elevator-load` | `schemas/screen_result.schema.json`, `schemas/elevator_load_result.schema.json` | `tests/test_screen_decide.py`, `tests/test_checks.py`, `tests/test_exposure.py` |
| **Schedule, Delivery Risk & Forecasting** | `pharos/schedule.py`, `pharos/checks.py`, `pharos/stages.py`, `pharos/specialists_extended.py` | `assess_delivery_risk`, `estimate_arrival`, `assess_stage_path`, `import_project_schedule`, `simulate_schedule_risk`, `forecast_lead_time` | `POST /api/tools/assess-delivery-risk`, `POST /api/tools/estimate-arrival`, `POST /api/tools/assess-stage-path`, `POST /api/tools/import-project-schedule`, `POST /api/tools/simulate-schedule-risk`, `POST /api/tools/forecast-lead-time` | `schemas/delivery_risk_result.schema.json`, `schemas/arrival_result.schema.json`, `schemas/stage_plan.schema.json` | `tests/test_schedule.py`, `tests/test_arrival_extensions.py`, `tests/test_track03_specialist_contracts.py` |
| **Commercial Bid Leveling, Expedite & TCO/NPV** | `pharos/bids.py`, `pharos/scope.py`, `pharos/quote_intake.py`, `pharos/specialists_extended.py` | `level_bids`, `level_recovery_quote`, `preview_expedite`, `evaluate_bid_tco_npv` | `POST /api/tools/level-bids`, `POST /api/tools/level-recovery-quote`, `POST /api/tools/preview-expedite`, `POST /api/tools/evaluate-bid-tco-npv` | `schemas/bid_level_input.schema.json`, `schemas/bid_level_result.schema.json`, `schemas/recovery_quote_input.schema.json`, `schemas/recovery_quote_result.schema.json`, `schemas/expedite_intake.schema.json`, `schemas/quote_preview.schema.json` | `tests/test_bids_stages.py`, `tests/test_quote_intake.py`, `tests/test_api_calculators.py`, `tests/test_track03_specialist_contracts.py` |
| **Jobsite Multimodal & Record Linking** | `pharos/native_media.py`, `pharos/site_media_bridge.py`, `pharos/rc_records.py`, `pharos/record_linking.py` | `ingest_jobsite_media`, `ingest_site_media`, `link_procurement_records` | `POST /api/tools/ingest-jobsite-media`, `POST /api/tools/ingest-site-media`, `POST /api/tools/link-procurement-records` | `NativeMediaRequest`, `NativeMediaResult`, `SiteMediaRecords`, `LinkRequest`, `LinkResult` | `tests/test_native_media_transports.py`, `tests/test_mcp_protected_specialists.py` |
| **Standards & Multilingual Normalization** | `pharos/standards.py`, `pharos/multilingual.py`, `pharos/extended_adapters.py` | `check_standards_and_multilingual` | `POST /api/tools/check-standards-and-multilingual` | `SpecialistResponse` (`pharos/specialists_extended.py`), `StandardsPayload` (`pharos/protected_specialists.py`) | `tests/test_document_understanding_extended.py`, `tests/test_mcp_protected_specialists.py` |
| **Recovery Decision, Provenance & Adjudication** | `pharos/decide.py`, `pharos/recovery_options.py`, `pharos/store.py`, `pharos/specialists_extended.py` | `recovery_brief`, `trace_decision_provenance`, `create_adjudication_packet` | `POST /api/tools/decide`, `POST /api/tools/trace-decision-provenance`, `POST /api/tools/create-adjudication-packet` | `schemas/decision_result.schema.json`, `SpecialistResponse` (`pharos/specialists_extended.py`) | `tests/test_decision_contract_fixes.py`, `tests/test_decision_handoffs.py`, `tests/test_options_ranking.py`, `tests/test_track03_specialist_contracts.py` |

---

## 2. "What every specialist must do"

| JD Requirement | Pharos Implementation | Verification |
| --- | --- | --- |
| **Return structured JSON** | Core tools return Pydantic models (`SubmittalCheck`, `DeliveryRiskResult`, `VendorDiscoveryResult`, etc.) with `structured_output=True` in FastMCP (`pharos/server.py`). Extended specialists return `SpecialistResponse` (`pharos/specialists_extended.py`). | `verify_track03_contracts()` asserts `json.dumps(..., allow_nan=False)`; `tests/test_mcp.py`, `tests/test_interfaces.py`, `tests/test_track03_specialist_contracts.py`. |
| **Explicit confidence score in `[0.0, 1.0]`** | `ReviewedOutput.confidence` (`pharos/telemetry.py`) and `SpecialistResponse.confidence` (`Field(ge=0.0, le=1.0)`) represent evidence completeness, never a business-success probability. | `verify_track03_contracts()` rejects booleans, NaN/Inf, and values outside `[0.0, 1.0]`. |
| **Human handoff when uncertain or incomplete** | `ReviewedOutput.needs_human` and `SpecialistResponse.needs_human` + `human_handoff_reason`. Any `confidence < 0.7` or non-`ok` status must set `needs_human=True` with a non-empty reason. | `verify_track03_contracts()`, `tests/test_review_contract.py`, `tests/test_track03_specialist_contracts.py`. |
| **Cite exact sources (document, page, quote, hash)** | Document findings can use `Evidence` (`pharos/schemas.py`) for page and quote citations. Extended specialist provenance can also name caller assertions or calculations. `verify_track03_contracts()` checks the presence of source keys in the envelope. | Archived Round 1 citation audit verified **269 / 269** emitted citations against source text. `eval/audit_procurement.py`, `tests/test_procurement_evidence.py`. |
| **Zero fabricated entities** | `discover_vendors` and `find_alternatives` only rank buyer-supplied registries/libraries; missing values become `not_stated` or `could_not_read`. `verify_track03_contracts()` scans `data` and `sources` for fabrication markers and uncited entries. | `tests/test_case_integrity.py`, `tests/test_track03_specialist_contracts.py`. |
| **Compose into multi-specialist pipelines** | `handoff_payload(response, target_specialist, overrides)` in `pharos/specialists_extended.py` adapts any `SpecialistResponse` into downstream inputs while preserving `sources`, `upstream_confidence`, and `needs_human` flags. | `tests/test_decision_handoffs.py`, `tests/test_track03_specialist_contracts.py`. |

---

## 3. "Data"

| JD Data Requirement | Pharos Dataset / Fixture / Handling | Location |
| --- | --- | --- |
| **Public procurement & purchasing records** | 9 scenarios across 5 public purchasing records (Newark transformer lots, Greenville Utilities bid tabulations, Town of Landis substation bid, Dothan emergency transformer purchase) with publisher URL, PDF SHA-256, and page/row labels. | `eval/sealed/track03-public-records/`, `eval/prepare_track03.py` |
| **Guide & utility specifications** | UFGS 26 11 16 guide specification checks (4/4), Utility schedule records (4/4, 14/14 checks), manufacturer/publisher PDFs (32/32 field & page checks). | `docs/EVALUATION.md`, `eval/vendor_pdf_probe.py`, `tests/test_real_documents.py` |
| **Independent & Round 2 blind sets** | 29 independently authored Round 1 scenarios (204/205 checks) + 11 public-record Round 2 scenarios (66/66 checks), frozen by checksum before scoring. | `pharos/blind_eval.py`, `eval/sealed/independent-round2/`, `tests/test_blind_regression.py` |
| **Commercial bids, expedites & vendor registries** | Sample commercial bid packages, vendor discovery registries, and vendor prequalification packets served via `/api/samples/*`. | `samples/`, `pharos/api.py`, `docs/DATA.md` |
| **Extended multimodal & schedule formats** | Inline P6 XER and MSP XML in the typed schedule importer. Native jobsite media uploads under configuration gates. ES/FR/DE/PT/AR technical-text review via the standards adapter. | `pharos/rc_specialists.py`, `pharos/native_media.py`, `pharos/extended_adapters.py` |

---

## 4. "What we're looking for"

| JD Criterion | How Pharos Delivers & Measures It | Evidence / Metric |
| --- | --- | --- |
| **Accuracy on real documents** | Archived Track 03 public records scored 9/9 scenarios and 50/50 labeled checks. Archived Round 1 submittal audit scored 131/132 checks with one abstention, zero false approvals and zero false rejections. The independent auditor separately repeated 300/300 generated stress packages with zero false approvals. | [Evaluation](EVALUATION.md) |
| **Honest abstention (`could_not_read` / `not_stated`)** | Unreadable PDFs are never silently treated as `not_stated`; missing fields become named human questions rather than guesses. | `tests/test_ocr_review.py`, `tests/test_clarifications.py`, `tests/test_review_fixes.py` |
| **Full-stack interoperability (MCP + HTTP)** | The independently repeated default stdio replay passed 41/41 contract calls over 21 tools and checked 17 mapped fixture claims. The separate `examples/mcp_verify.py` entry point passed 18/18 baseline checks plus four extended business/error pairs. | [Evaluation](EVALUATION.md) · [Generated registry](TOOL_REGISTRY.json) |
| **Auditability & regression safety** | Every response includes `telemetry` / `meta` (`latency_ms`, `model_calls`, `models_used`, `tokens`, `cost_usd`, `guardrail_log`). | `pharos/telemetry.py`, `tests/test_telemetry.py`, `tests/test_regression_final.py` |

---

## 5. "What Every Entry Must Do"

| Mandatory Entry Rule | Pharos Enforcement | File(s) |
| --- | --- | --- |
| **1. Structured JSON output** | Pydantic v2 models (`SpecialistResponse`, `ReviewedOutput`) + `structured_output=True` on all MCP tools + FastAPI `response_model`. | `pharos/schemas.py`, `pharos/specialists_extended.py`, `pharos/server.py` |
| **2. Confidence + basis** | `confidence` in `[0.0, 1.0]` with `confidence_basis`; low confidence (`< 0.7`) enforces `needs_human=True`. | `pharos/telemetry.py`, `pharos/specialists_extended.py` |
| **3. Human-in-the-loop handoff** | `needs_human` + `human_handoff_reason` / named action items; no tool auto-approves engineering or awards contracts. | `pharos/specialists_extended.py`, `pharos/decide.py`, `tests/test_decision_contract_fixes.py` |
| **4. Source-pinned evidence** | Document citations can identify revision, SHA-256, page and quoted text. The extended contract checks for source references. Calculated values and caller inputs depend on the evidence supplied to the tool. | `pharos/schemas.py`, `pharos/specialists_extended.py`, `tests/test_eval_provenance.py` |
| **5. Private / offline execution** | The private Compose network isolates the default loopback deployment. The opt-in authenticated specialist profile runs rules-only with per-tool permissions and explicit offline outcomes. The archived namespace verifier passed 38 stdio calls. | [Private deployment](PRIVATE_DEPLOYMENT.md) · [Protected contract test](../tests/test_mcp_protected_specialists.py) |

---

## 6. "Go Deeper Than an API Call"

| Deeper Engineering Dimension | Pharos Implementation & Measured Figures | Reference |
| --- | --- | --- |
| **Deterministic domain engines (not prompt wrappers)** | Custom PDF/table parser (`pharos/extract.py`, `pharos/tables.py`), unit normalizer (`pharos/units.py`), critical-path & PO-line delivery risk (`pharos/schedule.py`, `pharos/stages.py`), bid leveling (`pharos/bids.py`), and unified contract/handoff layer (`pharos/specialists_extended.py`). | `docs/CALCULATORS.md`, `docs/SPECIALISTS.md` |
| **Optional local-model verification** | Optional local `qwen2.5:0.5b` via Ollama (`compose.model.yaml`) only *proposes* evidence; every proposed quote is verified verbatim against the source page before acceptance. | `pharos/llm_extract.py`, `docs/PRIVATE_DEPLOYMENT.md` |
| **Hardware, model, cost & latency** | The independently repeated latency benchmark returned 520/520 schema-valid responses across 26 in-process tools, including offline and unavailable responses, with zero network attempts. The extended benchmark scored 7/8 in the concurrent audit run (p95 5,537.995 ms) and 8/8 in isolation (p95 2,414.984 ms), against a 2,500 ms p95 SLO. See the archived per-cohort deterministic, local-model, and native-media measurements. | [Evaluation](EVALUATION.md) · [Private deployment](PRIVATE_DEPLOYMENT.md) · [Performance](PERFORMANCE.md) |
| **Reproducible automated verification** | Independent audit collected 1,956 tests and passed its 70-test selection. An archived Windows full run passed 1,861 with 95 skips. | [Track 03 contracts](../tests/test_track03_specialist_contracts.py) · [Protected MCP contracts](../tests/test_mcp_protected_specialists.py) |

---

## 7. MCP registration (release line)

`pharos.server._make_mcp` exposes 21 default stdio tools, 25 standard HTTP tools, and 18 baseline authenticated HTTP tools with native media disabled. The opt-in authenticated `--specialists` profile adds typed TCO/NPV, standards, provenance, and adjudication tools plus inline public vendor recordings and site media text intake. It serves 24 tools, or 25 with private native media enabled. The authenticated server enforces principal-specific tool grants. The FastAPI app has 60 `/api` registrations across 53 unique paths, and the release exports 31 JSON Schema files. [Generated registry](TOOL_REGISTRY.json) · [Profile configuration](PRIVATE_DEPLOYMENT.md#authenticated-specialist-profile)
