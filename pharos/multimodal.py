"""Job-site multimodal intake: photos, speech/audio, and video into source-cited records.

Never fabricates unreadable content: when no local OCR/vision/STT hook is configured
or when media/text is illegible, observations are emitted with ``confidence=0.0`` and
``needs_human=True``.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any, Callable, Literal, Optional

from PIL import ExifTags, Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from .schemas import Evidence, FieldValue
from .telemetry import ReviewedOutput, measured
from .units import kva_from, length_to_mm, parse_number, volts_from, weight_to_kg

SourceType = Literal["photo", "recording", "video"]

SUPPORTED_IMAGE_FORMATS = {"PNG", "JPEG", "TIFF", "WEBP"}
SUPPORTED_AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac"}
SUPPORTED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}

_TAG_RE = re.compile(
    # A tag needs a known equipment prefix or a digit, so "CDC-INFO" or "ABC-DEF" is not equipment.
    r"\b((?:TX|XFMR|SWGR|SWBD|MCC|UPS|GEN|ATS|PDU|MSB|PNL|RMU|SUB|BUS|GSU|CB)(?:-[A-Z0-9]{1,8})+"
    r"|(?!(?:PO|RFQ|INV|REV|ISO|IEEE|ANSI|NFPA|UL|IEC|NEMA)-)[A-Z]{2,6}(?:-[A-Z0-9]{1,8})*-[A-Z]{0,3}\d[A-Z0-9]{0,7}(?:-[A-Z0-9]{1,8})*"
    r"|(?i:XFMR)\s+\d+)\b"
    r"|\b(?i:transformer)\s+((?i:T)\d+[A-Za-z]?)\b"
)
_KVA_RE = re.compile(r"\b([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kVA|MVA)\b", re.I)
_VOLT_PAIR_RE = re.compile(
    r"\b([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kV|V)\s*/\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kV|V)\b",
    re.I,
)
_PRIMARY_VOLT_RE = re.compile(
    r"\bprimary(?:\s+voltage)?\s*[:=]?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kV|V)\b", re.I
)
_SECONDARY_VOLT_RE = re.compile(
    r"\bsecondary(?:\s+voltage)?\s*[:=]?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kV|V)\b", re.I
)
_WEIGHT_RE = re.compile(
    r"\b([0-9][0-9,]*(?:\.[0-9]+)?)\s*(kg|kgs|lbs?|pounds?|metric tons?|tonnes?|short tons?)\b",
    re.I,
)
_CLEARANCE_DIM_RE = re.compile(
    r"(?:clearance|doorway|door|elevator|opening|corridor|width|height)\D{0,20}"
    r"([0-9][0-9,]*(?:\.[0-9]+)?)\s*(mm|cm|m|in|inch|inches|ft|feet|\"|')"
    r"(?:\s*[x×]\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*(mm|cm|m|in|inch|inches|ft|feet|\"|'))?",
    re.I,
)
_SERIAL_RE = re.compile(r"\b(?:s/n|serial(?:\s+no\.?|\s+number)?)\s*[:#]?\s*([A-Z0-9-]{4,32})\b", re.I)
_MODEL_RE = re.compile(r"\b(?:model(?:\s+no\.?|\s+number)?|cat\.?\s*no\.?)\s*[:#]?\s*([A-Z0-9-]{3,32})\b", re.I)
_IMPEDANCE_RE = re.compile(
    r"(?:%\s*Z\b|\bZ\s*%)\s*[:=@]?\s*([0-9]+(?:\.[0-9]+)?)\b"
    r"|(?:\bimpedance(?:\s*\(?%?\s*Z\)?)?|\bZ\b)\s*[:=@]?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:%|percent\b)"
    r"|\b([0-9]+(?:\.[0-9]+)?)\s*%\s*(?:Z|impedance)\b",
    re.I,
)
_MANUFACTURER_RE = re.compile(
    r"\b(?:manufacturer|mfr\.?|mfg\.?|made\s+by)\s*[:#]?\s*([A-Za-z][A-Za-z0-9&.,' -]{1,40}?)(?=\s*(?:[,;|]|\bmodel\b|\bs/n\b|\bserial\b|\bcat\b|$))",
    re.I,
)
_DELAY_WEEKS_RE = re.compile(r"\b([0-9]+(?:\.[0-9]+)?)\s*(weeks?|wks?)\b", re.I)
_DELIVERY_CONTEXT_RE = re.compile(
    r"\b(?:deliver(?:y|ies|ed)|ship(?:s|ped|ping|ments?)?|arriv(?:al|e[sd]?|ing)|lead[ -]times?)\b", re.I
)
_DELAY_STATUS_RE = re.compile(
    r"\b(?:(no|not)\s+(?:(?:delivery|shipping)\s+)?)?"
    r"(?:delays?|delayed|slip(?:s|ped|ping)?|behind schedule|pushed back|late)\b", re.I
)
_AUDIO_CLAUSE_BREAK_RE = re.compile(r";|[.!?]\s+|\bbut\b", re.I)

_OBSTRUCTION_KEYWORDS = (
    "obstruction",
    "obstructed",
    "blocked",
    "scaffolding",
    "conduit",
    "low beam",
    "overhead duct",
    "trench",
    "debris",
    "narrow",
)
_UNCLEAR_MARKERS = ("[inaudible]", "[unclear]", "[crosstalk]", "illegible", "blurry", "unreadable", "???")

_VTT_CUE_RE = re.compile(
    r"^(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{2}:\d{2}[.,]\d{3})\s*-->\s*"
    r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{2}:\d{2}[.,]\d{3})"
)
_TS_LINE_RE = re.compile(
    r"^\[(\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)\s*(?:[-–]\s*(\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?))?\]\s*(.*)$"
)
_SPEAKER_PREFIX_RE = re.compile(r"^(?:\[([^\]]{1,40})\]|<v\s+([^>]{1,40})>|([A-Za-z][A-Za-z0-9 .()-]{1,40}))\s*:\s*(.+)$")
_VTT_SPEAKER_TAG_RE = re.compile(r"^<v\s+([^>]{1,40})>(.+?)(?:</v>)?$")


class ImageMetadata(BaseModel):
    file: str
    sha256: str
    format: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    exif: dict[str, Any] = Field(default_factory=dict)
    readable: bool = True
    error: Optional[str] = None


class MultimodalObservation(BaseModel):
    observation_id: str
    source_type: SourceType
    category: str
    file: str
    sha256: str
    region: dict[str, Any] | str | None = None
    speaker: Optional[str] = None
    timestamp_start: Optional[str] = None
    timestamp_end: Optional[str] = None
    frame_index: Optional[int] = None
    timestamp_sec: Optional[float] = None
    related_frames: list[int] = Field(default_factory=list)
    equipment_tag: Optional[str] = None
    fields: dict[str, FieldValue] = Field(default_factory=dict)
    extracted_data: dict[str, Any] = Field(default_factory=dict)
    verbatim_quote: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    needs_human: bool = True
    human_reason: Optional[str] = None


class MultimodalIntakeResult(ReviewedOutput):
    source_type: SourceType
    file: str
    sha256: str
    image_metadata: Optional[ImageMetadata] = None
    observations: list[MultimodalObservation] = Field(default_factory=list)
    needs_human_review: bool = False
    summary: str = ""


def _read_source_bytes(source: str | Path | bytes, filename: str | None) -> tuple[bytes, str]:
    if isinstance(source, bytes):
        return source, filename or "memory_upload"
    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(f"Input file not found: {path}")
    return path.read_bytes(), filename or path.name


def _extract_exif(img: Image.Image) -> dict[str, Any]:
    raw_exif = img.getexif()
    if not raw_exif:
        return {}
    out: dict[str, Any] = {}
    for tag_id, val in raw_exif.items():
        name = ExifTags.TAGS.get(tag_id, str(tag_id))
        if isinstance(val, (str, int, float, bool)):
            out[name] = val
        elif isinstance(val, bytes):
            out[name] = val.decode("utf-8", errors="replace")[:120]
        else:
            out[name] = str(val)[:120]
    return out


def _make_field(
    field_name: str,
    value: Any,
    unit: str | None,
    *,
    file: str,
    sha256: str,
    quote: str,
    confidence: float,
    verified: bool,
    page: int = 1,
) -> FieldValue:
    return FieldValue(
        field=field_name,
        status="documented" if value is not None else "could_not_read",
        value=value,
        unit=unit,
        evidence=[
            Evidence(
                document=file,
                role="logistics",
                sha256=sha256,
                page=page,
                quote=quote,
                verified=verified,
            )
        ],
        confidence=confidence,
    )


def _has_unclear_marker(text: str) -> bool:
    low = text.casefold()
    return any(marker in low for marker in _UNCLEAR_MARKERS)


def _parse_technical_text(
    text: str,
    *,
    file: str,
    sha256: str,
    confidence: float,
    verified: bool,
    tag_hint: str | None = None,
) -> tuple[str, dict[str, Any], dict[str, FieldValue], str | None]:
    """Deterministically parse nameplate, tag, clearance, and obstruction facts from text."""
    extracted: dict[str, Any] = {}
    fields: dict[str, FieldValue] = {}

    tag_match = _TAG_RE.search(text)
    equipment_tag = (tag_match.group(1) or tag_match.group(2)) if tag_match else tag_hint
    if equipment_tag:
        extracted["equipment_tag"] = equipment_tag
        fields["equipment_tag"] = _make_field(
            "equipment_tag", equipment_tag, None, file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
        )

    kva_m = _KVA_RE.search(text)
    if kva_m:
        num = parse_number(kva_m.group(1))
        if num is not None:
            kva = kva_from(num, kva_m.group(2))
            if kva is not None:
                extracted["kva"] = kva
                fields["kva"] = _make_field(
                    "kva", kva, "kVA", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )

    vp_m = _VOLT_PAIR_RE.search(text)
    if vp_m:
        p_num, s_num = parse_number(vp_m.group(1)), parse_number(vp_m.group(3))
        if p_num is not None and s_num is not None:
            p_v = volts_from(p_num, vp_m.group(2))
            s_v = volts_from(s_num, vp_m.group(4))
            if p_v is not None and s_v is not None:
                if p_v < s_v:
                    p_v, s_v = s_v, p_v
                extracted["primary_voltage_v"] = p_v
                extracted["secondary_voltage_v"] = s_v
                fields["primary_voltage_v"] = _make_field(
                    "primary_voltage_v", p_v, "V", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )
                fields["secondary_voltage_v"] = _make_field(
                    "secondary_voltage_v", s_v, "V", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )
    else:
        pv_m = _PRIMARY_VOLT_RE.search(text)
        sv_m = _SECONDARY_VOLT_RE.search(text)
        if pv_m and (n := parse_number(pv_m.group(1))) is not None:
            if (p_v := volts_from(n, pv_m.group(2))) is not None:
                extracted["primary_voltage_v"] = p_v
                fields["primary_voltage_v"] = _make_field(
                    "primary_voltage_v", p_v, "V", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )
        if sv_m and (n := parse_number(sv_m.group(1))) is not None:
            if (s_v := volts_from(n, sv_m.group(2))) is not None:
                extracted["secondary_voltage_v"] = s_v
                fields["secondary_voltage_v"] = _make_field(
                    "secondary_voltage_v", s_v, "V", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )

    w_m = _WEIGHT_RE.search(text)
    if w_m and (n := parse_number(w_m.group(1))) is not None:
        if (w_kg := weight_to_kg(n, w_m.group(2))) is not None:
            extracted["weight_kg"] = round(w_kg, 2)
            fields["weight_kg"] = _make_field(
                "weight_kg", round(w_kg, 2), "kg", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
            )

    if z_m := _IMPEDANCE_RE.search(text):
        z = parse_number(z_m.group(1) or z_m.group(2) or z_m.group(3))
        if z is not None:
            extracted["impedance_pct"] = z
            fields["impedance_pct"] = _make_field(
                "impedance_pct", z, "%", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
            )
    if mf_m := _MANUFACTURER_RE.search(text):
        extracted["manufacturer"] = mf_m.group(1).strip()

    if sn_m := _SERIAL_RE.search(text):
        extracted["serial_number"] = sn_m.group(1)
    if md_m := _MODEL_RE.search(text):
        extracted["model_number"] = md_m.group(1)

    cl_m = _CLEARANCE_DIM_RE.search(text)
    if cl_m and (d1 := parse_number(cl_m.group(1))) is not None:
        mm1 = length_to_mm(d1, cl_m.group(2))
        if mm1 is not None:
            extracted["clearance_width_mm"] = round(mm1, 1)
            fields["clearance_width_mm"] = _make_field(
                "clearance_width_mm", round(mm1, 1), "mm", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
            )
        if cl_m.group(3) and (d2 := parse_number(cl_m.group(3))) is not None:
            mm2 = length_to_mm(d2, cl_m.group(4))
            if mm2 is not None:
                extracted["clearance_height_mm"] = round(mm2, 1)
                fields["clearance_height_mm"] = _make_field(
                    "clearance_height_mm", round(mm2, 1), "mm", file=file, sha256=sha256, quote=text, confidence=confidence, verified=verified
                )

    low = text.casefold()
    obstructions = [kw for kw in _OBSTRUCTION_KEYWORDS if kw in low]
    if obstructions:
        extracted["obstructions"] = obstructions

    # Determine primary category
    if any(k in extracted for k in ("kva", "primary_voltage_v", "secondary_voltage_v", "weight_kg", "serial_number", "model_number", "impedance_pct", "manufacturer")):
        category = "nameplate_rating"
    elif "clearance_width_mm" in extracted or "clearance_height_mm" in extracted:
        category = "clearance"
    elif obstructions:
        category = "site_obstruction"
    elif equipment_tag:
        category = "equipment_tag"
    else:
        category = "other"

    return category, extracted, fields, equipment_tag


def _finalize_result(
    source_type: SourceType,
    file: str,
    sha256: str,
    observations: list[MultimodalObservation],
    *,
    image_metadata: ImageMetadata | None = None,
    limitations: list[str] | None = None,
) -> MultimodalIntakeResult:
    human_items = [
        f"{obs.observation_id}: {obs.human_reason or 'Requires human verification.'}"
        for obs in observations
        if obs.needs_human
    ]
    needs_review = bool(human_items) or not observations
    if observations:
        avg_conf = round(sum(o.confidence for o in observations) / len(observations), 3)
        basis = f"Evaluated {len(observations)} {source_type} observation(s); {len(human_items)} flagged for human review."
    else:
        avg_conf = 0.0
        basis = f"No readable {source_type} observations extracted."
    return MultimodalIntakeResult(
        source_type=source_type,
        file=file,
        sha256=sha256,
        image_metadata=image_metadata,
        observations=observations,
        needs_human_review=needs_review,
        confidence=avg_conf,
        confidence_basis=basis,
        needs_human=human_items,
        limitations=limitations or [],
        summary=basis,
    )


@measured
def ingest_jobsite_photo(
    image: str | Path | bytes,
    *,
    filename: str | None = None,
    ocr_hook: Callable[[bytes, ImageMetadata], list[dict[str, Any]] | str | None] | None = None,
    vision_hook: Callable[[bytes, ImageMetadata], list[dict[str, Any]] | str | None] | None = None,
    caption_or_notes: str | None = None,
    equipment_tag_hint: str | None = None,
) -> MultimodalIntakeResult:
    """Ingest a job-site photo (PNG/JPEG/TIFF/WebP) into source-cited observations.

    Extracts image dimensions, format, EXIF, and SHA-256. Runs optional local OCR/vision
    hooks if provided. Never fabricates text when hooks are absent or output is unclear.
    """
    raw_bytes, resolved_name = _read_source_bytes(image, filename)
    digest = hashlib.sha256(raw_bytes).hexdigest()

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            width, height = img.size
            exif = _extract_exif(img)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        meta = ImageMetadata(file=resolved_name, sha256=digest, readable=False, error=str(exc))
        obs = MultimodalObservation(
            observation_id=f"photo-{digest[:8]}-01",
            source_type="photo",
            category="unreadable",
            file=resolved_name,
            sha256=digest,
            region="full_image",
            verbatim_quote="",
            confidence=0.0,
            needs_human=True,
            human_reason=f"Image could not be decoded: {exc}",
        )
        return _finalize_result("photo", resolved_name, digest, [obs], image_metadata=meta)

    if fmt not in SUPPORTED_IMAGE_FORMATS:
        meta = ImageMetadata(
            file=resolved_name,
            sha256=digest,
            format=fmt,
            width=width,
            height=height,
            exif=exif,
            readable=False,
            error=f"Unsupported image format: {fmt}",
        )
        obs = MultimodalObservation(
            observation_id=f"photo-{digest[:8]}-01",
            source_type="photo",
            category="unreadable",
            file=resolved_name,
            sha256=digest,
            region="full_image",
            verbatim_quote="",
            confidence=0.0,
            needs_human=True,
            human_reason=f"Unsupported image format '{fmt}'; expected PNG, JPEG, TIFF, or WebP.",
        )
        return _finalize_result("photo", resolved_name, digest, [obs], image_metadata=meta)

    meta = ImageMetadata(
        file=resolved_name,
        sha256=digest,
        format=fmt,
        width=width,
        height=height,
        exif=exif,
        readable=True,
    )

    raw_detections: list[dict[str, Any]] = []
    hook_errors: list[str] = []

    for hook_name, hook in (("ocr_hook", ocr_hook), ("vision_hook", vision_hook)):
        if hook is None:
            continue
        try:
            res = hook(raw_bytes, meta)
        except Exception as exc:  # noqa: BLE001 - local hook boundary
            hook_errors.append(f"{hook_name} failed: {exc}")
            continue
        if isinstance(res, str) and res.strip():
            raw_detections.append({"text": res.strip(), "region": "full_image", "confidence": 0.85})
        elif isinstance(res, list):
            for item in res:
                if isinstance(item, dict) and str(item.get("text", "")).strip():
                    raw_detections.append(item)

    if not raw_detections and caption_or_notes and caption_or_notes.strip():
        raw_detections.append(
            {
                "text": caption_or_notes.strip(),
                "region": "user_note",
                "confidence": 0.65,
                "from_note": True,
            }
        )

    if not raw_detections:
        reason = "; ".join(hook_errors) if hook_errors else "No local OCR/vision hook configured or no readable text detected."
        obs = MultimodalObservation(
            observation_id=f"photo-{digest[:8]}-01",
            source_type="photo",
            category="unreadable",
            file=resolved_name,
            sha256=digest,
            region="full_image",
            verbatim_quote="",
            confidence=0.0,
            needs_human=True,
            human_reason=reason,
        )
        return _finalize_result(
            "photo",
            resolved_name,
            digest,
            [obs],
            image_metadata=meta,
            limitations=["Image pixels alone cannot be verified without a configured OCR/vision adapter or human review."],
        )

    observations: list[MultimodalObservation] = []
    for idx, det in enumerate(raw_detections, 1):
        text = str(det.get("text", "")).strip()
        region = det.get("region", "full_image")
        conf = float(det.get("confidence", 0.85))
        conf = max(0.0, min(1.0, conf))
        unclear = _has_unclear_marker(text) or conf < 0.75
        verified = not unclear and not bool(det.get("from_note"))

        category, extracted, fields, tag = _parse_technical_text(
            text,
            file=resolved_name,
            sha256=digest,
            confidence=conf,
            verified=verified,
            tag_hint=equipment_tag_hint,
        )
        if unclear and category == "other":
            category = "unreadable"

        needs_human = unclear or bool(det.get("from_note")) or category == "other"
        reason: str | None = None
        if _has_unclear_marker(text):
            reason = "OCR/vision output contains illegible or obscured markers."
        elif conf < 0.75:
            reason = f"Low extraction confidence ({conf:.2f}); verify against photo."
        elif det.get("from_note"):
            reason = "Derived from unverified operator caption/note without OCR."
        elif category == "other":
            reason = "Text detected but no structured nameplate, tag, clearance, or obstruction parsed."

        observations.append(
            MultimodalObservation(
                observation_id=f"photo-{digest[:8]}-{idx:02d}",
                source_type="photo",
                category=category,
                file=resolved_name,
                sha256=digest,
                region=region,
                equipment_tag=tag,
                fields=fields,
                extracted_data=extracted,
                verbatim_quote=text,
                confidence=conf,
                needs_human=needs_human,
                human_reason=reason,
            )
        )

    return _finalize_result("photo", resolved_name, digest, observations, image_metadata=meta)


def _split_speaker(text: str) -> tuple[str | None, str]:
    text = text.strip()
    if m := _VTT_SPEAKER_TAG_RE.match(text):
        return m.group(1).strip(), m.group(2).strip()
    if m := _SPEAKER_PREFIX_RE.match(text):
        speaker = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        body = m.group(4).strip()
        return speaker, body
    return None, text


def _parse_transcript_segments(transcript: str) -> list[dict[str, Any]]:
    lines = transcript.splitlines()
    segments: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        raw = lines[i].strip()
        if not raw or raw.upper() == "WEBVTT" or raw.isdigit():
            i += 1
            continue
        if cue_m := _VTT_CUE_RE.match(raw):
            t_start = cue_m.group(1).replace(",", ".")
            t_end = cue_m.group(2).replace(",", ".")
            i += 1
            body_lines: list[str] = []
            while i < len(lines) and lines[i].strip():
                body_lines.append(lines[i].strip())
                i += 1
            body = " ".join(body_lines)
            speaker, clean_body = _split_speaker(body)
            if clean_body:
                segments.append(
                    {"timestamp_start": t_start, "timestamp_end": t_end, "speaker": speaker, "text": clean_body, "raw": body}
                )
            continue
        if ts_m := _TS_LINE_RE.match(raw):
            t_start, t_end, rest = ts_m.group(1), ts_m.group(2), ts_m.group(3)
            speaker, clean_body = _split_speaker(rest)
            if clean_body:
                segments.append(
                    {"timestamp_start": t_start, "timestamp_end": t_end, "speaker": speaker, "text": clean_body, "raw": raw}
                )
            i += 1
            continue
        speaker, clean_body = _split_speaker(raw)
        if clean_body:
            segments.append(
                {"timestamp_start": None, "timestamp_end": None, "speaker": speaker, "text": clean_body, "raw": raw}
            )
        i += 1
    return segments


def _classify_audio_segment(
    text: str,
    *,
    file: str,
    sha256: str,
    confidence: float,
) -> tuple[str, dict[str, Any], dict[str, FieldValue], str | None]:
    low = text.casefold()
    base_cat, extracted, fields, tag = _parse_technical_text(
        text, file=file, sha256=sha256, confidence=confidence, verified=not _has_unclear_marker(text)
    )

    delay_clause = next(
        (
            clause for clause in _AUDIO_CLAUSE_BREAK_RE.split(text)
            if _DELIVERY_CONTEXT_RE.search(clause)
            and any(not match.group(1) for match in _DELAY_STATUS_RE.finditer(clause))
        ),
        None,
    )
    if delay_clause:
        category = "delivery_delay"
        if dw := _DELAY_WEEKS_RE.search(delay_clause):
            if (w_val := parse_number(dw.group(1))) is not None:
                extracted["delay_weeks"] = w_val
    elif any(w in low for w in ("crane", "rigging", "hoist", "spreader", "pick", "forklift", "outfitter")):
        category = "rigging_issue"
    elif any(w in low for w in ("action item", "need to", "must ", "verify", "measure", "confirm", "follow up")):
        category = "action_item"
    elif base_cat in ("clearance", "site_obstruction") or any(
        w in low for w in ("access", "clearance", "doorway", "elevator", "floor load", "outage", "constraint")
    ):
        category = "site_constraint"
    elif base_cat != "other":
        category = base_cat
    else:
        category = "other"

    return category, extracted, fields, tag


@measured
def ingest_jobsite_audio(
    source: str | Path | bytes,
    *,
    filename: str | None = None,
    transcript: str | None = None,
    stt_hook: Callable[[bytes, str], str | list[dict[str, Any]] | None] | None = None,
) -> MultimodalIntakeResult:
    """Ingest job-site speech/audio or VTT/SRT/timestamped transcript into structured observations."""
    raw_bytes, resolved_name = _read_source_bytes(source, filename)
    digest = hashlib.sha256(raw_bytes).hexdigest()
    ext = Path(resolved_name).suffix.lower()

    resolved_transcript = transcript
    if resolved_transcript is None:
        if ext in SUPPORTED_AUDIO_EXTENSIONS:
            if stt_hook is not None:
                try:
                    hook_out = stt_hook(raw_bytes, resolved_name)
                    if isinstance(hook_out, str):
                        resolved_transcript = hook_out
                except Exception as exc:  # noqa: BLE001
                    obs = MultimodalObservation(
                        observation_id=f"audio-{digest[:8]}-01",
                        source_type="recording",
                        category="unreadable",
                        file=resolved_name,
                        sha256=digest,
                        verbatim_quote="",
                        confidence=0.0,
                        needs_human=True,
                        human_reason=f"Speech-to-text hook failed: {exc}",
                    )
                    return _finalize_result("recording", resolved_name, digest, [obs])
        else:
            # Treat as text transcript (VTT, SRT, TXT)
            resolved_transcript = raw_bytes.decode("utf-8", errors="replace")

    if not resolved_transcript or not resolved_transcript.strip():
        obs = MultimodalObservation(
            observation_id=f"audio-{digest[:8]}-01",
            source_type="recording",
            category="unreadable",
            file=resolved_name,
            sha256=digest,
            verbatim_quote="",
            confidence=0.0,
            needs_human=True,
            human_reason="Audio input has no transcript and no local speech-to-text hook output.",
        )
        return _finalize_result("recording", resolved_name, digest, [obs])

    segments = _parse_transcript_segments(resolved_transcript)
    observations: list[MultimodalObservation] = []
    for idx, seg in enumerate(segments, 1):
        text = seg["text"]
        unclear = _has_unclear_marker(text)
        conf = 0.35 if unclear else 0.88
        category, extracted, fields, tag = _classify_audio_segment(
            text, file=resolved_name, sha256=digest, confidence=conf
        )
        if unclear:
            category = "unreadable" if category == "other" else category
        needs_human = unclear or category == "other"
        reason: str | None = None
        if unclear:
            reason = "Transcript segment contains inaudible/unclear markers."
        elif category == "other":
            reason = "Segment could not be classified into a site constraint, delay, rigging issue, or action item."

        observations.append(
            MultimodalObservation(
                observation_id=f"audio-{digest[:8]}-{idx:02d}",
                source_type="recording",
                category=category,
                file=resolved_name,
                sha256=digest,
                speaker=seg["speaker"],
                timestamp_start=seg["timestamp_start"],
                timestamp_end=seg["timestamp_end"],
                equipment_tag=tag,
                fields=fields,
                extracted_data=extracted,
                verbatim_quote=text,
                confidence=conf,
                needs_human=needs_human,
                human_reason=reason,
            )
        )

    return _finalize_result("recording", resolved_name, digest, observations)


@measured
def ingest_jobsite_video(
    source: str | Path | bytes | dict[str, Any] | list[dict[str, Any]],
    *,
    filename: str | None = None,
    frame_hook: Callable[[bytes, str], list[dict[str, Any]] | None] | None = None,
) -> MultimodalIntakeResult:
    """Ingest job-site video or keyframe manifest, deduplicating observations across frames."""
    frames: list[dict[str, Any]] = []
    resolved_name = filename or "video_manifest.json"

    if isinstance(source, dict):
        raw_bytes = json.dumps(source, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(raw_bytes).hexdigest()
        frames = list(source.get("frames", []))
        resolved_name = filename or str(source.get("file", resolved_name))
    elif isinstance(source, list):
        raw_bytes = json.dumps(source, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(raw_bytes).hexdigest()
        frames = list(source)
    else:
        raw_bytes, resolved_name = _read_source_bytes(source, filename)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        ext = Path(resolved_name).suffix.lower()
        if ext in SUPPORTED_VIDEO_EXTENSIONS:
            if frame_hook is not None:
                try:
                    frames = frame_hook(raw_bytes, resolved_name) or []
                except Exception as exc:  # noqa: BLE001
                    obs = MultimodalObservation(
                        observation_id=f"video-{digest[:8]}-01",
                        source_type="video",
                        category="unreadable",
                        file=resolved_name,
                        sha256=digest,
                        frame_index=0,
                        timestamp_sec=0.0,
                        verbatim_quote="",
                        confidence=0.0,
                        needs_human=True,
                        human_reason=f"Video frame hook failed: {exc}",
                    )
                    return _finalize_result("video", resolved_name, digest, [obs])
        else:
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
                if isinstance(parsed, dict):
                    frames = list(parsed.get("frames", []))
                elif isinstance(parsed, list):
                    frames = parsed
            except (UnicodeDecodeError, json.JSONDecodeError):
                frames = []

    if not frames:
        obs = MultimodalObservation(
            observation_id=f"video-{digest[:8]}-01",
            source_type="video",
            category="unreadable",
            file=resolved_name,
            sha256=digest,
            frame_index=0,
            timestamp_sec=0.0,
            verbatim_quote="",
            confidence=0.0,
            needs_human=True,
            human_reason="No keyframe manifest or local video frame-extraction hook output provided.",
        )
        return _finalize_result("video", resolved_name, digest, [obs])

    # Parse per-frame observations and deduplicate across frames
    dedup: dict[tuple[str, str], MultimodalObservation] = {}
    ordered_keys: list[tuple[str, str]] = []

    for idx, frame in enumerate(frames):
        frame_idx = int(frame.get("frame_index", idx))
        ts_sec = float(frame.get("timestamp_sec", 0.0))
        text = str(frame.get("text") or frame.get("ocr_text") or frame.get("observation") or "").strip()
        region = frame.get("region", "full_frame")
        conf = max(0.0, min(1.0, float(frame.get("confidence", 0.85))))
        if not text:
            continue

        unclear = _has_unclear_marker(text) or conf < 0.75
        category, extracted, fields, tag = _parse_technical_text(
            text, file=resolved_name, sha256=digest, confidence=conf, verified=not unclear
        )
        if unclear and category == "other":
            category = "unreadable"

        # Deduplication key: same equipment_tag + category, or normalized text
        if tag:
            key = (category, f"tag:{tag}")
        elif "obstructions" in extracted:
            key = (category, f"obs:{','.join(sorted(extracted['obstructions']))}")
        elif "clearance_width_mm" in extracted:
            key = (category, f"clr:{extracted.get('clearance_width_mm')}:{extracted.get('clearance_height_mm')}")
        else:
            key = (category, f"txt:{re.sub(r'\\s+', ' ', text.casefold())}")

        if key not in dedup:
            needs_human = unclear or category == "other"
            reason = None
            if _has_unclear_marker(text):
                reason = "Frame observation contains illegible markers."
            elif conf < 0.75:
                reason = f"Low frame observation confidence ({conf:.2f})."
            elif category == "other":
                reason = "Frame text could not be mapped to a structured category."

            dedup[key] = MultimodalObservation(
                observation_id=f"video-{digest[:8]}-{len(ordered_keys) + 1:02d}",
                source_type="video",
                category=category,
                file=resolved_name,
                sha256=digest,
                region=region,
                frame_index=frame_idx,
                timestamp_sec=ts_sec,
                related_frames=[frame_idx],
                equipment_tag=tag,
                fields=fields,
                extracted_data=extracted,
                verbatim_quote=text,
                confidence=conf,
                needs_human=needs_human,
                human_reason=reason,
            )
            ordered_keys.append(key)
        else:
            existing = dedup[key]
            if frame_idx not in existing.related_frames:
                existing.related_frames.append(frame_idx)
                existing.related_frames.sort()
            # Check for conflicting numeric values on the same tag/category
            conflicts: list[str] = []
            for num_key in ("kva", "primary_voltage_v", "secondary_voltage_v", "weight_kg", "clearance_width_mm"):
                if num_key in existing.extracted_data and num_key in extracted:
                    if abs(float(existing.extracted_data[num_key]) - float(extracted[num_key])) > 1e-3:
                        conflicts.append(
                            f"{num_key}: {existing.extracted_data[num_key]} (frame {existing.frame_index}) vs "
                            f"{extracted[num_key]} (frame {frame_idx})"
                        )
            if conflicts:
                existing.needs_human = True
                existing.human_reason = "Conflicting values observed across video frames: " + "; ".join(conflicts)
                existing.extracted_data.setdefault("conflicts", []).extend(conflicts)
            elif conf > existing.confidence and not unclear:
                existing.confidence = conf
                existing.frame_index = frame_idx
                existing.timestamp_sec = ts_sec
                existing.verbatim_quote = text
                existing.fields = fields
                existing.extracted_data.update(extracted)
                if not existing.needs_human:
                    existing.human_reason = None

    observations = [dedup[k] for k in ordered_keys]
    if not observations:
        observations.append(
            MultimodalObservation(
                observation_id=f"video-{digest[:8]}-01",
                source_type="video",
                category="unreadable",
                file=resolved_name,
                sha256=digest,
                frame_index=0,
                timestamp_sec=0.0,
                verbatim_quote="",
                confidence=0.0,
                needs_human=True,
                human_reason="Frames contained no readable text or observations.",
            )
        )

    return _finalize_result("video", resolved_name, digest, observations)
