"""Bridge from job-site media (nameplate photos, walkthrough transcripts) to cited decision evidence.

Opt-in: nothing here runs unless a request carries ``site_media``. Media-derived values are
evidence with role ``site_media``; they never replace a document value. A disagreement with a
document becomes a ``needs_engineer`` finding that cites both sides for a person to settle.

Request shape (all keys optional)::

    {"photos": [{"photo_id": "IMG_0412", "file": "IMG_0412.jpg", "ocr_text": "...", "region": {...},
                 "confidence": 0.9, "content_base64": "..."}],
     "transcripts": [{"file": "walkthrough.vtt", "text": "WEBVTT ..."}]}

Photo text comes from the existing OCR stage (``ocr_text``). Without text a photo yields a
needs-human note, never a guess.
"""
from __future__ import annotations

import base64
import hashlib
import re
from pathlib import Path
from typing import Any, ClassVar, Optional

from pydantic import BaseModel, Field

from . import units as U
from .multimodal import _parse_technical_text, _parse_transcript_segments
from .schemas import Evidence, Finding, FollowUp, ScreenResult
from .errors import ErrorCode, PharosError
from .review import ReviewEnvelope
from .telemetry import RunMeta, measured

ROLE = "site_media"
_NUM_UNIT = r"(\d[\d,]*(?:\.\d+)?)\s*(mm|cm|m|ft|feet|foot|inches|inch|in|\"|')(?![A-Za-z])"
_NUM_UNIT_RE = re.compile(_NUM_UNIT, re.I)
_PAIR_RE = re.compile(_NUM_UNIT + r"\s*(?:x|by|×)\s*" + _NUM_UNIT, re.I)
_SUBJECTS = {
    "door": re.compile(r"\bdoor(?:way)?s?\b", re.I),
    "ceiling": re.compile(r"\b(?:ceiling|overhead|headroom|head\s*room)\b", re.I),
}
_BLOCKER_WORDS = ("obstruction", "obstructed", "blocked", "scaffolding", "conduit", "low beam",
                  "overhead duct", "trench", "debris", "narrow", "pipe rack", "cable tray")
_NAMEPLATE_FIELDS = {  # media fact -> (document field on the alternate, label, unit)
    "impedance_pct": ("impedance_pct", "Impedance (%Z)", "%"),
    "kva": ("rated_kva", "Rated kVA", "kVA"),
    "primary_voltage_v": ("primary_voltage_v", "Primary voltage", "V"),
    "secondary_voltage_v": ("secondary_voltage_v", "Secondary voltage", "V"),
}
_UNITS = {"kva": "kVA", "impedance_pct": "%", "primary_voltage_v": "V", "secondary_voltage_v": "V", "weight_kg": "kg"}


class PhotoMedia(BaseModel):
    photo_id: Optional[str] = None
    file: Optional[str] = None
    ocr_text: Optional[str] = None
    region: dict[str, Any] | str | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    content_base64: Optional[str] = None


class TranscriptMedia(BaseModel):
    file: str = "walkthrough.txt"
    text: str


class SiteMediaRequest(BaseModel):
    photos: list[PhotoMedia] = Field(default_factory=list)
    transcripts: list[TranscriptMedia] = Field(default_factory=list)


class SiteMediaFact(BaseModel):
    fact_id: str
    field: str
    value: Any
    unit: Optional[str] = None
    source_kind: str  # photo | transcript
    source_id: str
    file: str
    sha256: str
    region: dict[str, Any] | str | None = None
    timestamp_start: Optional[str] = None
    timestamp_end: Optional[str] = None
    speaker: Optional[str] = None
    quote: str
    confidence: float
    needs_human: bool = True
    note: Optional[str] = None


