"""Case context: the parsed documents, extracted fields, project constraints and schedule."""
from __future__ import annotations

import hashlib
import json
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Optional

from . import extract as X
from . import llm_extract
from .sentence_view import sentence_view
from .ingest import ParsedDocument
from .lead_time_phrases import rescue_lead_time
from .schemas import Evidence, FieldValue

ROLES = ("spec", "original", "alternate", "logistics", "schedule")
RECOVERY_POLICY_GENERATION = b"pharos-recovery-v43-electrical-hold-audit71\0"
RULES_ONLY: ContextVar[bool] = ContextVar("pharos_rules_only", default=False)


@dataclass
class CaseContext:
    case_id: str
    docs: dict[str, ParsedDocument]
    fields: dict[str, dict[str, FieldValue]]
    constraints: dict[str, FieldValue]
    schedule: Optional[dict[str, Any]]
    facts: dict[str, Any]
    target: Optional[float]
    equipment_type: str
    inputs_hash: str = ""
    notes: list[str] = field(default_factory=list)
    schedule_conflicts: tuple[str, ...] = ()

    def f(self, role: str, name: str) -> FieldValue:
        """Field value for a role, or a not-provided placeholder when the document is absent."""
        fv = self.fields.get(role, {}).get(name)
        if fv is not None:
            return fv
        return FieldValue(
            field=name,
            status="not_stated",
            unit=X.FIELD_UNITS.get(name),
            confidence=0.0,
            notes=[f"no {role} document was provided"],
        )

    def has(self, role: str) -> bool:
        return role in self.docs


def _fact_evidence(key: str, value: Any, facts_hash: str) -> Evidence:
    return Evidence(
        document="project_facts",
        role="facts",
        revision=None,
        sha256=facts_hash,
        page=0,
        quote=f"{key} = {value} (provided by the caller as a project fact)",
    )


def _facts_to_constraints(facts: dict[str, Any]) -> dict[str, FieldValue]:
    out: dict[str, FieldValue] = {}
    fh = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
    for key in X.CONSTRAINT_FIELDS:
        if key in facts and isinstance(facts[key], (int, float)) and not isinstance(facts[key], bool):
            out[key] = FieldValue(
                field=key,
                status="documented",
                value=float(facts[key]),
                unit=X.FIELD_UNITS.get(key),
                evidence=[_fact_evidence(key, facts[key], fh)],
                confidence=0.8,
                notes=["caller-supplied project fact (no source document)"],
            )
    return out


def _merge_constraint(name: str, doc_fv: Optional[FieldValue], fact_fv: Optional[FieldValue]) -> FieldValue:
    if doc_fv is None and fact_fv is None:
        return FieldValue(field=name, status="not_stated", unit=X.FIELD_UNITS.get(name), confidence=0.0,
                          notes=["no logistics document or project fact provides this"])
    if doc_fv is None:
        return fact_fv  # type: ignore[return-value]
    if fact_fv is None:
        return doc_fv
    if doc_fv.status == "conflicting":
        # A caller assertion is an additional claim, not a resolution of contradictory source evidence.
        return doc_fv.model_copy(update={
            "detail": {**(doc_fv.detail or {}), "project_fact": fact_fv.value},
            "evidence": doc_fv.evidence + fact_fv.evidence,
            "notes": [*doc_fv.notes, "the supplied project fact does not resolve the document conflict"],
        })
    if doc_fv.status == "documented" and fact_fv.status == "documented":
        # Physical bounds have no implicit agreement tolerance: nearby values can straddle a limit.
        if doc_fv.value == fact_fv.value:
            return doc_fv.model_copy(update={"evidence": doc_fv.evidence + fact_fv.evidence})
        return FieldValue(
            field=name,
            status="conflicting",
            unit=doc_fv.unit,
            evidence=doc_fv.evidence + fact_fv.evidence,
            detail={"document": doc_fv.value, "project_fact": fact_fv.value},
            notes=[*doc_fv.notes, "the logistics document and the supplied project fact disagree"],
            unreadable_pages=doc_fv.unreadable_pages,
        )
    return fact_fv if fact_fv.status == "documented" else doc_fv


