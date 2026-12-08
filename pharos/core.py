"""Shared core: the three tools, used identically by the MCP server, the API and the UI."""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import Any, Iterator, Optional

from .compare import check_submittal as _check_submittal
from .compare import compare as _compare
from .context import CaseContext, build_context, resolve_schedule
from .decide import decide as _decide
from .discovery import find_alternatives as _find_alternatives
from .ingest import DocumentLimitError, ParsedDocument, load_document
from .quote_intake import ExpediteImport, ExpediteIntake, preview_expedite
from .schemas import (
    CaseInput,
    CompareResult,
    BuyerSnapshot,
    DecisionDiff,
    DecisionResult,
    DocumentInput,
    PublicCatalogueSearch,
    ScreenResult,
)
from .screen import screen as _screen
from .store import Store
from .telemetry import measured, measurement

_DEFAULT_STORE: Optional[Store] = None
_DEFAULT_STORE_LOCK = threading.Lock()
_REQUEST_STORE: ContextVar[Optional[Store]] = ContextVar("pharos_request_store", default=None)


class CaseVersionConflict(ValueError):
    pass


class RecoveryKeyConflict(ValueError):
    pass


class _ReplayRecovery(Exception):
    def __init__(self, response: str) -> None:
        self.response = response


def _replay_recovery(store: Store, case_id: str, receipt: tuple[str, str]) -> None:
    key_hash, request_hash = receipt
    saved = store.recovery_receipt(case_id, key_hash)
    if saved is not None:
        if saved[0] != request_hash:
            raise RecoveryKeyConflict("This recovery key was already used for a different request.")
        raise _ReplayRecovery(saved[1])


def get_store(store: Optional[Store] = None) -> Store:
    global _DEFAULT_STORE
    if store is not None:
        return store
    if (scoped := _REQUEST_STORE.get()) is not None:
        return scoped
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = Store()
        return _DEFAULT_STORE


@contextmanager
def request_store(store: Store) -> Iterator[None]:
    """Scope core calls to one authenticated HTTP request, including sync endpoints."""
    token = _REQUEST_STORE.set(store)
    try:
        yield
    finally:
        _REQUEST_STORE.reset(token)


def has_request_store() -> bool:
    return _REQUEST_STORE.get() is not None


def set_default_store(store: Optional[Store]) -> None:
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        _DEFAULT_STORE = store


MAX_CASE_DOCUMENTS = 64
MAX_CASE_PARSED_PAGES = 1200


class CasePageLimitError(DocumentLimitError):
    """The combined incoming or active case pages exceed the case budget."""


class AmbiguousDocumentRole(ValueError):
    """One request batch cannot silently replace one active singleton with another."""


def _check_singleton_document_roles(batch: Iterable[DocumentInput], label: str) -> None:
    seen: set[str] = set()
    duplicate: set[str] = set()
    for document in batch:
        if document.role == "library":
            continue
        if document.role in seen:
            duplicate.add(document.role)
        seen.add(document.role)
    if duplicate:
        roles = ", ".join(sorted(duplicate))
        raise AmbiguousDocumentRole(
            f"Multiple documents were supplied for singleton roles in {label}: {roles}. "
            "Choose one current document per role; send intentional replacements as a separate revision."
        )


def _check_active_page_budget(documents: Iterable[ParsedDocument]) -> None:
    if sum(len(doc.pages) for doc in documents) > MAX_CASE_PARSED_PAGES:
        raise CasePageLimitError(
            f"Active case documents exceed the combined {MAX_CASE_PARSED_PAGES}-page limit. "
            "Replace large documents with shorter complete versions or use a smaller case."
        )


def checked_path(path: Path, root: Path | None) -> Path:
    resolved = path.resolve()
    if root is not None and not resolved.is_relative_to(root.resolve()):
        raise ValueError("File paths must stay inside the configured document root.")
    return resolved


def restrict_file_access(inp: CaseInput, root: Path) -> CaseInput:
    inp._file_root = root.resolve()
    base = checked_path(Path(inp.package_dir), root) if inp.package_dir else Path.cwd()
    if inp.library_dir:
        checked_path(Path(inp.library_dir), root)
    for document in inp.documents + inp.revised_documents:
        if document.path:
            checked_path(base / document.path, root)
    return inp