class SiteMediaRecords(ReviewEnvelope):
    meta: RunMeta | None = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    confidence_basis: str = "Lowest evidence score across review leads; zero when input evidence is insufficient."
    facts: list[SiteMediaFact] = Field(default_factory=list)
    blockers: list[SiteMediaFact] = Field(default_factory=list)
    needs_human: list[str] = Field(default_factory=list)
    summary: str = ""
    review_owner: ClassVar[str] = "site_engineer"

    def review_signals(self):
        out = []
        if self.blockers:
            out.append(("hold", f"{len(self.blockers)} media-derived blocker(s) disagree with or restrict the documents."))
        if not self.facts and not self.blockers:
            out.append(("abstained", "No usable fact was extracted from the supplied media text."))
        return out

    policy: str = ("Media-derived values are unverified evidence (role site_media). They never override a "
                   "document; a disagreement is routed to a person with both sources cited.")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def nameplate_facts(text: str, *, file: str, source_id: str, digest: str,
                   confidence: float, region: dict[str, Any] | str | None = None) -> list[SiteMediaFact]:
    text = " ".join(text.split())
    _, extracted, _, _ = _parse_technical_text(text, file=file, sha256=digest, confidence=confidence, verified=False)
    return [
        SiteMediaFact(fact_id=f"{source_id}:{key}", field=key, value=value, unit=_UNITS.get(key),
                      source_kind="photo", source_id=source_id, file=file, sha256=digest, region=region,
                      quote=text, confidence=confidence, note="OCR text from a photo; unverified.")
        for key, value in extracted.items()
        if key not in {"clearance_width_mm", "clearance_height_mm", "obstructions", "equipment_tag"}
    ]


def _photo_records(photos: list[PhotoMedia], out: SiteMediaRecords) -> None:
    for i, p in enumerate(photos, 1):
        try:
            data = base64.b64decode(p.content_base64, validate=True) if p.content_base64 else None
        except ValueError as exc:
            raise PharosError(ErrorCode.INVALID_INPUT, "Invalid base64 photo content.") from exc
        name = p.file or p.photo_id or f"photo-{i}"
        sid = p.photo_id or Path(name).stem
        digest = _sha(data if data is not None else (p.ocr_text or name).encode())
        if not (p.ocr_text and p.ocr_text.strip()):
            out.needs_human.append(f"Photo {sid}: no OCR text available; read the nameplate manually.")
            continue
        records = nameplate_facts(p.ocr_text, file=name, source_id=sid, digest=digest,
                                 confidence=p.confidence, region=p.region)
        if not records:
            out.needs_human.append(f"Photo {sid}: no equipment rating or identity could be parsed; inspect the original.")
        out.facts.extend(records)


def _classify(before: str, after: str) -> Optional[str]:
    for ctx in (after.lower(), before.lower()):  # a trailing word ("900 mm wide") binds tighter than a leading one
        if re.search(r"wid|across", ctx):
            return "width"
        if re.search(r"high|tall|height|headroom", ctx):
            return "height"
    return None


def _mm(num: str, unit: str) -> Optional[float]:
    v = U.length_to_mm(float(num.replace(",", "")), unit)
    return None if v is None else round(v, 1)


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\s+(?:but|however|although)\s+", re.I)
_CLAUSE_SPLIT = re.compile(r",|;|\s+(?:and|but|while|with|whereas)\s+", re.I)
_OTHER_OBJECT = re.compile(
    r"\b(?:scaffold(?:ing)?|pipes?|pipe\s+rack|conduits?|ducts?|beams?|cable\s+tray|trays?|racks?|trench|debris|pallets?|"
    r"equipment|transformers?|cabinets?|walls?|stairs?|panels?|columns?|lintel|sprinklers?|lights?|fixtures?)\b", re.I)
_NEG_BEFORE = re.compile(
    r"(?:\b(?:no|not|never|without|nothing|none|nor|neither|free\s+of|clear\s+of|isn't|aren't|wasn't|weren't|"
    r"hasn't|haven't|no\s+longer)\b|n't)(?:\s+[\w'-]+){0,5}\s*$", re.I)
_NEG_AFTER = re.compile(
    r"^(?:\s+[\w'-]+){0,3}?\s+(?:not|never|no\s+longer|isn't|aren't|wasn't|weren't|hasn't|haven't)\b|"
    r"^(?:\s+[\w'-]+){0,3}?\s+(?:cleared|removed|gone|clear|dismantled|taken\s+down|moved|stripped)\b", re.I)
_HEDGE = re.compile(
    r"\b(?:maybe|might|possibly|perhaps|probably|not\s+sure|unsure|i\s+think|i\s+guess|could\s+be|may\s+be|may|"
    r"looks?\s+like|seems?|appears?|supposedly|not\s+certain|unclear|if)\b", re.I)
_HISTORICAL = re.compile(
    r"\b(?:was|were|had\s+been|used\s+to\s+be|yesterday|earlier|previously|formerly|last\s+(?:week|month|night|time)|"
    r"this\s+morning|before)\b", re.I)
