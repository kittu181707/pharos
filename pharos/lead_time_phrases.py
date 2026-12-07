"""Second-chance reader for delivery wording the primary lead-time scanner skips.

The primary scanner drops any clause that mentions transit, which also drops
"On-site arrival 44 weeks after order release (includes 2 weeks transit)".
This reader runs only when the primary scanner found no usable lead time on an
alternate submittal. It reads on-site arrival / delivery / ex-works durations,
the event that starts them (order release, PO, award, ARO, approval), whether
the quoted duration already includes transit, and ranges (the upper bound is
used, with a note).
"""
from __future__ import annotations

import re
from typing import Optional

from . import extract as X
from . import units as U
from .ingest import ParsedDocument
from .schemas import FieldValue

_LABEL = re.compile(
    r"(on[- ]?site\s+(?:arrival|delivery)|delivery(?:\s+(?:time|period|lead\s*time))?|arrival|lead\s*time|"
    r"ex[- ]works|ship(?:ping|ment)?\s+(?:lead|time|date)|ready\s+to\s+ship|delivered\s+to\s+site)",
    re.I,
)
_INCLUDES = re.compile(
    r"[,(\[]?\s*\(?\s*(?:includ(?:es|ing|ed)|incl\.|inclusive\s+of|with)\s+[^.;)\]]*?"
    r"(?:transit|transport(?:ation)?|freight|shipping)[^.;)\]]*\)?",
    re.I,
)
_TRANSIT_ONLY = re.compile(r"\b(?:transit|transport(?:ation)?|freight)\b", re.I)
_ON_SITE = re.compile(r"\bon[- ]?site\b|\bdelivered\s+to\s+site\b|\bDDP\b|\bDAP\b", re.I)
_VAL = re.compile(rf"({U.NUM})\s*(?:(?:-|–|—|to)\s*({U.NUM})\s*)?(weeks?|wks?|days?|months?|mos?)\b", re.I)
_ORDER = re.compile(
    r"\b(?:aro|(?:after|from|upon|following)\s+(?:receipt\s+of\s+)?(?:(?:the|a|an|your)\s+)?"
    r"(?:(?:purchase\s+)?order|p\.?o\.?|(?:contract\s+)?award|notice\s+to\s+proceed|ntp|order\s+release|order\s+placement|order\s+confirmation))",
    re.I,
)
_APPROVAL = re.compile(
    r"\b(?:ara|(?:after|from|upon)\s+(?:receipt\s+of\s+)?(?:(?:the|your)\s+)?(?:approved\s+(?:drawings?|submittals?)|approval\s+of\s+(?:the\s+)?(?:drawings?|submittals?)|"
    r"(?:drawing|submittal)s?\s+approval|approval\b)|after\s+release\s+for\s+(?:manufactur\w*|production|fabrication))",
    re.I,
)
_AFTER_ORDER_APPROVAL = re.compile(r"\b(?:order|po|p\.o\.|purchase\s+order)\s+approval\b", re.I)


