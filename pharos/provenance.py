"""End-to-end Decision Provenance DAG and Fabrication Audit (T9.9, T9.15)."""
from __future__ import annotations

import hashlib
import re
from collections import deque
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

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
                    status="verified" if ev.get("verified", True) else "unverified",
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
    category: Literal["vendor", "product", "model_number", "quantity", "quote", "document"]
    claim: str
    location: str
    reason: str


class FabricationAuditReport(BaseModel):
    passed: bool
    checked_claims: int
    unanchored_count: int
    flags: list[FabricationFlag] = Field(default_factory=list)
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
        for k, v in obj.items():
            if k in keys and v is not None and v != "":
                found.append((f"{path}.{k}", k, v))
            found.extend(_walk_field_values(v, keys, f"{path}.{k}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_walk_field_values(item, keys, f"{path}[{idx}]"))
    return found


def run_fabrication_audit(
    output: BaseModel | dict[str, Any],
    source_documents: list[Any] | None = None,
    *,
    source_texts: dict[str, str] | None = None,
    allowed_vendors: list[str] | None = None,
    allowed_models: list[str] | None = None,
) -> FabricationAuditReport:
    """Audit tool output against input documents/records for unanchored claims."""
    data = _as_dict(output)
    doc_texts, doc_hashes, full_corpus = _build_corpus(source_documents, source_texts)
    flags: list[FabricationFlag] = []
    checked = 0

    # 1. Audit quotes & document references
    for loc, ev in _walk_evidence(data):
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
        if doc_texts:
            target_text = doc_texts.get(doc_name, full_corpus)
            if not _text_contains(target_text, quote):
                flags.append(FabricationFlag(
                    category="quote",
                    claim=quote,
                    location=loc,
                    reason=f"Quote not found in source document '{doc_name or 'corpus'}'.",
                ))

    # 2. Audit vendor names
    vendor_entries = _walk_field_values(data, {"vendor", "manufacturer", "supplier", "legal_name"})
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

    passed = len(flags) == 0
    summary = (
        f"Fabrication audit passed ({checked} claims verified)."
        if passed
        else f"Fabrication audit flagged {len(flags)} unanchored claim(s) out of {checked} checked."
    )
    return FabricationAuditReport(
        passed=passed,
        checked_claims=checked,
        unanchored_count=len(flags),
        flags=flags,
        summary=summary,
    )
