"""Export structural lineage from one saved Pharos recovery result, offline."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import hashlib
from collections import deque
from decimal import Decimal
from pathlib import Path
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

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


# --- Decision provenance DAG and fabrication audit (additive; recovery_lineage above is unchanged) ---

NodeKind = Literal[
    "source_document",
    "extracted_fact",
    "specialist_tool",
    "guardrail_check",
    "recommendation",
]


class ProvenanceNode(BaseModel):
    """A typed node in the decision provenance DAG."""

    node_id: str
    kind: NodeKind
    label: str
    document: str | None = None
    sha256: str | None = None
    page: int | None = None
    quote: str | None = None
    tool_name: str | None = None
    status: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProvenanceEdge(BaseModel):
    """A directed dependency edge from upstream evidence/tool to downstream node."""

    source_id: str
    target_id: str
    relation: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProvenanceGraph(BaseModel):
    """Directed acyclic graph tracing a recommendation back to source documents."""

    case_id: str | None = None
    nodes: list[ProvenanceNode] = Field(default_factory=list)
    edges: list[ProvenanceEdge] = Field(default_factory=list)
    root_ids: list[str] = Field(default_factory=list)
    recommendation_id: str | None = None

    def trace_back(self, node_id: str) -> list[ProvenanceNode]:
        """Return all upstream ancestor nodes (including node_id) in BFS order."""
        by_id = {n.node_id: n for n in self.nodes}
        if node_id not in by_id:
            return []
        parents: dict[str, list[str]] = {}
        for edge in self.edges:
            parents.setdefault(edge.target_id, []).append(edge.source_id)
        visited: list[ProvenanceNode] = []
        seen: set[str] = set()
        queue = deque([node_id])
        while queue:
            cur = queue.popleft()
            if cur in seen:
                continue
            seen.add(cur)
            if cur in by_id:
                visited.append(by_id[cur])
            for parent in parents.get(cur, []):
                if parent not in seen:
                    queue.append(parent)
        return visited

    def is_acyclic(self) -> bool:
        """Verify the provenance graph is a valid DAG."""
        adj: dict[str, list[str]] = {n.node_id: [] for n in self.nodes}
        indeg: dict[str, int] = {n.node_id: 0 for n in self.nodes}
        for edge in self.edges:
            if edge.source_id in adj and edge.target_id in indeg:
                adj[edge.source_id].append(edge.target_id)
                indeg[edge.target_id] += 1
        q = deque([nid for nid, deg in indeg.items() if deg == 0])
        visited = 0
        while q:
            cur = q.popleft()
            visited += 1
            for nxt in adj[cur]:
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)
        return visited == len(self.nodes)


def _as_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="python")
    if isinstance(obj, dict):
        return obj
    return {}


def _fact_id(doc: str, page: int | None, quote: str) -> str:
    digest = hashlib.sha256(f"{doc}|{page}|{quote}".encode("utf-8")).hexdigest()[:12]
    return f"fact:{digest}"


def build_decision_provenance(
    decision: BaseModel | dict[str, Any],
    *,
    submittal_check: BaseModel | dict[str, Any] | None = None,
    screen_result: BaseModel | dict[str, Any] | None = None,
    compare_result: BaseModel | dict[str, Any] | None = None,
    documents: list[BaseModel | dict[str, Any]] | None = None,
) -> ProvenanceGraph:
    """Build an end-to-end Decision Provenance DAG from decision & specialist outputs."""
    dec = _as_dict(decision)
    case_id = dec.get("case_id")

    nodes_by_id: dict[str, ProvenanceNode] = {}
    edges_seen: set[tuple[str, str, str]] = set()
    edges: list[ProvenanceEdge] = []
    root_ids: list[str] = []

    def add_node(node: ProvenanceNode) -> str:
        if node.node_id not in nodes_by_id:
            nodes_by_id[node.node_id] = node
            if node.kind == "source_document":
                root_ids.append(node.node_id)
        return node.node_id

    def add_edge(source_id: str, target_id: str, relation: str, **metadata: Any) -> None:
        key = (source_id, target_id, relation)
        if key not in edges_seen:
            edges_seen.add(key)
            edges.append(ProvenanceEdge(source_id=source_id, target_id=target_id, relation=relation, metadata=metadata))

    def ensure_doc(name: str, sha256: str | None = None, role: str | None = None, pages: int | None = None, revision: str | None = None) -> str:
        doc_id = f"doc:{sha256[:12]}" if sha256 else f"doc:{name}"
        add_node(
            ProvenanceNode(
                node_id=doc_id,
                kind="source_document",
                label=name,
                document=name,
                sha256=sha256,
                metadata={k: v for k, v in {"role": role, "pages": pages, "revision": revision}.items() if v is not None},
            )
        )
        return doc_id

    for raw_doc in (documents or []) + list(dec.get("documents") or []):
        d = _as_dict(raw_doc)
        if d.get("name"):
            ensure_doc(
                str(d["name"]),
                sha256=d.get("sha256"),
                role=d.get("role"),
                pages=d.get("pages"),
                revision=d.get("revision"),
            )

    def link_evidence(ev_list: list[Any], tool_node_id: str, context_label: str) -> None:
        for raw_ev in ev_list or []:
            ev = _as_dict(raw_ev)
            doc_name = str(ev.get("document") or "unknown")
            sha = ev.get("sha256")
            page = ev.get("page")
            quote = str(ev.get("quote") or "").strip()
            doc_id = ensure_doc(doc_name, sha256=sha, role=ev.get("role"), revision=ev.get("revision"))
            fid = _fact_id(doc_name, page, quote)
            add_node(
                ProvenanceNode(
                    node_id=fid,
                    kind="extracted_fact",
                    label=f"{context_label} (p.{page})" if page else context_label,
                    document=doc_name,
                    sha256=sha,
                    page=page,
                    quote=quote,
                    status="reported_verified" if ev.get("verified") is True else "unverified",
                )
            )
            add_edge(doc_id, fid, "cited_by")
            add_edge(fid, tool_node_id, "evaluated_by")

    # Specialist tools
    tool_ids: list[str] = []

    if submittal_check is not None:
        sc = _as_dict(submittal_check)
        sc_id = add_node(
            ProvenanceNode(
                node_id="tool:check_submittal",
                kind="specialist_tool",
                label="check_submittal",
                tool_name="check_submittal",
                status="completed",
                metadata={"counts": sc.get("counts") or {}, "meta": sc.get("meta") or {}},
            )
        )
        tool_ids.append(sc_id)
        for req in sc.get("requirements") or []:
            r = _as_dict(req)
            lbl = str(r.get("label") or r.get("field") or "requirement")
            link_evidence(r.get("requirement_evidence") or [], sc_id, f"req:{lbl}")
            link_evidence(r.get("submittal_evidence") or [], sc_id, f"sub:{lbl}")

    if screen_result is not None:
        sr = _as_dict(screen_result)
        sr_id = add_node(
            ProvenanceNode(
                node_id="tool:screen_consequences",
                kind="specialist_tool",
                label="screen_consequences",
                tool_name="screen_consequences",
                status="completed",
                metadata={"meta": sr.get("meta") or {}},
            )
        )
        tool_ids.append(sr_id)
        for finding in sr.get("findings") or []:
            f = _as_dict(finding)
            lbl = str(f.get("title") or f.get("key") or "finding")
            link_evidence(f.get("requirement_evidence") or [], sr_id, f"req:{lbl}")
            link_evidence(f.get("supplier_evidence") or [], sr_id, f"sup:{lbl}")

    if compare_result is not None:
        cr = _as_dict(compare_result)
        cr_id = add_node(
            ProvenanceNode(
                node_id="tool:compare_substitution",
                kind="specialist_tool",
                label="compare_substitution",
                tool_name="compare_substitution",
                status="completed",
                metadata={"meta": cr.get("meta") or {}},
            )
        )
        tool_ids.append(cr_id)
        for diff in cr.get("differences") or []:
            df = _as_dict(diff)
            link_evidence(df.get("evidence") or [], cr_id, str(df.get("label") or df.get("field") or "diff"))

    # Primary decision tool
    dec_id = add_node(
        ProvenanceNode(
            node_id="tool:decide_and_ask",
            kind="specialist_tool",
            label="decide_and_ask",
            tool_name="decide_and_ask",
            status=str(dec.get("answer") or "evaluated"),
            metadata={
                "version": dec.get("version"),
                "inputs_hash": dec.get("inputs_hash"),
                "confidence": dec.get("confidence"),
                "meta": dec.get("meta") or {},
            },
        )
    )
    for tid in tool_ids:
        add_edge(tid, dec_id, "supports")

    for req in dec.get("requirement_checks") or []:
        r = _as_dict(req)
        lbl = str(r.get("label") or r.get("field") or "requirement")
        link_evidence(r.get("requirement_evidence") or [], dec_id, f"req:{lbl}")
        link_evidence(r.get("submittal_evidence") or [], dec_id, f"sub:{lbl}")

    for finding in dec.get("findings") or []:
        f = _as_dict(finding)
        lbl = str(f.get("title") or f.get("key") or "finding")
        link_evidence(f.get("requirement_evidence") or [], dec_id, f"req:{lbl}")
        link_evidence(f.get("supplier_evidence") or [], dec_id, f"sup:{lbl}")

    # Guardrail checks
    guardrail_ids: list[str] = []
    meta = _as_dict(dec.get("meta"))
    for event, count in (meta.get("guardrail_log") or {}).items():
        gid = add_node(
            ProvenanceNode(
                node_id=f"guardrail:{event}",
                kind="guardrail_check",
                label=f"guardrail:{event}",
                status="triggered",
                metadata={"count": count},
            )
        )
        add_edge(dec_id, gid, "guarded_by")
        guardrail_ids.append(gid)

    # Zero-false-approval / no-auto-award guardrail invariant
    no_award_id = add_node(
        ProvenanceNode(
            node_id="guardrail:no_auto_award",
            kind="guardrail_check",
            label="pre_screen_only_no_award",
            status="enforced" if dec.get("decision_confidence") is None else "violated",
            metadata={
                "decision_confidence": dec.get("decision_confidence"),
                "needs_human_count": len(dec.get("needs_human") or []),
            },
        )
    )
    add_edge(dec_id, no_award_id, "guarded_by")
    guardrail_ids.append(no_award_id)

    # Final recommendation node
    rec_label = str(dec.get("recommendation") or dec.get("headline") or dec.get("buyer_action") or "recommendation")
    rec_id = add_node(
        ProvenanceNode(
            node_id="recommendation:final",
            kind="recommendation",
            label=rec_label,
            status=str(dec.get("buyer_action") or dec.get("answer") or "pending"),
            metadata={
                "answer": dec.get("answer"),
                "buyer_action": dec.get("buyer_action"),
                "buyer_plan_id": dec.get("buyer_plan_id"),
                "recommended_option_id": dec.get("recommended_option_id"),
            },
        )
    )
    add_edge(dec_id, rec_id, "supports")
    for gid in guardrail_ids:
        add_edge(gid, rec_id, "supports")

    return ProvenanceGraph(
        case_id=case_id,
        nodes=list(nodes_by_id.values()),
        edges=edges,
        root_ids=root_ids,
        recommendation_id=rec_id,
    )


# ---------------------------------------------------------------------------
# Fabrication Audit (T9.15)
# ---------------------------------------------------------------------------

class FabricationFlag(BaseModel):
    category: Literal["vendor", "product", "model_number", "quantity", "quote", "document",
                      "milestone", "cost", "action"]
    claim: str
    location: str
    reason: str


class DecisionClaimResult(BaseModel):
    category: str
    claim: str
    location: str
    supported: bool
    citations: list[dict[str, Any]] = Field(default_factory=list)
    derived: bool = False
    derivation: str | None = None
    inputs: list[str] = Field(default_factory=list)


class FabricationAuditReport(BaseModel):
    passed: bool
    checked_claims: int
    unanchored_count: int
    flags: list[FabricationFlag] = Field(default_factory=list)
    claim_results: list[DecisionClaimResult] = Field(default_factory=list)
    summary: str


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).casefold().strip()


def _alnum_tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.casefold())


def _text_contains(haystack: str, needle: str) -> bool:
    if not needle:
        return False
    nh = _norm(haystack)
    nn = _norm(needle)
    if nn in nh:
        return True
    # Fallback: contiguous token subsequence check for formatting/punctuation differences
    ht = _alnum_tokens(haystack)
    nt = _alnum_tokens(needle)
    if not nt:
        return False
    if len(nt) == 1:
        return nt[0] in ht
    n_str = " ".join(nt)
    h_str = " ".join(ht)
    return n_str in h_str


def _build_corpus(
    source_documents: list[Any] | None,
    source_texts: dict[str, str] | None,
) -> tuple[dict[str, str], dict[str, str], str]:
    doc_texts: dict[str, str] = {}
    doc_hashes: dict[str, str] = {}
    if source_texts:
        for name, txt in source_texts.items():
            doc_texts[name] = str(txt)
    for item in source_documents or []:
        if isinstance(item, str):
            doc_texts[f"doc_{len(doc_texts)}"] = item
            continue
        d = _as_dict(item)
        name = str(d.get("name") or d.get("document") or f"doc_{len(doc_texts)}")
        if d.get("sha256"):
            doc_hashes[name] = str(d["sha256"])
        parts: list[str] = []
        if d.get("text"):
            parts.append(str(d["text"]))
        if d.get("content"):
            parts.append(str(d["content"]))
        for pg in d.get("pages") or []:
            if isinstance(pg, dict) and pg.get("text"):
                parts.append(str(pg["text"]))
            elif isinstance(pg, str):
                parts.append(pg)
        if d.get("data") is not None:
            parts.append(str(d["data"]))
        if parts:
            doc_texts[name] = "\n".join(parts)
    full_corpus = "\n".join(doc_texts.values())
    return doc_texts, doc_hashes, full_corpus


def _walk_evidence(obj: Any, path: str = "root") -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="python")
    if isinstance(obj, dict):
        if "quote" in obj and ("document" in obj or "page" in obj):
            found.append((path, obj))
        for k, v in obj.items():
            found.extend(_walk_evidence(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_walk_evidence(item, f"{path}[{idx}]"))
    return found


def _walk_field_values(obj: Any, keys: set[str], path: str = "root") -> list[tuple[str, str, Any]]:
    found: list[tuple[str, str, Any]] = []
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="python")
    if isinstance(obj, dict):
        if "quote" in obj and ("document" in obj or "page" in obj):
            return found
        for k, v in obj.items():
            if k in keys and v is not None and v != "":
                found.append((f"{path}.{k}", k, v))
            found.extend(_walk_field_values(v, keys, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_walk_field_values(item, keys, f"{path}[{idx}]"))
    return found


_DECISION_FIELDS = {
    "vendor": {"vendor", "supplier", "manufacturer", "legal_name", "selected_vendor", "recommended_vendor"},
    "milestone": {"week", "milestone", "milestone_week", "delivery_week", "arrival_week", "handoff_week",
                  "handoff_week_best", "handoff_week_conservative", "lead_time_weeks"},
    "cost": {"cost", "incremental_cost", "price", "total_cost", "premium", "capex_price"},
    "action": {"recommendation", "headline", "buyer_action", "action", "decision", "answer"},
}
_WEEK = re.compile(r"\b(?:week\s*#?\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s+weeks?)\b", re.I)
_MONEY = re.compile(r"(?:[$€£]|\b(?:USD|EUR|GBP|CAD|AUD|INR)\s*)\d[\d,]*(?:\.\d+)?", re.I)
_ACTION_VENDOR = re.compile(
    r"\b(?:switch\s+to|award\s+to|select|retain|replace\s+with)\s+(.+?)"
    r"(?=\s+(?:for|by|in|at|on|with|starting|from|effective|week)\b|[,;.!?\n]|$)", re.I
)


def _decision_claims(data: dict[str, Any]) -> list[tuple[str, str, str]]:
    claims = []
    for category, fields in _DECISION_FIELDS.items():
        for location, key, value in _walk_field_values(data, fields):
            if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
                continue
            claim = str(value).strip()
            if not claim:
                continue
            if category == "milestone" and re.fullmatch(r"\d+(?:\.\d+)?", claim):
                claim = f"{claim} weeks" if key == "lead_time_weeks" else f"week {claim}"
            claims.append((category, location, claim))
            if category == "action":
                claims.extend(("milestone", location, m[0]) for m in _WEEK.finditer(claim))
                claims.extend(("cost", location, m[0]) for m in _MONEY.finditer(claim))
                claims.extend(("vendor", location, m[1].strip()) for m in _ACTION_VENDOR.finditer(claim))
    return list(dict.fromkeys(claims))


def _claim_in_quote(category: str, claim: str, quote: str) -> bool:
    if category == "cost":
        quote = re.sub(r"(?<=\d),(?=\d{3}\b)", "", quote)
        claim = re.sub(r"(?<=\d),(?=\d{3}\b)", "", claim)
        if re.fullmatch(r"\d+(?:\.\d+)?", claim):
            return any(re.search(rf"(?<![\d.]){re.escape(claim)}(?![\d.]\d|\d)", m[0])
                       for m in _MONEY.finditer(quote))
    needle = _norm(claim).rstrip(".!?")
    return bool(re.search(rf"(?<!\w){re.escape(needle)}(?!\w|[.,]\d)", _norm(quote)))


_PATH_TOKEN = re.compile(r"\.([^.\[\]]+)|\[(\d+)\]")
_VERDICT_KEYS = {"answer", "action", "decision", "buyer_action"}
_NARRATIVE_KEYS = {"headline", "recommendation", "buyer_action", "next_action", "summary"}
_PLAN_WEEK_KEYS = {"handoff_week_best", "handoff_week_conservative"}
_CALC_NUMERIC_KEYS = {"requested_recovery_weeks", "target_weeks", "recovery_weeks_best", "recovery_weeks_conservative",
                      "substitute_recovery_weeks", "hard_deadline_week", "handoff_week_best",
                      "handoff_week_conservative", "ready_week", "baseline_week"}
_VERDICT_LABEL = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")


def _container(data: Any, location: str) -> tuple[Any, str]:
    """Return (dict holding the field, field name) for a root.a.b[0].c location."""
    node: Any = data
    parent: Any = None
    key = ""
    for match in _PATH_TOKEN.finditer(location[len("root"):]):
        parent = node
        key = match.group(1) or ""
        try:
            node = node[match.group(1)] if match.group(1) is not None else node[int(match.group(2))]
        except (KeyError, IndexError, TypeError):
            return None, key
    return parent, key


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return float(value)


def _claim_number(claim: str) -> float | None:
    found = re.search(r"\d+(?:\.\d+)?", claim)
    return float(found.group(0)) if found else None


def _plan_derivation(plan: dict[str, Any], value: float) -> tuple[bool, str, list[str]]:
    """Check a plan handoff week against the per-line ready weeks it is computed from."""
    lines = [line for line in plan.get("line_actions") or [] if isinstance(line, dict)]
    ready = [(line, _num(line.get("ready_week"))) for line in lines]
    if not lines or any(week is None for _, week in ready):
        return False, "The plan carries no complete per-line ready weeks to recompute this handoff week from.", []
    inputs = [f"{line.get('line_id') or line.get('name') or 'line'}.ready_week={week:g}"
              + (f" ({line['source']})" if line.get("source") else "") for line, week in ready]
    expected = max(week for _, week in ready)
    if abs(expected - value) > 1e-9:
        return False, f"Recomputed handoff week is {expected:g} from the line ready weeks, not {value:g}.", inputs
    return True, "handoff week = latest line ready_week in the plan line_actions", inputs


def _derived_support(data: dict[str, Any], category: str, location: str, claim: str) -> tuple[str, list[str]] | None:
    """Anchor a computed (non-verbatim) claim to the output's own calculation inputs; None if not derivable."""
    holder, key = _container(data, location)
    value = _claim_number(claim)
    if isinstance(holder, dict) and key in _PLAN_WEEK_KEYS and value is not None and category == "milestone":
        if "line_actions" in holder:
            ok, how, inputs = _plan_derivation(holder, value)
            return (how, inputs) if ok else None
        for plan in (data.get("baseline_plan"), data.get("substitute_plan"), data.get("best_schedule_plan")):
            if (isinstance(plan, dict) and holder.get("id") and plan.get("option_id") == holder.get("id")
                    and _num(plan.get(key)) == value):
                ok, how, inputs = _plan_derivation(plan, value)
                if ok:
                    return f"restates {plan.get('option_id')} plan {key}; {how}", inputs
        return None
    if (isinstance(holder, dict) and key in _VERDICT_KEYS and category == "action"
            and isinstance(holder.get(key), str) and _VERDICT_LABEL.fullmatch(holder[key])):
        return "enumerated verdict label produced by the decision rules; it carries no factual quantity", []
    return None