def load_manifest(package_dir: str, root: Path | None = None) -> tuple[dict[str, Any], Path]:
    base = checked_path(Path(package_dir), root)
    path = checked_path(base / "manifest.json", root)
    if not path.is_file():
        raise ValueError("Package manifest is missing or unreadable.")
    with path.open("rb") as file:
        raw = file.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("Package manifest exceeds 1 MiB.")
    manifest = json.loads(raw.decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Package manifest must be a JSON object.")
    return manifest, base


def _docs_from_inputs(inputs: list[DocumentInput], base: Optional[Path], root: Path | None) -> list[ParsedDocument]:
    docs = []
    page_count = 0
    for item in inputs:
        if item.path:
            path = checked_path((base or Path.cwd()) / item.path, root)
            item = item.model_copy(update={"path": str(path)})
        doc = load_document(item, base)
        page_count += len(doc.pages)
        if page_count > MAX_CASE_PARSED_PAGES:
            raise CasePageLimitError(
                f"New and revised documents exceed the combined {MAX_CASE_PARSED_PAGES}-page request limit. "
                "Submit fewer or shorter documents."
            )
        docs.append(doc)
    return docs


def _auto_case_id(docs: list[ParsedDocument]) -> str:
    h = hashlib.sha256("".join(sorted(f"{d.role}:{d.sha256}" for d in docs)).encode()).hexdigest()
    return f"case-{h[:10]}"


@contextmanager
def prepare_case(inp: CaseInput, store: Store, *, save_brief: bool = False,
                 receipt: Optional[tuple[str, str]] = None) -> Iterator[CaseContext]:
    """Resolve inputs into a CaseContext, persisting immutable document revisions."""
    base: Optional[Path] = None
    root = inp._file_root
    docs_in = list(inp.documents)
    facts = dict(inp.project_facts or {})
    if inp.offered_model:
        facts["offered_model"] = inp.offered_model
    if inp.equipment_type:
        facts["equipment_type"] = inp.equipment_type
    target = inp.recovery_target_weeks
    title: Optional[str] = None
    if inp.package_dir:
        manifest, base = load_manifest(inp.package_dir, root)
        title = manifest.get("title")
        if not docs_in:
            docs_in = [DocumentInput(**d) for d in manifest.get("documents", [])]
        if target is None and isinstance(manifest.get("recovery_target_weeks"), (int, float)):
            target = float(manifest["recovery_target_weeks"])
        if isinstance(manifest.get("project_facts"), dict):
            facts = {**manifest["project_facts"], **facts}
    if target is not None and (not math.isfinite(target) or target < 0):
        raise ValueError("recovery_target_weeks must be finite and must not be negative")
    if inp.library_dir:
        lib = checked_path(Path(inp.library_dir), root)
        discovered = []
        for f in lib.rglob("*"):
            if f.is_file() and f.suffix.lower() in {".pdf", ".txt", ".csv"}:
                discovered.append(f)
                if len(discovered) + len(docs_in) + len(inp.revised_documents) > MAX_CASE_DOCUMENTS:
                    raise ValueError(f"Use at most {MAX_CASE_DOCUMENTS} documents per request.")
        docs_in.extend(DocumentInput(role="library", path=str(f), name=str(f.relative_to(lib))) for f in sorted(discovered))
    if len(docs_in) + len(inp.revised_documents) > MAX_CASE_DOCUMENTS:
        raise ValueError(f"Use at most {MAX_CASE_DOCUMENTS} documents per request.")
    # Storage retains one active document per non-library role. Do not let
    # incoming list order select which competing submission determines a verdict.
    # The explicitly separated revision batch may intentionally replace a role.
    _check_singleton_document_roles(docs_in, "documents")
    _check_singleton_document_roles(inp.revised_documents, "revised_documents")
    incoming = _docs_from_inputs(docs_in + list(inp.revised_documents), base, root)
    loaded = incoming[:len(docs_in)]

    case_id = inp.case_id
    if case_id is None:
        if not loaded:
            raise ValueError("provide case_id, package_dir or documents")
        case_id = _auto_case_id(loaded)
    writes = bool(incoming or facts or target is not None)
    with store.transaction(write=writes or save_brief):
        if receipt is not None:
            _replay_recovery(store, case_id, receipt)
        if inp.expected_version is not None:
            last = store.latest_decision(case_id)
            actual = last["version"] if last else 0
            if actual != inp.expected_version:
                raise CaseVersionConflict(f"Case is now at version {actual}. Reopen the saved case before applying your update.")
        if writes:
            store.ensure_case(case_id, title)
            for d in incoming:
                store.add_document(case_id, d)
            store.set_case_inputs(case_id, facts or None, target)
        active = store.active_documents(case_id)
        # Check the actual persisted active set before analysis. Any staged writes
        # (including facts and immutable revisions) roll back on rejection.
        _check_active_page_budget(active.values())
        if not active:
            raise ValueError(f"case '{case_id}' has no documents; provide documents or package_dir")
        saved_facts, saved_target = store.case_inputs(case_id)
        yield build_context(case_id, active, saved_facts, saved_target)


@measured
def check_submittal(inp: CaseInput, store: Optional[Store] = None):
    st = get_store(store)
    with prepare_case(inp, st) as ctx:
        return _check_submittal(ctx)


@measured
def find_alternatives(inp: CaseInput, store: Optional[Store] = None, max_candidates: int = 10, *,
                      public_catalogue: PublicCatalogueSearch | None = None):
    st = get_store(store)
    with prepare_case(inp, st) as ctx:
        return _find_alternatives(ctx, max_candidates, public_catalogue=public_catalogue)


@measured
def compare_substitution(inp: CaseInput, store: Optional[Store] = None) -> CompareResult:
    st = get_store(store)
    with prepare_case(inp, st) as ctx:
        return _compare(ctx)


@measured
def screen_consequences(inp: CaseInput, store: Optional[Store] = None) -> ScreenResult:
    st = get_store(store)
    with prepare_case(inp, st) as ctx:
        return _screen(ctx)


def _signature(f: dict[str, Any]) -> str:
    """What a finding rests on: its computed values and quoted evidence (not the revision letter in its prose)."""
    quotes = sorted(e["quote"] for e in (f.get("supplier_evidence") or []) + (f.get("requirement_evidence") or []))
    return json.dumps({"computed": f.get("computed") or {}, "quotes": quotes}, sort_keys=True, default=str)


def _buyer_snapshot(brief: dict[str, Any]) -> BuyerSnapshot:
    selected = (brief.get("buyer_plan_id") or (brief.get("best_schedule_plan") or {}).get("option_id")
                or brief.get("recommended_option_id"))
    option = next((o for o in brief.get("options", []) if o["id"] == selected), {})
    return BuyerSnapshot(
        target_weeks=brief.get("target_weeks"),
        action=brief.get("buyer_action") or "ask",
        option=option.get("description"),
        price=option.get("incremental_cost"),
        handoff_week_best=option.get("handoff_week_best"),
        handoff_week_conservative=option.get("handoff_week_conservative"),
        next_call=brief.get("next_call"),
    )


def _diff(prev: dict[str, Any], new: DecisionResult) -> DecisionDiff:
    pf = {f["key"]: f for f in prev.get("findings", [])}
    nf = {f.key: f for f in new.findings}
    changed, updated, still_open, unchanged_settled = [], [], [], []
    for key, f in nf.items():
        if key in pf:
            before = pf[key]["label"]
            if before != f.label:
                changed.append({"key": key, "title": f.title, "from": before, "to": f.label})
            elif _signature(pf[key]) != _signature(f.model_dump(mode="json")):
                updated.append({"key": key, "title": f.title, "label": f.label, "note": "same label, details changed"})
            elif f.label in {"conclusive", "cleared"}:
                unchanged_settled.append(key)
            else:
                still_open.append(key)
    pm, nm = prev.get("milestone") or {}, new.milestone
    mp = pm.get("max_recoverable_weeks")
    mn = nm.max_recoverable_weeks if nm else None
    moved = bool(nm) and (
        mp != mn or pm.get("baseline_week") != nm.baseline_week or pm.get("alternate_week_best") != nm.alternate_week_best
    ) or (not nm and bool(pm))
    buyer_before = _buyer_snapshot(prev)
    buyer_after = _buyer_snapshot(new.model_dump(mode="json", exclude={"history", "diff"}))
    buyer_changed = buyer_before != buyer_after
    return DecisionDiff(
        from_version=prev["version"],
        to_version=new.version,
        changed=changed,
        updated=updated,
        still_open=still_open,
        unchanged_settled=unchanged_settled,
        new=[k for k in nf if k not in pf],
        removed=[k for k in pf if k not in nf],
        milestone_moved=moved,
        answer_before=prev.get("answer"),
        answer_after=new.answer,
        max_recoverable_before=mp,
        max_recoverable_after=mn,
        buyer_before=buyer_before if buyer_changed else None,
        buyer_after=buyer_after if buyer_changed else None,
    )


def _with_review(res: DecisionResult) -> DecisionResult:
    """Add the common human-handoff block without changing any decision field."""
    items: list[str] = []
    if res.next_call:
        items.append(f"{res.next_call.get('party')}: {res.next_call.get('why')}")
    for check in res.requirement_checks:
        if check.verdict != "complies":
            items.append(f"{check.label}: {check.verdict} ({check.basis})")
    items.extend(res.open)
    items.extend(res.missing_project_facts)
    res.needs_human = list(dict.fromkeys(items))[:30]
    res.confidence_basis = res.evidence_score_basis or (
        "Minimum evidence score across assessed findings; not a probability that a vendor delivers on time."
    )
    res.limitations = [
        "Pre-screen only; Pharos never approves engineering or awards a contract.",
        "Dates and costs are the supplied, cited records; supplier reliability is not forecast.",
        "Open conditions and missing evidence are questions for the named vendor or engineer, not assumptions.",
    ]
    return res


def _decide_prepared(ctx: CaseContext, st: Store) -> DecisionResult:
    prev = st.latest_decision(ctx.case_id)
    if prev is not None and prev["inputs_hash"] == ctx.inputs_hash:
        res = DecisionResult.model_validate(prev)
        res.history = st.history(ctx.case_id)
        return _with_review(res)
    compliance = _check_submittal(ctx, require_readable=False) if ctx.has("spec") else None
    res = _with_review(_decide(ctx, _screen(ctx), compliance))
    res.version = prev["version"] + 1 if prev else 1
    if prev is not None:
        res.diff = _diff(prev, res)
    st.save_decision(
        ctx.case_id, res.version, ctx.inputs_hash, res.answer,
        res.milestone.max_recoverable_weeks if res.milestone else None, json.loads(res.model_dump_json(exclude={"history"})),
    )
    res.history = st.history(ctx.case_id)
    return res


def decide_and_ask(inp: CaseInput, store: Optional[Store] = None, *,
                   idempotency_key: Optional[str] = None) -> DecisionResult:
    st = get_store(store)
    receipt = None
    if idempotency_key is not None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", idempotency_key):
            raise ValueError("Use an idempotency key of 16 to 128 ASCII letters, digits, dashes or underscores.")
        if not inp.case_id or inp.expected_version is None:
            raise ValueError("An idempotent recovery request requires case_id and expected_version.")
        if inp.package_dir is not None or inp.library_dir is not None or any(
            doc.path is not None for doc in inp.documents + inp.revised_documents
        ):
            raise ValueError("Idempotent recovery requires inline documents; file paths can change between calls.")
        canonical = json.dumps(inp.model_dump(), sort_keys=True, separators=(",", ":"), allow_nan=False)
        receipt = (hashlib.sha256(idempotency_key.encode()).hexdigest(), hashlib.sha256(canonical.encode()).hexdigest())
    try:
        if receipt is not None:
            _replay_recovery(st, inp.case_id, receipt)
        with measurement() as finish, prepare_case(inp, st, save_brief=True, receipt=receipt) as ctx:
            result = finish(_decide_prepared(ctx, st))
            if receipt is not None:
                st.save_recovery_receipt(ctx.case_id, *receipt, result.model_dump_json())
            return result
    except _ReplayRecovery as replay:
        return DecisionResult.model_validate_json(replay.response)


def import_expedite(case_id: str, request: ExpediteImport, store: Optional[Store] = None) -> DecisionResult:
    """Append one verified draft; optimistic versioning guards the full read/compute/write."""
    option = preview_expedite(ExpediteIntake(text=request.text, source=request.source, line_id=request.line_id)).option
    if option is None:
        raise ValueError("Resolve the quote preview issues before importing.")
    as_of = date.fromisoformat(request.decision_as_of).isoformat()
    st = get_store(store)
    with st.transaction(write=False):
        last = st.latest_decision(case_id)
        if last is None:
            raise ValueError("Open an existing case before importing a quote.")
        if last["version"] != request.expected_version:
            raise CaseVersionConflict(f"Case is now at version {last['version']}. Reopen it before importing.")
        docs = st.active_documents(case_id)
        _check_active_page_budget(docs.values())
        facts, _ = st.case_inputs(case_id)
        schedule = resolve_schedule(docs, facts) or {}
        if not any(item.get("id") == request.line_id and item.get("requires") is not False
                   for item in schedule.get("items", [])):
            raise ValueError("Select an existing PO line required for the milestone.")
        imported = list(facts.get("imported_expedites") or [])
        if not any(row.get("id") == option["id"] for row in imported):
            imported.append(option)
    return decide_and_ask(CaseInput(case_id=case_id, expected_version=request.expected_version,
                                   project_facts={"decision_as_of": as_of, "imported_expedites": imported}), st)