_RESOLVED = re.compile(
    r"\b(?:cleared|removed|gone|clear\s+now|now\s+clear|dismantled|taken\s+down|fixed|resolved|no\s+longer|"
    r"not\s+any\s*more|anymore|now\s+(?:open|free|passable)|sorted)\b", re.I)
_BLOCKER_RX = {k: re.compile(r"\b" + re.escape(k).replace(r"\ ", r"\s+") + r"(?:s|es)?\b", re.I)
               for k in _BLOCKER_WORDS}


def _measurements(text: str) -> list[tuple[str, str, float]]:
    """(subject, dimension, mm) triples found in one transcript segment. A number belongs to the subject only when it
    sits in the subject's own clause: a clause that names a different object (scaffolding, a pipe, a wall) is not read."""
    found: list[tuple[str, str, float]] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        for subject, rx in _SUBJECTS.items():
            m = rx.search(sentence)
            if not m:
                continue
            rest = sentence[m.start():]
            own: list[str] = []
            for n, clause in enumerate(_CLAUSE_SPLIT.split(rest)):
                if n and (_OTHER_OBJECT.search(clause) or any(r.search(clause) for r in _SUBJECTS.values())):
                    break
                if n == 0:
                    clause = rest[:len(clause)]
                own.append(clause)
            rest = " ".join(own)
            pair = _PAIR_RE.search(rest)
            if pair and subject == "door":
                a, b = _mm(pair.group(1), pair.group(2)), _mm(pair.group(3), pair.group(4))
                if a is not None and b is not None:
                    found += [("door", "width", a), ("door", "height", b)]
                    continue
            for nm in _NUM_UNIT_RE.finditer(rest):
                mm = _mm(nm.group(1), nm.group(2))
                if mm is None:
                    continue
                dim = _classify(rest[max(0, nm.start() - 14):nm.start()], rest[nm.end():nm.end() + 12])
                if subject == "ceiling":
                    dim = "height"
                elif dim is None:
                    dim = "width"
                found.append((subject, dim, mm))
    return found


def _blocker_leads(text: str) -> list[tuple[str, str, str]]:
    """(keyword, state, sentence) for each obstruction word, where state is present, ambiguous or historical.
    Absent obstructions ("no scaffolding blocking the door", "the debris is cleared") are dropped. A hedged or past-tense
    mention with no stated outcome stays a lead for a person; a past one that is stated as cleared is historical only."""
    leads: list[tuple[str, str, str]] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        for kw, rx in _BLOCKER_RX.items():
            for m in rx.finditer(sentence):
                clause_start = max((c.end() for c in re.finditer(r"[,;:]", sentence[:m.start()])), default=0)
                before = sentence[clause_start:m.start()]
                after_end = next((c.start() for c in re.finditer(r"[,;:]", sentence[m.end():])), len(sentence) - m.end())
                after = sentence[m.end():m.end() + after_end]
                hedged = bool(_HEDGE.search(before) or _HEDGE.search(after))
                negated = bool(_NEG_BEFORE.search(before) or _NEG_AFTER.search(after))
                historical = bool(_HISTORICAL.search(sentence[clause_start:m.end() + after_end]))
                resolved = bool(_RESOLVED.search(sentence[m.end():]))
                if hedged:
                    state = "ambiguous"
                elif negated:
                    continue
                elif historical and resolved:
                    state = "historical"
                elif historical:
                    state = "ambiguous"
                else:
                    state = "present"
                leads.append((kw, state, sentence.strip()))
                break
    return leads


def _transcript_records(transcripts: list[TranscriptMedia], out: SiteMediaRecords) -> None:
    for t in transcripts:
        digest = _sha(t.text.encode())
        sid = Path(t.file).stem
        for idx, seg in enumerate(_parse_transcript_segments(t.text), 1):
            text = seg["text"]
            base = dict(source_kind="transcript", source_id=sid, file=t.file, sha256=digest,
                        timestamp_start=seg["timestamp_start"], timestamp_end=seg["timestamp_end"],
                        speaker=seg["speaker"], quote=text, confidence=0.8)
            for subject, dim, mm in _measurements(text):
                field = f"door_{dim}_mm" if subject == "door" else "ceiling_clearance_mm"
                out.facts.append(SiteMediaFact(fact_id=f"{sid}:{idx:02d}:{field}", field=field, value=mm,
                                               unit="mm", note="Spoken measurement; unverified.", **base))
            emitted = 0
            for kw, state, sentence in _blocker_leads(text):
                at = f" at {seg['timestamp_start']}" if seg["timestamp_start"] else ""
                if state == "historical":
                    out.needs_human.append(f"{t.file}{at}: '{kw}' is described as past and cleared; confirm it is no longer there: \"{sentence}\"")
                    continue
                note = ("Observed on walkthrough; unverified." if state == "present" else
                        "Hedged or past-tense obstruction mention with no stated current status; confirm on site.")
                out.blockers.append(SiteMediaFact(
                    fact_id=f"{sid}:{idx:02d}:blocker" + (f"-{kw.replace(' ', '-')}" if emitted else ""),
                    field="observed_blocker", value=kw, note=note, **base))
                emitted += 1


