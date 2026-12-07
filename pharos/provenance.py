"""Export structural lineage from one saved Pharos recovery result, offline."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any

from pydantic import ValidationError

from .schemas import DecisionResult, DocumentRef, Evidence

MAX_RESULT_BYTES = 32 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")


def recovery_lineage(result: DecisionResult) -> dict:
    """Index declared links; never check source bytes, quote entailment or issuer."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    by_hash: dict[str, list[tuple[int, DocumentRef]]] = defaultdict(list)
    by_option: dict[str, list[str]] = defaultdict(list)

    def put(path: str, kind: str, **payload) -> None:
        nodes[path] = {"id": path, "kind": kind, **payload}

    def edge(origin: str, target: str, relation: str) -> None:
        edges.append({"from": origin, "to": target, "relation": relation})

    def identify_declaration(evidence: Evidence) -> tuple[str, int | None]:
        if evidence.role == "facts":
            return "caller_assertion", None
        if not _SHA256.fullmatch(evidence.sha256) or not evidence.quote.strip():
            return "invalid_locator", None
        same_hash = by_hash.get(evidence.sha256, [])
        matched = [(i, doc) for i, doc in same_hash
                   if (doc.role, doc.name, doc.revision) == (evidence.role, evidence.document, evidence.revision)]
        if not matched:
            return ("document_metadata_mismatch" if same_hash else "document_not_listed"), None
        if len(matched) != 1:
            return "ambiguous_document_ref", None
        i, doc = matched[0]
        if not 1 <= evidence.page <= doc.pages:
            return "page_out_of_bounds", None
        if evidence.page in doc.unreadable_pages:
            return "unreadable_page", None
        return ("document_ref_matched" if evidence.verified else "unverified_document_quote"), i

    def citations(origin: str, collection_path: str, supplied: list[Evidence]) -> None:
        for i, evidence in enumerate(supplied):
            path = f"{collection_path}/{i}"
            disposition, index = identify_declaration(evidence)
            put(path, "evidence", status=disposition, document=evidence.document, role=evidence.role,
                revision=evidence.revision, sha256=evidence.sha256, page=evidence.page, quote=evidence.quote,
                declared_provenance=evidence.provenance_kind, reported_local_verification=evidence.verified)
            edge(origin, path, "declares_citation")
            if index is not None:
                edge(path, f"/documents/{index}", "matches_document_reference")

    def field(parent: str, name: str, value: Any, evidence_name: str, supplied: list[Evidence]) -> None:
        path = f"{parent}/{name}"
        put(path, "claim", value=value, status="missing_value" if value is None else "declared",
            citation_status="declared_citations" if supplied else "uncited")
        edge(parent, path, "has_claim")
        citations(path, f"{parent}/{evidence_name}", supplied)

    def untyped(parent: str, field_name: str, value: Any) -> None:
        path = f"{parent}/{field_name}"
        put(path, "claim", value=value, status="missing_value" if value is None else "uncited",
            citation_status="no_typed_document_citation")
        edge(parent, path, "has_claim")

    put("", "recovery_result", case_id=result.case_id, version=result.version, inputs_hash=result.inputs_hash)
    for i, doc in enumerate(result.documents):
        path = f"/documents/{i}"
        put(path, "document_reference", document_kind=doc.kind, **doc.model_dump(mode="json", exclude={"kind"}))
        edge("", path, "lists_document")
        by_hash[doc.sha256].append((i, doc))

    for i, check in enumerate(result.requirement_checks):
        path = f"/requirement_checks/{i}"
        put(path, "requirement_check", field=check.field, label=check.label, verdict=check.verdict)
        edge("", path, "contains_check")
        data = check.model_dump(mode="json")
        field(path, "requirement", data["requirement"], "requirement_evidence", check.requirement_evidence)
        field(path, "submittal_value", data["submittal_value"], "submittal_evidence", check.submittal_evidence)
    for i, finding in enumerate(result.findings):
        path = f"/findings/{i}"
        put(path, "finding", key=finding.key, label=finding.label, topic=finding.topic, title=finding.title,
            required_citations="declared_citations" if finding.requirement_evidence else "uncited",
            supplier_citations="declared_citations" if finding.supplier_evidence else "uncited")
        edge("", path, "contains_finding")
        citations(path, f"{path}/requirement_evidence", finding.requirement_evidence)
        citations(path, f"{path}/supplier_evidence", finding.supplier_evidence)

    for i, option in enumerate(result.options):
        path = f"/options/{i}"
        option_id = option.get("id")
        put(path, "option", option_id=option_id, option_type=option.get("type"),
            status="declared" if isinstance(option_id, str) and option_id.strip() else "missing_id")
        edge("", path, "contains_option")
        if isinstance(option_id, str) and option_id.strip():
            by_option[option_id].append(path)
    for i, option in enumerate(result.options):
        path = f"/options/{i}"
        for name in ("handoff_week_best", "handoff_week_conservative", "incremental_cost"):
            untyped(path, name, option.get(name))
        quote_ids = option.get("quote_ids")
        if isinstance(quote_ids, list):
            for j, qid in enumerate(quote_ids):
                quote_path = f"{path}/quote_ids/{j}"
                if not isinstance(qid, str) or not qid.strip():
                    put(quote_path, "quote_reference", status="invalid_identifier")
                else:
                    linked = by_option.get(qid, [])
                    put(quote_path, "quote_reference", quote_id=qid,
                        status=("self_declared" if linked == [path] else "matched_option"
                                if len(linked) == 1 else "ambiguous_option" if linked else "no_option_with_id"))
                    if len(linked) == 1 and linked[0] != path:
                        edge(quote_path, linked[0], "references_option_id")
                edge(path, quote_path, "lists_quote_id")
        if option.get("quote_intake_evidence") is not None:
            # This extension accepts unchecked caller data, including strings,
            # maps or document-looking objects. Record presence, not content.
            intake_path = f"{path}/quote_intake_evidence"
            put(intake_path, "untyped_intake", status="unverified_payload_not_traversed")
            edge(path, intake_path, "reports_untyped_intake")

    for name in ("buyer_plan_id", "recommended_option_id", "baseline_plan", "substitute_plan", "best_schedule_plan"):
        raw = getattr(result, name)
        option_id = raw.option_id if name.endswith("_plan") and raw is not None else raw
        path = f"/{name}"
        linked = by_option.get(option_id, [])
        put(path, "option_reference", option_id=option_id,
            status=("not_reported" if option_id is None else "matched_option" if len(linked) == 1
                    else "ambiguous_option" if linked else "no_option_with_id"))
        edge("", path, "reports_option_reference")
        if len(linked) == 1:
            edge(path, linked[0], "references_option_id")
    for name in ("answer", "recommendation"):
        untyped("", name, getattr(result, name))
    return {
        "format": "pharos/recovery-lineage-v1", "nodes": list(nodes.values()), "edges": edges,
        "limitations": [
            "Links reflect structure declared in this result, not proof of semantic support or causal dependencies.",
            "Matching document metadata is not checking source bytes, local quotations, or issuer authenticity.",
            "Only typed requirement/finding citations and explicit option IDs are traversed; remaining prose and tool handoffs are not inferred.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="Saved DecisionResult JSON; output is written to stdout.")
    args = parser.parse_args(argv)
    try:
        with args.result.open("rb") as file:
            body = file.read(MAX_RESULT_BYTES + 1)
        if len(body) > MAX_RESULT_BYTES:
            raise ValueError("Decision result exceeds the export byte budget.")
        decision = DecisionResult.model_validate_json(body)
        graph = recovery_lineage(decision)
        payload = json.dumps(graph, ensure_ascii=False, indent=2, allow_nan=False)
    except ValidationError:
        parser.error("Input is not a valid Pharos recovery result.")
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