# Keys that establish the controlling baseline, hard deadline, or modeled readiness.
_SCHEDULE_CONTROL_KEYS = frozenset({
    "items", "milestone", "substituted_item", "order_release_week", "submittal_approval_weeks",
    "transit_weeks", "alternate_routes", "remediation",
})


def _restrictive_extension(native: Any, proposed: Any, field: str) -> dict[str, Any] | None:
    """Allow caller additions that can only introduce a hold, never clear one."""
    if not isinstance(native, dict) or not isinstance(proposed, dict):
        return None
    if {k: v for k, v in native.items() if k != field} != {k: v for k, v in proposed.items() if k != field}:
        return None
    earlier = native.get(field)
    earlier = [] if earlier is None else earlier
    updated = proposed.get(field)
    if not isinstance(earlier, list) or not isinstance(updated, list) or updated[:len(earlier)] != earlier:
        return None
    extra = updated[len(earlier):]
    if not extra or not all(isinstance(term, dict) for term in extra):
        return None
    if field == "scope":
        if not all(term.get("status") in {"qualified", "excluded"} and term.get("add_on") is None for term in extra):
            return None
    else:
        extra = [{**term, "source": term.get("source") or "project facts: schedule condition (caller-supplied)"}
                 for term in extra]
    return {**native, field: [*earlier, *extra]}


def _expedite_id(option: Any) -> str | None:
    if not isinstance(option, dict) or option.get("type") != "expedite":
        return None
    return str(option.get("id") or f"expedite-{option.get('line')}")


def _schedule_inputs(
    docs: dict[str, ParsedDocument], facts: dict[str, Any],
) -> tuple[dict[str, Any] | None, tuple[str, ...]]:
    schedule_doc = docs.get("schedule")
    native = schedule_doc.data if schedule_doc and isinstance(schedule_doc.data, dict) else None
    caller = facts.get("schedule")
    caller = caller if isinstance(caller, dict) else None
    conflicts: set[str] = set()
    schedule = dict(native) if native is not None else None
    if caller is not None and native is None:
        schedule = dict(caller)
    elif caller is not None and native is not None:
        conflicts.update(key for key in _SCHEDULE_CONTROL_KEYS
                         if key in caller and (key not in native or caller[key] != native[key]))
        schedule = {**native, **{key: value for key, value in caller.items()
                                if key not in _SCHEDULE_CONTROL_KEYS and key != "options"}}
        if "items" in conflicts and isinstance(native.get("items"), list) and isinstance(caller["items"], list):
            if len(native["items"]) == len(caller["items"]):
                merged = [left if left == right else _restrictive_extension(left, right, "baseline_conditions")
                          for left, right in zip(native["items"], caller["items"], strict=True)]
                if all(item is not None for item in merged):
                    schedule["items"] = merged
                    conflicts.remove("items")
        if "options" in caller:
            native_options = [] if native.get("options") is None else native["options"]
            caller_options = [] if caller["options"] is None else caller["options"]
            if not isinstance(native_options, list) or not isinstance(caller_options, list):
                raise ValueError("Schedule options must be lists.")
            options = list(native_options)
            extended: set[int] = set()
            for option in caller_options:
                if option in native_options:
                    continue
                quote_id = _expedite_id(option)
                same = [i for i, value in enumerate(options) if quote_id is not None and _expedite_id(value) == quote_id]
                if same:
                    if len(same) == 1 and same[0] < len(native_options) and same[0] not in extended:
                        i = same[0]
                        extension = _restrictive_extension(native_options[i], option, "scope")
                        if extension is not None:
                            options[i] = extension
                            extended.add(i)
                            continue
                    conflicts.add("options")
                    continue
                options.append({**option, "source": option.get("source") or "project facts: schedule option (caller-supplied)"}
                               if isinstance(option, dict) else option)
            schedule["options"] = options
    if schedule is not None and facts.get("imported_expedites"):
        schedule["options"] = [*(schedule.get("options") or []), *facts["imported_expedites"]]
    return schedule, tuple(sorted(conflicts))