@measured
def ingest_site_media(request: SiteMediaRequest | dict[str, Any]) -> SiteMediaRecords:
    """MCP-callable: turn job-site photos (OCR text) and walkthrough transcripts into cited facts."""
    req = request if isinstance(request, SiteMediaRequest) else SiteMediaRequest.model_validate(request)
    out = SiteMediaRecords()
    _photo_records(req.photos, out)
    _transcript_records(req.transcripts, out)
    if out.facts or out.blockers:
        if not out.needs_human:
            out.confidence = min(record.confidence for record in out.facts + out.blockers)
        out.needs_human.append("Verify the cited photo or transcript evidence before using these observations.")
    elif not out.needs_human:
        out.needs_human.append("Provide a readable nameplate or a transcript with a clear site observation.")
    out.summary = (f"{len(out.facts)} fact(s) and {len(out.blockers)} observed blocker(s) from "
                   f"{len(req.photos)} photo(s) and {len(req.transcripts)} transcript(s); all unverified and cited.")
    return out


def _evidence(f: SiteMediaFact) -> Evidence:
    where = f"[{f.timestamp_start}] " if f.timestamp_start else (f"[region {f.region}] " if f.region else "")
    return Evidence(document=f.file, role=ROLE, sha256=f.sha256, page=1,
                    quote=f"{where}{f.quote}"[:400], verified=False, provenance_kind="caller_assertion")


def _cite(f: SiteMediaFact) -> str:
    return f"{f.source_kind} {f.source_id}" + (f" at {f.timestamp_start}" if f.timestamp_start else "")


def _doc_ref(fv: Any) -> str:
    if fv.evidence:
        e = fv.evidence[0]
        return f"{e.document} p.{e.page}"
    return "the accepted submittal"


def _fits(cs: tuple[float, float], W: Optional[float], H: Optional[float]) -> bool:
    """Whether the unit's (width, height) cross-section passes the measured opening; unmeasured sides are ignored."""
    return (W is None or cs[0] <= W) and (H is None or cs[1] <= H)