def _restated_calc_number(data: Any, number: float) -> list[str]:
    found: list[str] = []
    for loc, _key, val in _walk_field_values(data, _CALC_NUMERIC_KEYS):
        if _num(val) == number:
            found.append(loc)
    return found[:4]


def run_fabrication_audit(
    output: BaseModel | dict[str, Any],
    source_documents: list[Any] | None = None,
    *,
    source_texts: dict[str, str] | None = None,
    allowed_vendors: list[str] | None = None,
    allowed_models: list[str] | None = None,
    decision_claims: bool | None = None,
    citations: list[dict[str, Any]] | None = None,
) -> FabricationAuditReport:
    """Audit tool output against input documents/records for unanchored claims."""
    data = _as_dict(output)
    doc_texts, doc_hashes, full_corpus = _build_corpus(source_documents, source_texts)
    flags: list[FabricationFlag] = []
    checked = 0
    if decision_claims is None:
        decision_claims = bool(_DECISION_FIELDS["action"] & data.keys())
    valid_citations = []

    # 1. Audit quotes & document references
    for loc, ev in _walk_evidence(data) + _walk_evidence(citations or [], "sources"):
        checked += 1
        quote = str(ev.get("quote") or "").strip()
        doc_name = str(ev.get("document") or "")
        ev_sha = ev.get("sha256")
        if not quote:
            flags.append(FabricationFlag(
                category="quote", claim="", location=loc, reason="Evidence entry has an empty quote.",
            ))
            continue
        if doc_name and doc_name in doc_hashes and ev_sha and doc_hashes[doc_name] != ev_sha:
            flags.append(FabricationFlag(
                category="document",
                claim=f"{doc_name} ({ev_sha})",
                location=loc,
                reason=f"SHA-256 mismatch against source document {doc_name}.",
            ))
            continue
        if decision_claims:
            target_text = doc_texts.get(doc_name, "")
            if not _claim_in_quote("quote", quote, target_text):
                flags.append(FabricationFlag(
                    category="quote", claim=quote, location=loc,
                    reason=f"Quote not found in the named source '{doc_name}'.",
                ))
                continue
            valid_citations.append({"document": doc_name, "page": ev.get("page"), "quote": quote})
            continue
        if doc_texts:
            target_text = doc_texts.get(doc_name, full_corpus)
            if not _text_contains(target_text, quote):
                flags.append(FabricationFlag(
                    category="quote",
                    claim=quote,
                    location=loc,
                    reason=f"Quote not found in source document '{doc_name or 'corpus'}'.",
                ))

    evidence_seen = checked

    # 2. Audit vendor names
    vendor_entries = [] if decision_claims else _walk_field_values(data, {"vendor", "manufacturer", "supplier", "legal_name"})
    allowed_v_norm = {_norm(v) for v in (allowed_vendors or [])}
    for loc, _k, val in vendor_entries:
        if not isinstance(val, str):
            continue
        checked += 1
        v_norm = _norm(val)
        anchored = (v_norm in allowed_v_norm) if allowed_vendors is not None else False
        if not anchored and full_corpus:
            anchored = _text_contains(full_corpus, val)
        if (allowed_vendors is not None or full_corpus) and not anchored:
            flags.append(FabricationFlag(
                category="vendor",
                claim=val,
                location=loc,
                reason=f"Vendor '{val}' is not anchored in source documents or allowed vendor registry.",
            ))

    # 3. Audit model numbers / products
    model_entries = _walk_field_values(data, {"offered_model", "model", "model_number", "product"})
    allowed_m_norm = {_norm(m) for m in (allowed_models or [])}
    for loc, _k, val in model_entries:
        if not isinstance(val, str):
            continue
        checked += 1
        m_norm = _norm(val)
        anchored = (m_norm in allowed_m_norm) if allowed_models is not None else False
        if not anchored and full_corpus:
            anchored = _text_contains(full_corpus, val)
        if (allowed_models is not None or full_corpus) and not anchored:
            flags.append(FabricationFlag(
                category="model_number",
                claim=val,
                location=loc,
                reason=f"Model/product '{val}' is not anchored in source documents or allowed models.",
            ))

    # 4. Audit explicit quantities when corpus text is available
    if full_corpus:
        qty_entries = _walk_field_values(data, {"quantity"})
        for loc, _k, val in qty_entries:
            if isinstance(val, (int, float, Decimal)):
                checked += 1
                num_str = str(int(val)) if float(val).is_integer() else str(val).rstrip("0").rstrip(".")
                if not _text_contains(full_corpus, num_str):
                    flags.append(FabricationFlag(
                        category="quantity",
                        claim=num_str,
                        location=loc,
                        reason=f"Quantity '{num_str}' is not anchored in source documents.",
                    ))

    claim_results: list[DecisionClaimResult] = []
    # With no citation of any kind, the supplied source texts are the only anchors: a claim found verbatim in
    # one document is grounded there. Once the caller cites evidence, claims must be carried by those citations.
    text_anchors = bool(decision_claims and evidence_seen == 0 and doc_texts)
    for category, location, claim in _decision_claims(data) if decision_claims else []:
        supporting = [ev for ev in valid_citations if _claim_in_quote(category, claim, ev["quote"])]
        if not supporting and text_anchors:
            supporting = [{"document": name, "page": None, "quote": claim}
                          for name, text in doc_texts.items() if _claim_in_quote(category, claim, text)][:1]
        result = DecisionClaimResult(
            category=category, location=location, claim=claim, supported=bool(supporting), citations=supporting,
        )
        if not supporting:
            derived = _derived_support(data, category, location, claim)
            if derived:
                result.supported, result.derived, result.derivation, result.inputs = True, True, derived[0], derived[1]
        claim_results.append(result)
    # Narrative restatements: a number in a headline/recommendation that equals a calculated field of this output.
    for result in claim_results:
        if result.supported or result.category != "milestone":
            continue
        number = _claim_number(result.claim)
        holder, key = _container(data, result.location)
        if number is not None and isinstance(holder, dict) and key in _NARRATIVE_KEYS:
            sources = [loc for loc in _restated_calc_number(data, number) if loc != result.location]
            if any(r.supported for r in claim_results if r.location in sources) or any(
                    "handoff" not in loc for loc in sources):
                result.supported, result.derived = True, True
                result.derivation = "number restates a calculated field of the same output"
                result.inputs = sources
    # Narrative sentences: derived only when everything quantitative in them is verified or derived.
    calc = [name for name in ("requirement_checks", "findings", "baseline_plan", "substitute_plan", "options", "arrival")
            if data.get(name)] if isinstance(data, dict) else []
    for result in claim_results:
        if result.supported or result.category != "action" or not calc:
            continue
        holder, key = _container(data, result.location)
        if not (isinstance(holder, dict) and key in _NARRATIVE_KEYS):
            continue
        siblings = [r for r in claim_results if r.location == result.location and r.category != "action"]
        if all(r.supported for r in siblings):
            result.supported, result.derived = True, True
            result.derivation = ("narrative composed from the output's own calculated fields; every number, cost "
                                 "and vendor it states is separately verified or derived")
            result.inputs = calc
    for result in claim_results:
        if not result.supported:
            flags.append(FabricationFlag(
                category=result.category, claim=result.claim, location=result.location,
                reason="No verified citation contains this decision claim, and it is not derivable from the "
                       "output's own calculation inputs.",
            ))
    checked = len(claim_results) if decision_claims else checked
    passed = checked > 0 and not flags
    summary = (
        f"Fabrication audit passed ({checked} claims verified)."
        if passed
        else f"Fabrication audit found {len(flags)} issue(s) and checked {checked} claim(s)."
    )
    return FabricationAuditReport(
        passed=passed,
        checked_claims=checked,
        unanchored_count=len(flags),
        flags=flags,
        claim_results=claim_results,
        summary=summary,
    )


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