def resolve_schedule(docs: dict[str, ParsedDocument], facts: dict[str, Any]) -> dict[str, Any] | None:
    return _schedule_inputs(docs, facts)[0]


def build_context(
    case_id: str,
    docs: dict[str, ParsedDocument],
    facts: Optional[dict[str, Any]],
    target: Optional[float],
) -> CaseContext:
    facts = dict(facts or {})
    fields: dict[str, dict[str, FieldValue]] = {}
    llm = None if RULES_ONLY.get() else llm_extract.client_from_env()
    notes: list[str] = []
    for role, doc in docs.items():
        # Site logistics are often one run-on line of sentences; read each sentence on its own.
        fields[role] = X.extract_document(sentence_view(doc) if role == "logistics" else doc,
                                          facts.get("offered_model") if role == "alternate" else None)
        if role == "alternate":
            rescue_lead_time(doc, fields[role])
        if llm is not None:
            notes += llm_extract.augment(doc, fields[role], llm)
    doc_constraints = fields.get("logistics", {})
    fact_constraints = _facts_to_constraints(facts)
    constraints = {n: _merge_constraint(n, doc_constraints.get(n), fact_constraints.get(n)) for n in X.CONSTRAINT_FIELDS}
    # The submittal can supply its own gross lift when the project has no figure to reconcile.
    alternate_gross = fields.get("alternate", {}).get("gross_lift_kg")
    if constraints["gross_lift_kg"].status == "not_stated" and alternate_gross and alternate_gross.status == "documented":
        constraints["gross_lift_kg"] = alternate_gross

    schedule, schedule_conflicts = _schedule_inputs(docs, facts)
    eff_target = target
    if eff_target is None and schedule and isinstance(schedule.get("recovery_target_weeks"), (int, float)):
        eff_target = float(schedule["recovery_target_weeks"])
    if eff_target is None and isinstance(facts.get("recovery_target_weeks"), (int, float)):
        eff_target = float(facts["recovery_target_weeks"])

    eq_docs = [d for r, d in docs.items() if r in {"spec", "original", "alternate"}]
    if facts.get("equipment_type") in {"transformer", "generator", "switchgear", "ups"}:
        eq_type = facts.get("equipment_type")
    elif any(re.search(r"\b(?:ups|uninterruptible\s+power\s+(?:supply|system))\b", p.text, re.I)
             for d in eq_docs for p in d.pages if p.status == "ok"):
        eq_type = "ups"
    else:
        eq_type = X.detect_equipment_type(eq_docs)
        if eq_type == "unknown" and any(
            re.search(r"\btransformer\b", p.text, re.I) for d in eq_docs for p in d.pages if p.status == "ok"
        ):
            eq_type = "transformer"

    # Recalculate cached briefs when the recovery decision policy changes.
    h = hashlib.sha256(RECOVERY_POLICY_GENERATION)
    h.update(json.dumps({r: [d.sha256, d.name, d.effective_revision, d.parse_generation] for r, d in docs.items()}, sort_keys=True).encode())
    h.update(json.dumps(facts, sort_keys=True).encode())
    h.update(json.dumps(eff_target).encode())
    ocr = {r: {p.number: p.ocr_text for p in d.pages if p.ocr_text} for r, d in docs.items()}
    h.update(json.dumps(ocr, sort_keys=True).encode())
    candidates = {r: {n: f.detail["review_candidate"] for n, f in fs.items()
                      if isinstance(f.detail, dict) and "review_candidate" in f.detail} for r, fs in fields.items()}
    h.update(json.dumps(candidates, sort_keys=True).encode())
    return CaseContext(
        case_id=case_id,
        docs=docs,
        fields=fields,
        constraints=constraints,
        schedule=schedule,
        facts=facts,
        target=eff_target,
        equipment_type=eq_type,
        inputs_hash=h.hexdigest(),
        notes=notes,
        schedule_conflicts=schedule_conflicts,
    )