def media_findings(ctx: Any, records: SiteMediaRecords) -> list[Finding]:
    out: list[Finding] = []
    for fact in records.facts:  # nameplate versus the accepted submittal
        spec = _NAMEPLATE_FIELDS.get(fact.field)
        if spec is None:
            continue
        field, label, unit = spec
        alt = ctx.f("alternate", field)
        if alt.status != "documented" or U.same_number(float(fact.value), float(alt.value), rel=1e-2):
            continue
        out.append(Finding(
            key=f"site_media:{fact.field}", topic="electrical", label="needs_engineer",
            title=f"Nameplate photo {label.lower()} differs from the submittal: engineer review needed",
            summary=(f"{_cite(fact)} reads {U.fmt(float(fact.value))} {unit}; the submittal ({_doc_ref(alt)}) states "
                     f"{U.fmt(float(alt.value))} {unit}. The photo does not override the document; a person must decide "
                     "which unit was delivered or whether the OCR is wrong."),
            requirement_evidence=alt.evidence, supplier_evidence=[_evidence(fact)],
            computed={"nameplate": fact.value, "submittal": alt.value, "source": fact.fact_id},
            follow_up=FollowUp(kind="engineer", question=(
                f"A site photo ({fact.file}) shows {label.lower()} {U.fmt(float(fact.value))} {unit} but the accepted "
                f"submittal ({_doc_ref(alt)}) says {U.fmt(float(alt.value))} {unit}. Please confirm which governs.")),
            confidence=min(fact.confidence, alt.confidence or fact.confidence)))
    meas = {f.field: f for f in records.facts}  # latest statement wins per field
    dw, dh = meas.get("door_width_mm"), meas.get("door_height_mm")
    docs_w, docs_h = ctx.constraints["door_width_mm"], ctx.constraints["door_height_mm"]
    for m, dv in ((dw, docs_w), (dh, docs_h)):
        if m is not None and dv.status == "documented" and not U.same_number(float(m.value), float(dv.value), rel=2e-2):
            out.append(Finding(
                key=f"site_media:{m.field}_conflict", topic="physical", label="needs_engineer",
                title="Site measurement conflicts with the documented door opening",
                summary=(f"{_cite(m)} says {U.fmt(float(m.value))} mm; the document states {U.fmt(float(dv.value))} mm "
                         f"({_doc_ref(dv)}). The document stands until a person confirms the field measurement."),
                requirement_evidence=dv.evidence, supplier_evidence=[_evidence(m)],
                computed={"measured_mm": m.value, "documented_mm": dv.value},
                follow_up=FollowUp(kind="route", question=(
                    f"The walkthrough ({_cite(m)}) measured {U.fmt(float(m.value))} mm but the logistics document says "
                    f"{U.fmt(float(dv.value))} mm. Please re-measure and confirm which is correct.")),
                confidence=m.confidence))
    dims = ctx.f("alternate", "dimensions_mm")
    if (dw or dh) and dims.status == "documented" and not (docs_w.status == "documented" and docs_h.status == "documented"):
        W = float(dw.value) if dw else None
        H = float(dh.value) if dh else None
        v = dims.value
        if "unordered" in v:
            a, b, _c = sorted(v["unordered"])
            cs = (a, b)
            ok = _fits((a, b), W, H) or _fits((b, a), W, H)
        else:
            cs = (min(v["length"], v["width"]), v["height"])
            ok = _fits(cs, W, H)
        if not ok:
            used = [m for m in (dw, dh) if m is not None]
            ow = f"{U.fmt(W)}" if W else "unmeasured"
            oh = f"{U.fmt(H)}" if H else "unmeasured"
            out.append(Finding(
                key="site_media:dims_door", topic="physical", label="conclusive",
                title="Walkthrough door measurement: the unit does not pass (unverified site measurement)",
                summary=(f"Alternate cross-section {U.fmt(cs[0])} × {U.fmt(cs[1])} mm against a spoken door opening of "
                         f"{ow} × {oh} mm ({'; '.join(_cite(m) for m in used)}). No document states the door, "
                         "so confirm by re-measuring."),
                requirement_evidence=[_evidence(m) for m in used], supplier_evidence=dims.evidence,
                computed={"cross_section_mm": list(cs), "door_mm": [W, H], "source": "site_media"},
                follow_up=FollowUp(kind="route", question=(
                    f"The walkthrough measured the door at {ow} × {oh} mm; the unit's cross-section is "
                    f"{U.fmt(cs[0])} × {U.fmt(cs[1])} mm. Please re-measure and confirm the delivery route.")),
                confidence=min(m.confidence for m in used)))
    for b in records.blockers:
        out.append(Finding(
            key=f"site_media:blocker:{b.fact_id}", topic="physical", label="needs_engineer",
            title=f"Walkthrough reports a site blocker ({b.value})",
            summary=f"{_cite(b)}: \"{b.quote}\". Unverified; confirm whether it affects the delivery or installation route.",
            supplier_evidence=[_evidence(b)],
            follow_up=FollowUp(kind="route", question=f"The walkthrough ({_cite(b)}) mentions \"{b.quote}\". Is the route clear?"),
            confidence=b.confidence))
    return out


def augment_screen(ctx: Any, screen_res: ScreenResult) -> ScreenResult:
    """Append site-media findings to a ScreenResult (decide() hook; only called when media was supplied)."""
    records = ingest_site_media(ctx.facts["site_media"])
    extra = media_findings(ctx, records)
    needs = list(screen_res.needs_human) + records.needs_human
    needs += [f"{f.title}: {f.follow_up.question}" for f in extra if f.follow_up.question]
    from .screen import disposition_for

    findings = [*screen_res.findings, *extra]
    disposition, cleared = disposition_for(findings, screen_res.missing_project_facts, needs)
    return screen_res.model_copy(update={"findings": findings, "needs_human": needs,
                                         "disposition": disposition, "cleared_constraints": cleared})
