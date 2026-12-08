"""Delegate adapters wiring the extended Track 03 MCP tools to their real implementations.

Each function has the delegate signature ``fn(payload, sources=None)`` and returns a plain dict in the
``SpecialistResponse`` shape. Invalid payloads return a structured error (``pharos.errors`` codes) and
never raise.
"""
from __future__ import annotations

import base64
import hashlib
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

from pydantic import ValidationError

from .adjudication import (
    EvidencePolicy,
    create_adjudication_packet as _create_packet,
    evaluate_evidence_freshness,
)
from .bids import (
    BidCashFlowInput,
    BidEvidence,
    BidTCOInput,
    TCOParameters,
    compare_bid_cashflows,
    rank_bids_by_tco,
)
from .errors import ErrorCode, PharosError, make_error, validation_error_to_dicts
from .ingest import ParsedDocument, parse_bytes
from .multilingual import detect_languages, extract_multilingual_terms, normalize_multilingual_doc
from .provenance import build_decision_provenance, run_fabrication_audit
from .standards import analyze_document_standards, compare_standards, extract_standards


def _error(name: str, sources: list[dict[str, Any]], code: ErrorCode, message: str,
           field: Optional[str] = None, hint: Optional[str] = None,
           extra: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    err = make_error(code, message, field=field, hint=hint)
    return {
        "specialist": name,
        "status": "error",
        "confidence": 0.0,
        "needs_human": True,
        "human_handoff_reason": f"Invalid input for {name}: {message}",
        "sources": sources,
        "data": {"error": str(err["code"]), "detail": message, "structured_error": err, **(extra or {})},
    }


def _guarded(name: str, sources: list[dict[str, Any]], fn) -> dict[str, Any]:
    try:
        return fn()
    except PharosError as exc:
        return _error(name, sources, exc.code, exc.message, exc.field, exc.hint)
    except ValidationError as exc:
        details = validation_error_to_dicts(exc)
        return _error(name, sources, ErrorCode.INVALID_INPUT, f"{exc.error_count()} validation error(s): {details[:3]}",
                      extra={"errors": details})
    except (ValueError, TypeError, KeyError) as exc:
        return _error(name, sources, ErrorCode.INVALID_INPUT, str(exc))
    except Exception as exc:  # defensive boundary
        return _error(name, sources, ErrorCode.INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")


def _require_dict(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PharosError(ErrorCode.INVALID_INPUT, "payload must be a JSON object.", field="payload")
    return payload


def _list_field(payload: dict[str, Any], key: str) -> list[Any] | None:
    value = payload.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not value:
        raise PharosError(ErrorCode.INVALID_INPUT, f"{key} must be a non-empty list.", field=key)
    return value


def _clean_sources(sources: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return [dict(s) for s in (sources or []) if isinstance(s, dict)]


# --------------------------------------------------------------------------- TCO / NPV

def bid_calculation_dependencies(data: dict[str, Any]) -> dict[str, list[str]]:
    """Map output JSON pointers to the original operand pointers."""
    dependencies: dict[str, list[str]] = {}
    npv_totals: list[str] = []
    if "cashflow_npv" in data:
        for i, result in enumerate(data["cashflow_npv"]["results"]):
            bid = f"/cashflow_bids/{i}"
            out = f"/cashflow_npv/results/{i}"
            price = [f"{bid}/total_price", f"{bid}/currency"]
            payment_terms: list[str] = []
            dependencies[f"{out}/nominal_total"] = price
            for j, _ in enumerate(result["milestones"]):
                terms = f"{bid}/milestones/{j}"
                percentage, offset = f"{terms}/percentage", f"{terms}/month_offset"
                payment_terms.extend([percentage, offset])
                dependencies[f"{out}/milestones/{j}/nominal_amount"] = [*price, percentage]
                dependencies[f"{out}/milestones/{j}/present_value"] = [*price, percentage, offset, "/annual_wacc"]
            total = [*price, *payment_terms, "/annual_wacc"]
            dependencies[f"{out}/npv_total"] = total
            dependencies[f"{out}/financing_delta"] = total
            dependencies[f"{out}/weighted_avg_payment_month"] = payment_terms
            npv_totals.extend(total)
        dependencies["/cashflow_npv/ranked_vendors_by_npv"] = list(dict.fromkeys(npv_totals))

    if "tco" in data:
        all_totals: list[str] = []
        for i, _ in enumerate(data["tco"]["results"]):
            bid = f"/tco_bids/{i}"
            out = f"/tco/results/{i}"
            pv_params = ["/tco_parameters/evaluation_years", "/tco_parameters/annual_wacc"]
            components = {
                "capex_component": [f"{bid}/capex_price"],
                "loss_capitalization_cost": [
                    f"{bid}/no_load_loss_kw", f"{bid}/load_loss_kw",
                    "/tco_parameters/no_load_loss_capitalization_per_kw", "/tco_parameters/load_loss_capitalization_per_kw",
                ],
                "pv_energy_cost": [
                    f"{bid}/energy_consumption_kw", "/tco_parameters/annual_operating_hours",
                    "/tco_parameters/load_factor", "/tco_parameters/electricity_rate_per_kwh", *pv_params,
                ],
                "pv_maintenance_cost": [f"{bid}/annual_maintenance_cost", *pv_params],
                "spares_and_ancillary_cost": [f"{bid}/spares_package_cost", f"{bid}/installation_and_freight_cost"],
            }
            currency = f"{bid}/currency"
            for name, paths in components.items():
                dependencies[f"{out}/{name}"] = [currency, *paths]
            total = list(dict.fromkeys([currency, *(path for paths in components.values() for path in paths)]))
            dependencies[f"{out}/total_tco"] = total
            all_totals.extend(total)
        ranking = list(dict.fromkeys(all_totals))
        dependencies["/tco/ranked_vendors_by_tco"] = ranking
        dependencies["/tco/lowest_tco_vendor"] = ranking
        for i, _ in enumerate(data["tco"]["results"]):
            dependencies[f"/tco/results/{i}/delta_vs_lowest"] = ranking
    return dependencies


def bid_operand_source_matches(source: dict[str, Any], path: str, value: Any) -> bool:
    """Check the field binding, transcribed value and presence of that value in the cited excerpt."""
    if source.get("input_path") != path or source.get("source") == "caller_payload":
        return False
    try:
        evidence = BidEvidence.model_validate({key: source[key] for key in BidEvidence.model_fields if key in source})
        if path.endswith("/currency"):
            return source.get("value") == value and bool(re.search(rf"\b{re.escape(value)}\b", evidence.quote))
        number = Decimal(str(value))
        if not number.is_finite() or Decimal(str(source.get("value"))) != number:
            return False
        field = path.rsplit("/", 1)[-1]
        for token, percent in re.findall(r"(?<![\w.])([+-]?(?:\d[\d,]*(?:\.\d+)?|\.\d+))\s*(%?)", evidence.quote):
            # WACC and load factor are fractions. Milestone percentages are whole percent units.
            if percent and field not in {"annual_wacc", "load_factor", "percentage"}:
                continue
            scale = 100 if percent and field != "percentage" else 1
            if Decimal(token.replace(",", "")) / scale == number:
                return True
    except (ValidationError, InvalidOperation, TypeError):
        return False
    return False


def evaluate_bid_tco_npv(payload: dict[str, Any], sources: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Calculate NPV and/or TCO with input citations and derived-value dependencies."""
    name = "evaluate_bid_tco_npv"
    srcs = _clean_sources(sources)

    def run() -> dict[str, Any]:
        p = _require_dict(payload)
        cash = _list_field(p, "cashflow_bids")
        tco = _list_field(p, "tco_bids")
        if cash is None and tco is None:
            raise PharosError(ErrorCode.INVALID_INPUT, "Supply cashflow_bids and/or tco_bids.",
                              field="cashflow_bids", hint="Each bid needs vendor, currency and price/milestone fields.")
        data: dict[str, Any] = {}
        operands: dict[str, Any] = {}
        defaults: set[str] = set()
        if cash is not None:
            if "annual_wacc" not in p:
                raise PharosError(ErrorCode.INVALID_INPUT, "annual_wacc is required with cashflow_bids.", field="annual_wacc")
            bids = [BidCashFlowInput.model_validate(b) for b in cash]
            wacc = float(p["annual_wacc"])
            data["cashflow_npv"] = compare_bid_cashflows(bids, wacc).model_dump(mode="json")
            operands["/annual_wacc"] = wacc
            for i, bid in enumerate(bids):
                path = f"/cashflow_bids/{i}"
                operands[f"{path}/total_price"] = str(bid.total_price)
                operands[f"{path}/currency"] = bid.currency
                for j, milestone in enumerate(bid.milestones):
                    operands[f"{path}/milestones/{j}/percentage"] = milestone.percentage
                    operands[f"{path}/milestones/{j}/month_offset"] = milestone.month_offset
        if tco is not None:
            params = TCOParameters.model_validate(p.get("tco_parameters") or {})
            bids_t = [BidTCOInput.model_validate(b) for b in tco]
            data["tco"] = rank_bids_by_tco(bids_t, params).model_dump(mode="json")
            for path, model in [("/tco_parameters", params), *((f"/tco_bids/{i}", bid) for i, bid in enumerate(bids_t))]:
                for key, value in model.model_dump(mode="json", exclude={"vendor"}).items():
                    operand_path = f"{path}/{key}"
                    operands[operand_path] = value
                    if key not in model.model_fields_set:
                        defaults.add(operand_path)
        input_provenance = {}
        for path, value in operands.items():
            source_index = next((i for i, src in enumerate(srcs) if bid_operand_source_matches(src, path, value)), None)
            status = "model_default" if path in defaults else "caller_stated" if source_index is None else "source_linked"
            input_provenance[path] = {"value": value, "status": status,
                                      "source_index": source_index if status == "source_linked" else None}
        review = any(row["status"] != "source_linked" for row in input_provenance.values())
        data.update(input_provenance=input_provenance, derived_dependencies=bid_calculation_dependencies(data),
                    calculation_basis="indicative" if review else "source_linked",
                    source_verification="Caller supplied the citations and transcriptions.")
        return {
            "specialist": name, "status": "needs_human" if review else "ok", "confidence": 0.6 if review else 0.9,
            "needs_human": review, "sources": srcs, "data": data,
            "human_handoff_reason": "Review caller-stated and default operands against their source documents." if review else None,
        }

    return _guarded(name, srcs, run)


# --------------------------------------------------------------------------- standards + multilingual

def _build_doc(entry: Any, index: int, default_role: str) -> ParsedDocument:
    if not isinstance(entry, dict):
        raise PharosError(ErrorCode.INVALID_INPUT, "Each document must be an object.", field=f"documents[{index}]")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        raise PharosError(ErrorCode.MISSING_DOCUMENT, "Document name is required.", field=f"documents[{index}].name")
    if isinstance(entry.get("text"), str) and entry["text"].strip():
        data = entry["text"].encode("utf-8")
    elif isinstance(entry.get("content_b64"), str) and entry["content_b64"]:
        try:
            data = base64.b64decode(entry["content_b64"], validate=True)
        except Exception as exc:
            raise PharosError(ErrorCode.UNREADABLE_DOCUMENT, f"content_b64 is not valid base64: {exc}",
                              field=f"documents[{index}].content_b64") from exc
    else:
        raise PharosError(ErrorCode.MISSING_DOCUMENT, "Provide text or content_b64 (PDF) for each document.",
                          field=f"documents[{index}]")
    doc = parse_bytes(name, data, str(entry.get("role") or default_role), entry.get("revision"))
    if doc.parse_error or not any(p.status == "ok" for p in doc.pages):
        raise PharosError(ErrorCode.UNREADABLE_DOCUMENT, f"{name} has no readable text.", field=f"documents[{index}]")
    return doc


def check_standards_and_multilingual(payload: dict[str, Any], sources: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Extract standards, compare spec vs submittal editions, and normalize multilingual text (review-only)."""
    name = "check_standards_and_multilingual"
    srcs = _clean_sources(sources)

    def run() -> dict[str, Any]:
        p = _require_dict(payload)
        entries = _list_field(p, "documents")
        if entries is None:
            raise PharosError(ErrorCode.MISSING_DOCUMENT, "Supply documents: [{name, role, text|content_b64}].", field="documents")
        docs = [_build_doc(e, i, "spec" if i == 0 else "submittal") for i, e in enumerate(entries)]
        per_doc: list[dict[str, Any]] = []
        out_sources: list[dict[str, Any]] = list(srcs)
        review_needed = False
        for doc in docs:
            analysis = analyze_document_standards(doc)
            terms = extract_multilingual_terms(doc)
            normalized = normalize_multilingual_doc(doc)
            text = "\n".join(pg.text for pg in doc.pages if pg.status == "ok")
            review_needed = review_needed or bool(terms)
            for ref in analysis["standards"]:
                out_sources.append({"document": doc.name, "sha256": doc.sha256, "page": ref["page"], "quote": ref["quote"]})
            per_doc.append({
                "document": doc.name, "role": doc.role, "sha256": doc.sha256,
                "languages": detect_languages(text),
                "standards": analysis["standards"], "sections": analysis["sections"],
                "canonical_ids": analysis["canonical_ids"],
                "multilingual_terms": terms,
                "normalized_text": "\n".join(pg.text for pg in normalized.pages if pg.status == "ok"),
                "authoritative_use": False,
            })
        findings: list[dict[str, Any]] = []
        spec_docs = [d for d in docs if d.role == "spec"]
        alt_docs = [d for d in docs if d.role != "spec"]
        if spec_docs:
            spec_refs = [r for d in spec_docs for r in extract_standards(d)]
            alt_refs = [r for d in alt_docs for r in extract_standards(d)]
            findings = [f.model_dump(mode="json") for f in compare_standards(spec_refs, alt_refs)]
        # Every standards finding is a reviewer item: conflicts, deviations, mismatched or unstated editions,
        # cross-reference-only families and missing supplier statements. Only "info" findings are benign.
        flagged = [f for f in findings if f.get("severity") != "info"]
        data = {"documents": per_doc, "findings": findings, "multilingual_review_required": review_needed}
        if sum(len(d["standards"]) for d in per_doc) == 0:
            return {"specialist": name, "status": "needs_data", "confidence": 0.0, "needs_human": True,
                    "human_handoff_reason": "No standards references were found in the supplied documents.",
                    "sources": out_sources, "data": data}
        missing_kinds = {"missing_standard", "supplier_statement_unconfirmed"}
        missing_statement = any(f["kind"] in missing_kinds for f in findings)
        needs_human = review_needed or bool(flagged)
        reasons = []
        if review_needed:
            reasons.append("Translated multilingual terms are review-only and cannot clear requirements.")
        if flagged:
            reasons.append(f"{len(flagged)} standards finding(s) need reviewer confirmation: "
                           + " | ".join(f"[{f['severity']}/{f['kind']}] {f['message']}" for f in flagged[:5])
                           + (" | ..." if len(flagged) > 5 else ""))
        if missing_statement:
            reasons.append("No supplier statement confirms one or more buyer standards.")
        # status is "ok" only when nothing is flagged; a conflicting edition can never ride along with "ok".
        only_missing = bool(flagged) and all(f["kind"] in missing_kinds for f in flagged) and not review_needed
        status = "ok" if not needs_human else "needs_data" if only_missing else "needs_human"
        return {"specialist": name, "status": status, "confidence": 0.6 if needs_human else 0.9,
                "needs_human": needs_human, "human_handoff_reason": " ".join(reasons) if needs_human else None,
                "sources": out_sources, "data": data}

    return _guarded(name, srcs, run)


# --------------------------------------------------------------------------- provenance

def trace_decision_provenance(payload: dict[str, Any], sources: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Build the decision provenance DAG and audit claims against supplied source texts."""
    name = "trace_decision_provenance"
    srcs = _clean_sources(sources)

    def run() -> dict[str, Any]:
        p = _require_dict(payload)
        decision = p.get("decision")
        if not isinstance(decision, dict) or not decision:
            raise PharosError(ErrorCode.INVALID_INPUT, "decision must be a non-empty object.", field="decision")
        for key in ("submittal_check", "screen_result", "compare_result"):
            if p.get(key) is not None and not isinstance(p[key], dict):
                raise PharosError(ErrorCode.INVALID_INPUT, f"{key} must be an object.", field=key)
        source_texts = p.get("source_texts")
        if source_texts is not None and (not isinstance(source_texts, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in source_texts.items())):
            raise PharosError(ErrorCode.INVALID_INPUT, "source_texts must map document name to text.", field="source_texts")
        documents = p.get("documents")
        if documents is not None and (not isinstance(documents, list) or not all(isinstance(d, dict) for d in documents)):
            raise PharosError(ErrorCode.INVALID_INPUT, "documents must be a list of objects.", field="documents")
        graph = build_decision_provenance(
            decision, submittal_check=p.get("submittal_check"), screen_result=p.get("screen_result"),
            compare_result=p.get("compare_result"), documents=documents,
        )
        audit = run_fabrication_audit(
            decision, source_documents=documents, source_texts=source_texts,
            allowed_vendors=p.get("allowed_vendors"), allowed_models=p.get("allowed_models"),
            decision_claims=True, citations=srcs,
        )
        out_sources = list(srcs)
        for node in graph.nodes:
            if node.kind == "source_document" and node.document:
                out_sources.append({"document": node.document, **({"sha256": node.sha256} if node.sha256 else {})})
            elif node.quote and node.document:
                out_sources.append({"document": node.document, "page": node.page, "quote": node.quote,
                                    **({"sha256": node.sha256} if node.sha256 else {})})
        for doc_name, doc_text in (source_texts or {}).items():
            out_sources.append({"document": doc_name, "sha256": hashlib.sha256(doc_text.encode("utf-8")).hexdigest()})
        deduped: list[dict[str, Any]] = []
        for s in out_sources:
            if s not in deduped:
                deduped.append(s)
        acyclic = graph.is_acyclic()
        data = {"graph": graph.model_dump(mode="json"), "acyclic": acyclic,
                "fabrication_audit": audit.model_dump(mode="json")}
        if not deduped:
            return {"specialist": name, "status": "needs_data", "confidence": 0.0, "needs_human": True,
                    "human_handoff_reason": "No source documents or evidence were found to anchor the decision.",
                    "sources": [], "data": data}
        clean = audit.passed and acyclic
        return {"specialist": name, "status": "ok" if clean else "needs_human", "confidence": 0.9 if clean else 0.3,
                "needs_human": not clean,
                "human_handoff_reason": None if clean else
                f"{audit.summary} Reviewer must inspect the decision and its evidence.",
                "sources": deduped, "data": data}

    return _guarded(name, srcs, run)


# --------------------------------------------------------------------------- adjudication

def create_adjudication_packet(payload: dict[str, Any], sources: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Build a SHA-256-bound sign-off packet; optional evidence freshness (``evidence_records`` + ``as_of_date``)."""
    name = "create_adjudication_packet"
    srcs = _clean_sources(sources)

    def run() -> dict[str, Any]:
        p = _require_dict(payload)
        case_id, role, decision = p.get("case_id"), p.get("target_role"), p.get("decision_payload")
        if not isinstance(case_id, str) or not case_id.strip():
            raise PharosError(ErrorCode.INVALID_INPUT, "case_id must be a non-empty string.", field="case_id")
        if not isinstance(role, str):
            raise PharosError(ErrorCode.INVALID_INPUT, "target_role is required.", field="target_role")
        if not isinstance(decision, dict):
            raise PharosError(ErrorCode.INVALID_INPUT, "decision_payload must be an object.", field="decision_payload")
        findings = p.get("findings")
        if findings is not None and (not isinstance(findings, list) or not all(isinstance(f, dict) for f in findings)):
            raise PharosError(ErrorCode.INVALID_INPUT, "findings must be a list of objects.", field="findings")
        packet = _create_packet(case_id, role, decision, findings)  # type: ignore[arg-type]
        data: dict[str, Any] = {"packet": packet.model_dump(mode="json")}
        blocked = packet.auto_approval_blocked
        reasons = [f"{len(packet.items)} item(s) require human judgement."] if packet.items else []
        if p.get("evidence_records") is not None:
            if not p.get("as_of_date"):
                raise PharosError(ErrorCode.INVALID_INPUT, "as_of_date is required with evidence_records.", field="as_of_date")
            policy = EvidencePolicy.model_validate(p["evidence_policy"]) if p.get("evidence_policy") else None
            report = evaluate_evidence_freshness(p["evidence_records"], p["as_of_date"], policy)
            data["evidence_freshness"] = report.model_dump(mode="json")
            if report.auto_approval_blocked:
                blocked = True
                reasons += report.blocked_reasons
        out_sources = list(srcs)
        for item in packet.items:
            if item.source:
                out_sources.append({"source": item.source, "record_id": item.item_id})
        out_sources.append({"record_id": packet.packet_id, "sha256": packet.payload_digest})
        return {"specialist": name, "status": "ok", "confidence": 0.9, "needs_human": True,
                "human_handoff_reason": " ".join(reasons) or f"Packet {packet.packet_id} awaits {role} sign-off.",
                "sources": out_sources, "data": {**data, "auto_approval_blocked": blocked}}

    return _guarded(name, srcs, run)