def _scan(doc: ParsedDocument) -> tuple[list[X.Cand], list[X.Cand]]:
    cands: list[X.Cand] = []
    starts: list[X.Cand] = []
    lines = list(X._lines(doc))
    for idx, (page, line) in enumerate(lines):
        s = line.translate(X._QUOTE_FIX)
        if not _LABEL.search(s):
            continue
        for clause in (c for c in X._CLAUSE_SPLIT.split(s) if c.strip()):
            lm = _LABEL.search(clause)
            if not lm:
                continue
            includes_transit = bool(_INCLUDES.search(clause))
            stripped = _INCLUDES.sub(" ", clause)
            lm = _LABEL.search(stripped)
            if not lm:
                continue
            tail = stripped[lm.end():]
            if _TRANSIT_ONLY.search(stripped[: lm.start()]) or re.match(r"\W*(?:transit|transport)", tail, re.I):
                continue  # a transit-only duration, not the delivery duration
            m = _VAL.search(tail)
            if not m:
                continue
            lo = U.parse_number(m.group(1))
            hi = U.parse_number(m.group(2)) if m.group(2) else lo
            if lo is None or hi is None:
                continue
            wlo, approx = U.time_to_weeks(lo, m.group(3))
            whi, _ = U.time_to_weeks(hi, m.group(3))
            if wlo is None or whi is None:
                continue
            lo_w, hi_w = min(wlo, whi), max(wlo, whi)
            notes = []
            if approx:
                notes.append("months converted at 52/12 weeks per month")
            if hi_w > lo_w:
                notes.append(f"quoted as a range ({lo_w:g}-{hi_w:g} weeks); the upper bound is used for the conservative estimate")
            on_site = bool(_ON_SITE.search(stripped))
            if includes_transit or on_site:
                notes.append("the quoted duration is to on-site arrival and already includes transit; transit is not added again")
            window = stripped
            if not (_ORDER.search(window) or _APPROVAL.search(window)) and idx + 1 < len(lines) and lines[idx + 1][0] == page:
                nxt = lines[idx + 1][1]
                if _ORDER.search(nxt) or _APPROVAL.search(nxt):
                    window = nxt
            order_hit = bool(_ORDER.search(window)) or bool(_AFTER_ORDER_APPROVAL.search(window))
            appr_hit = bool(_APPROVAL.search(_AFTER_ORDER_APPROVAL.sub(" ", window)))
            cand = X.Cand(
                hi_w, page, line, "weeks", explicit_unit=not approx,
                detail={"min": lo_w, "max": hi_w, "includes_transit": bool(includes_transit or on_site)},
                note="; ".join(notes) or None, qualifier=X._qualifier(line),
            )
            cands.append(cand)
            if order_hit != appr_hit:
                starts.append(X.Cand("order" if order_hit else "approval", page, line, None))
    return cands, starts


def _complete_documented(doc: ParsedDocument, fields: dict[str, FieldValue], current: FieldValue) -> bool:
    """The primary scan read a duration; add the start event or transit scope it did not recognise, if they agree."""
    cands, starts = _scan(doc)
    mine = [c for c in cands if X.U.same_number(c.value, current.value, rel=2e-3)]
    if not mine or len(mine) != len(cands):
        return False
    changed = False
    includes = any(c.detail.get("includes_transit") for c in mine)
    if includes and not (current.detail or {}).get("includes_transit"):
        current.detail = {**(current.detail or {}), "includes_transit": True}
        current.notes = [*current.notes, "the quoted duration is to on-site arrival and already includes transit; transit is not added again"]
        changed = True
    start = fields.get("lead_time_start")
    if starts and (start is None or start.status == "not_stated"):
        kinds = {c.value for c in starts}
        if len(kinds) == 1:
            fields["lead_time_start"] = FieldValue(
                field="lead_time_start", status="documented", value=starts[0].value,
                evidence=X._evidence_for(doc, starts), confidence=0.85,
            )
            changed = True
    return changed


def rescue_lead_time(doc: ParsedDocument, fields: dict[str, FieldValue]) -> bool:
    """Fill lead_time_weeks / lead_time_start on `fields` when the primary scan found nothing."""
    current = fields.get("lead_time_weeks")
    if current is not None and current.status == "conflicting":
        return False
    if current is not None and current.status == "documented":
        return _complete_documented(doc, fields, current)
    cands, starts = _scan(doc)
    if not cands:
        return False
    fv, sv = X._resolve_lead(doc, cands, starts)
    if fv.status != "documented":
        fields["lead_time_weeks"], fields["lead_time_start"] = fv, sv
        return fv.status == "conflicting"
    fv.detail = cands[0].detail
    probe = {"lead_time_weeks": fv}
    X._hold_qualified_supplier_values(probe)
    X._hold_unreviewed_language(probe)
    fields["lead_time_weeks"] = probe["lead_time_weeks"]
    fields["lead_time_start"] = sv
    return True
