"""Document ingestion: text extraction with per-page read status.

Text PDFs, plain text and JSON are authoritative inputs. An opt-in local OCR pass returns
separate review text for scanned pages and leaves their extraction status unreadable.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, Field

from .schemas import DocumentInput, DocumentRef

MAX_DOCUMENT_BYTES = 16 * 1024 * 1024
MAX_DOCUMENT_PAGES = 200


class DocumentLimitError(ValueError):
    pass


MIN_ALPHA_CHARS = 20
MIN_READABLE_RATIO = 0.60
MAX_OCR_PAGES = 6
MAX_OCR_PIXELS = 2400


class RuledTable(BaseModel):
    cells: list[list[str]]
    lines: list[str]


class Page(BaseModel):
    number: int
    text: str
    status: str = "ok"  # ok | unreadable
    reason: Optional[str] = None
    ocr_text: Optional[str] = None
    ocr_metadata: dict[str, Any] = Field(default_factory=dict)
    aligned_cells: dict[str, str] = Field(default_factory=dict)
    ruled_tables: list[RuledTable] = Field(default_factory=list)
    raw_text: Optional[str] = None  # original text when `text` was rewritten by a model-column view
    drawing_detected: bool = False
    drawing_metadata: dict[str, Any] = Field(default_factory=dict)


class ParsedDocument(BaseModel):
    role: str
    name: str
    revision: Optional[str] = None
    sha256: str
    kind: str
    pages: list[Page]
    data: Any = None  # parsed JSON for schedule documents
    text_revision: Optional[str] = None
    parse_error: Optional[str] = None
    drawing_detected: bool = False
    needs_engineering_drawing_review: bool = False
    drawing_metadata: dict[str, Any] = Field(default_factory=dict)
    quote_map: dict[str, str] = Field(default_factory=dict, exclude=True)  # synthetic line -> original table row
    table_notes: list[str] = Field(default_factory=list, exclude=True)
    ambiguous_rows: list[dict[str, Any]] = Field(default_factory=list, exclude=True)
    raw_b64: Optional[str] = Field(default=None, exclude=True)

    def ref(self) -> DocumentRef:
        return DocumentRef(
            role=self.role,
            name=self.name,
            revision=self.revision or self.text_revision,
            sha256=self.sha256,
            pages=len(self.pages),
            unreadable_pages=[p.number for p in self.pages if p.status != "ok"],
            ocr_review_pages=[p.number for p in self.pages if p.ocr_text],
            kind=self.kind,
            drawing_detected=self.drawing_detected,
            needs_engineering_drawing_review=self.needs_engineering_drawing_review,
        )

    @property
    def effective_revision(self) -> Optional[str]:
        return self.revision or self.text_revision


_REV_RE = re.compile(r"\b(?:rev(?:ision)?\.?)\s*[:#]?\s*([A-Za-z0-9]{1,3})\b", re.I)


def detect_revision(first_page_text: str) -> Optional[str]:
    for line in first_page_text.splitlines()[:25]:
        m = _REV_RE.search(line)
        if m and m.group(1).lower() not in {"iew", "ise", "erse"}:
            return m.group(1).upper()
    return None


_CID = re.compile(r"\(cid:\d+\)")


def _page_quality(text: str, has_images: bool) -> tuple[str, Optional[str]]:
    cid = len(_CID.findall(text))
    if cid and cid / max(len(text.split()), 1) > 0.3:
        return "unreadable", "text layer is garbled"
    text = _CID.sub(" ", text)  # stray glyph ids (bullets, symbols) must not poison a readable page
    stripped = text.strip()
    alpha = sum(ch.isalpha() for ch in stripped)
    if alpha < MIN_ALPHA_CHARS:
        reason = "no text layer (image-only or scanned page)" if has_images or not stripped else "almost no text"
        return "unreadable", reason
    visible = [ch for ch in stripped if not ch.isspace()]
    good = sum(ch.isalnum() or ch in ".,:;()%/+-–—±°×x#&'\"@=<>[]" for ch in visible)
    if visible and good / len(visible) < MIN_READABLE_RATIO:
        return "unreadable", "text layer is garbled"
    return "ok", None


_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
_HYBRID_TEXT_THRESHOLD = 350

_TITLE_BLOCK_RE = re.compile(
    r"\b(?:dwg\.?\s*no\.?|drawing\s*(?:no\.?|number)|sheet\s+\d+\s+of\s+\d+|"
    r"drawn\s+by|checked\s+by|approved\s+by|do\s+not\s+scale|cad\s+file|"
    r"title\s+block|for\s+construction|as[- ]built)\b",
    re.I,
)
_SLD_RE = re.compile(
    r"\b(?:single[- ]line\s+diagram|one[- ]line\s+diagram|three[- ]line\s+diagram|"
    r"wiring\s+diagram|schematic\s+diagram|sld\b|busbar|feeder\s+breaker|"
    r"ct\s+ratio|pt\s+ratio|ansi\s+device)\b",
    re.I,
)
_GA_RE = re.compile(
    r"\b(?:outline\s+drawing|general\s+arrangement|ga\s+drawing|dimensional\s+drawing|"
    r"plan\s+view|elevation\s+view|section\s+[a-z]-[a-z]|mounting\s+detail)\b",
    re.I,
)
_DWG_NUM_RE = re.compile(r"\b(?:dwg\.?\s*no\.?|drawing\s*(?:no\.?|number))\s*[:#]?\s*([A-Z0-9][A-Z0-9\-./]{2,24})", re.I)
_SCALE_RE = re.compile(r"\bscale\s*[:=]\s*([^\n,;]{1,20})", re.I)
_SHEET_RE = re.compile(r"\bsheet\s+(\d+\s+of\s+\d+)", re.I)


def detect_engineering_drawing(text: str, *, has_images: bool = False, vector_count: int = 0) -> dict[str, Any]:
    """Detect title-block, SLD, or general-arrangement engineering drawings and return safe metadata."""
    cues: list[str] = []
    tb_matches = _TITLE_BLOCK_RE.findall(text)
    sld_matches = _SLD_RE.findall(text)
    ga_matches = _GA_RE.findall(text)
    if tb_matches:
        cues.append("title_block")
    if sld_matches:
        cues.append("sld")
    if ga_matches:
        cues.append("general_arrangement")
    if vector_count >= 80 and len(text.strip()) < 1200:
        cues.append("high_vector_density")

    dwg_m = _DWG_NUM_RE.search(text)
    scale_m = _SCALE_RE.search(text)
    sheet_m = _SHEET_RE.search(text)
    if scale_m and "title_block" not in cues:
        cues.append("scale_notation")

    detected = bool(
        sld_matches
        or ga_matches
        or (len(tb_matches) >= 2)
        or (dwg_m and (tb_matches or scale_m or sheet_m or has_images or vector_count >= 40))
        or ("high_vector_density" in cues and (tb_matches or scale_m or has_images))
    )
    if not detected:
        return {}

    drawing_type = "sld" if sld_matches else ("general_arrangement" if ga_matches else "engineering_drawing")
    meta: dict[str, Any] = {
        "drawing_detected": True,
        "needs_engineering_drawing_review": True,
        "drawing_type": drawing_type,
        "cues": cues,
    }
    if dwg_m:
        meta["drawing_number"] = dwg_m.group(1).strip()
    if scale_m:
        meta["scale"] = scale_m.group(1).strip()
    if sheet_m:
        meta["sheet"] = sheet_m.group(1).strip()
    return meta


def _preprocess_image_for_ocr(image: Any) -> tuple[Any, dict[str, Any]]:
    """Normalize raster image (grayscale, autocontrast, bounded size) and return preprocessing metadata."""
    from PIL import ImageOps

    orig_size = list(image.size)
    orig_mode = image.mode
    steps: list[str] = []
    proc = image
    if max(proc.size) > MAX_OCR_PIXELS:
        scale = MAX_OCR_PIXELS / max(proc.size)
        new_size = (max(1, int(proc.size[0] * scale)), max(1, int(proc.size[1] * scale)))
        proc = proc.resize(new_size)
        steps.append("downscale")
    if proc.mode != "L":
        proc = ImageOps.grayscale(proc)
        steps.append("grayscale")
    proc = ImageOps.autocontrast(proc)
    steps.append("autocontrast")
    return proc, {
        "original_size": orig_size,
        "processed_size": list(proc.size),
        "original_mode": orig_mode,
        "preprocessing": steps,
    }


def _run_tesseract_on_image(image: Any, executable: str) -> tuple[str | None, dict[str, Any]]:
    proc, meta = _preprocess_image_for_ocr(image)
    buffer = io.BytesIO()
    proc.save(buffer, format="PNG")
    result = subprocess.run([executable, "stdin", "stdout", "-l", "eng", "--psm", "3"],
                            input=buffer.getvalue(), capture_output=True, check=True, timeout=10)
    text = result.stdout.decode("utf-8", errors="replace").strip()[:12000]
    ok = _page_quality(text, True)[0] == "ok"
    meta["ocr_accepted"] = ok
    return (text if ok else None), meta


def _ocr_image_bytes(data: bytes, executable: str) -> tuple[str | None, dict[str, Any]]:
    """Run local OCR on standalone image bytes with preprocessing metadata."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            img_format = img.format
            text, meta = _run_tesseract_on_image(img, executable)
            meta["image_format"] = img_format
            return text, meta
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None, {"ocr_accepted": False, "error": "ocr_failed"}


def _ocr_review_text(page: Any, executable: str) -> str | None:
    """Recognize raster text locally with a bounded, page-only Tesseract invocation."""
    largest_side = max(page.width, page.height)
    if largest_side <= 0:
        return None
    resolution = min(216, (72 * MAX_OCR_PIXELS) / largest_side)
    try:
        image = page.to_image(resolution=resolution).original
        text, _meta = _run_tesseract_on_image(image, executable)
        return text
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None


def _aligned_cells(page: Any) -> dict[str, str]:
    """Find explicit label/value pairs stacked in the same PDF column."""
    from operator import itemgetter

    from pdfplumber.utils import cluster_objects

    labels = {"primary voltage", "secondary voltage", "product weight"}
    rows = cluster_objects(page.extract_words(), itemgetter("top"), 2.5)
    cells: dict[str, list[str]] = {}
    for row, below in zip(rows, rows[1:]):
        row = sorted(row, key=itemgetter("x0"))
        for i, word in enumerate(row[:-1]):
            label = f"{word['text']} {row[i + 1]['text']}".casefold()
            if label not in labels:
                continue
            left = word["x0"]
            right = row[i + 2]["x0"] - 4 if i + 2 < len(row) else page.width
            lane = sorted((w for w in below if left - 3 <= w["x0"] < right), key=itemgetter("x0"))
            if not lane or abs(lane[0]["x0"] - left) > 3 or not 3 <= lane[0]["top"] - word["top"] <= 25:
                continue
            value = " ".join(w["text"] for w in lane)
            cells.setdefault(label, []).append(value)
    return {label: values[0] for label, values in cells.items() if len(values) == 1}


def _parse_pdf(data: bytes) -> list[Page]:
    import pdfplumber

    pages: list[Page] = []
    executable = os.getenv("PHAROS_OCR_EXECUTABLE")
    remaining = MAX_OCR_PAGES
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if len(pdf.pages) > MAX_DOCUMENT_PAGES:
            raise DocumentLimitError(f"PDF exceeds the {MAX_DOCUMENT_PAGES}-page limit.")
        for i, page in enumerate(pdf.pages, start=1):
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # malformed text stream
                text, status, reason = "", "unreadable", f"Page extraction failed ({type(exc).__name__})."
            else:
                status, reason = _page_quality(text, bool(page.images))
            has_images = bool(page.images)
            is_hybrid = status == "ok" and has_images
            ocr_meta: dict[str, Any] = {}
            if is_hybrid:
                ocr_meta = {
                    "page_type": "hybrid",
                    "image_count": len(page.images),
                    "text_chars": len(text.strip()),
                }
            elif status == "unreadable" and has_images:
                ocr_meta = {"page_type": "scanned", "image_count": len(page.images)}

            review = None
            if executable and remaining and (status == "unreadable" or (is_hybrid and len(text.strip()) < _HYBRID_TEXT_THRESHOLD)):
                remaining -= 1
                review = _ocr_review_text(page, executable)
                if review:
                    ocr_meta["ocr_hook_invoked"] = True
            cells = {}
            if status == "ok" and re.search(r"\b(primary voltage|secondary voltage|product weight)\b", text, re.I):
                try:
                    cells = _aligned_cells(page)
                except (TypeError, ValueError):
                    pass
            ruled_tables = []
            if status == "ok" and re.search(r"\b(model|catalog(?:ue)?|rated|impedance)\b", text, re.I):
                try:
                    for table in page.find_tables():
                        rows = [[" ".join((cell or "").split()) for cell in row] for row in table.extract()]
                        if len(rows) >= 2 and len(rows[0]) >= 3:
                            lines = (page.crop(table.bbox).extract_text() or "").splitlines()
                            ruled_tables.append(RuledTable(cells=rows, lines=[line.strip() for line in lines]))
                except (IndexError, TypeError, ValueError):
                    pass
            vector_count = len(getattr(page, "lines", [])) + len(getattr(page, "curves", [])) + len(getattr(page, "rects", []))
            dwg_meta = detect_engineering_drawing(
                "\n".join(part for part in (text, review) if part),
                has_images=has_images,
                vector_count=vector_count,
            )
            pages.append(Page(
                number=i,
                text=_CID.sub("\u2022", text),
                status=status,
                reason=reason,
                ocr_text=review,
                ocr_metadata=ocr_meta,
                aligned_cells=cells,
                ruled_tables=ruled_tables,
                drawing_detected=bool(dwg_meta),
                drawing_metadata=dwg_meta,
            ))
            page.close()
    return pages


def _is_image_bytes(data: bytes, suffix: str) -> bool:
    if suffix in _IMAGE_EXTS:
        return True
    return data[:4] in {b"\x89PNG", b"II*\x00", b"MM\x00*"} or data[:3] == b"\xff\xd8\xff" or data[:2] == b"BM"


def parse_bytes(name: str, data: bytes, role: str, revision: Optional[str] = None) -> ParsedDocument:
    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentLimitError(f"Document exceeds the {MAX_DOCUMENT_BYTES}-byte limit.")
    sha = hashlib.sha256(data).hexdigest()
    suffix = Path(name).suffix.lower()
    pages: list[Page] = []
    kind = "text"
    parsed: Any = None
    err: Optional[str] = None
    if data[:5] == b"%PDF-" or suffix == ".pdf":
        kind = "pdf"
        try:
            pages = _parse_pdf(data)
        except DocumentLimitError:
            raise
        except Exception as exc:
            err = f"Could not read the PDF ({type(exc).__name__})."
            pages = [Page(number=1, text="", status="unreadable", reason=err)]
    elif _is_image_bytes(data, suffix):
        kind = "image"
        executable = os.getenv("PHAROS_OCR_EXECUTABLE")
        review = None
        ocr_meta: dict[str, Any] = {"page_type": "standalone_image"}
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as img:
                _proc, prep_meta = _preprocess_image_for_ocr(img)
                ocr_meta.update(prep_meta)
                ocr_meta["image_format"] = img.format
        except Exception:
            pass
        if executable:
            review, run_meta = _ocr_image_bytes(data, executable)
            ocr_meta.update(run_meta)
            ocr_meta["ocr_hook_invoked"] = True
        dwg_meta = detect_engineering_drawing(review or "", has_images=True)
        pages = [Page(
            number=1,
            text="",
            status="unreadable",
            reason="standalone image file (requires OCR review)",
            ocr_text=review,
            ocr_metadata=ocr_meta,
            drawing_detected=bool(dwg_meta),
            drawing_metadata=dwg_meta,
        )]
    elif suffix == ".csv":
        kind = "csv"
        text = data.decode("utf-8-sig", errors="replace")
        pages = [Page(number=1, text=text, status="ok" if text.strip() else "unreadable", reason=None if text.strip() else "empty file")]
    elif suffix == ".json" or role == "schedule":
        kind = "json"
        try:
            parsed = json.loads(data.decode("utf-8"))
            pages = [Page(number=1, text=json.dumps(parsed, indent=1)[:2000], status="ok")]
        except Exception as exc:
            err = f"invalid JSON: {exc}"
            pages = [Page(number=1, text="", status="unreadable", reason=err)]
    else:
        text = data.decode("utf-8", errors="replace")
        chunks = text.split("\f") if "\f" in text else [text]
        if len(chunks) > MAX_DOCUMENT_PAGES:
            raise DocumentLimitError(f"Text document exceeds the {MAX_DOCUMENT_PAGES}-page limit.")
        for i, chunk in enumerate(chunks, start=1):
            status, reason = _page_quality(chunk, False)
            dwg_meta = detect_engineering_drawing(chunk)
            pages.append(Page(
                number=i,
                text=chunk,
                status=status,
                reason=reason,
                drawing_detected=bool(dwg_meta),
                drawing_metadata=dwg_meta,
            ))
    dwg_pages = [p for p in pages if p.drawing_detected]
    doc_dwg_meta: dict[str, Any] = {}
    if dwg_pages:
        doc_dwg_meta = {
            "pages": [p.number for p in dwg_pages],
            "types": sorted({p.drawing_metadata.get("drawing_type", "engineering_drawing") for p in dwg_pages}),
            "drawing_numbers": [p.drawing_metadata["drawing_number"] for p in dwg_pages if "drawing_number" in p.drawing_metadata],
            "review_reason": "Engineering drawing / SLD detected; visual review by an engineer is required.",
        }
    doc = ParsedDocument(
        role=role,
        name=name,
        revision=revision,
        sha256=sha,
        kind=kind,
        pages=pages,
        data=parsed,
        parse_error=err,
        drawing_detected=bool(dwg_pages),
        needs_engineering_drawing_review=bool(dwg_pages),
        drawing_metadata=doc_dwg_meta,
    )
    if pages and pages[0].status == "ok" and kind != "json":
        doc.text_revision = detect_revision(pages[0].text)
    doc.raw_b64 = base64.b64encode(data).decode("ascii")
    return doc


def load_document(inp: DocumentInput, base_dir: Optional[Path] = None) -> ParsedDocument:
    if inp.path:
        p = Path(inp.path)
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        if not p.is_file():
            raise ValueError("Document path must refer to a regular file.")
        with p.open("rb") as file:
            data = file.read(MAX_DOCUMENT_BYTES + 1)
        name = inp.name or p.name
    elif inp.content_base64:
        if len(inp.content_base64) > 4 * ((MAX_DOCUMENT_BYTES + 2) // 3):
            raise DocumentLimitError("Encoded document exceeds the file size limit.")
        try:
            data = base64.b64decode(inp.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base64 document content.") from exc
        name = inp.name or f"{inp.role}.bin"
    elif inp.text is not None:
        data = inp.text.encode("utf-8")
        name = inp.name or f"{inp.role}.txt"
    else:
        raise ValueError(f"document for role '{inp.role}' needs path, text or content_base64")
    return european_numbers(parse_bytes(name, data, inp.role, inp.revision))


_EU_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+(?:,\d+)?(?![\d.,])")
_EU_STRICT_FULL = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+,\d+(?![\d.,])")
_EU_DECIMAL = re.compile(r"(?<![\d.,])\d+,\d{1,2}(?![\d,.])")
_US_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
_US_DECIMAL = re.compile(r"(?<![\d.,])\d+\.\d{1,2}(?![\d,.])")
_SPACE_THOUSANDS_DEC = re.compile(
    r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,3})(?![\d.,])"
)
_SPACE_THOUSANDS_UNIT = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?=\s*(?:kVA|MVA|kV|V|kW|W|kg|lbs?|mm|cm|m|A|kA|Hz|%|weeks?|days?|t)\b)",
    re.I,
)
_SPACE_THOUSANDS_NBSP = re.compile(r"(?<![\d.,])\d{1,3}(?:[\u00a0\u202f]\d{3})+(?![\d.,])")


def _conv_space_num(raw: str) -> str:
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("\u202f", "")
    if "," in cleaned and "." in cleaned:
        return cleaned.replace(",", "") if cleaned.rfind(".") > cleaned.rfind(",") else cleaned.replace(".", "").replace(",", ".")
    if "," in cleaned:
        return cleaned.replace(",", ".")
    return cleaned


def european_numbers(doc: ParsedDocument) -> ParsedDocument:
    """Normalize space-separated thousands, unambiguous European numbers, and pure-European documents.
    Mixed or ambiguous bare numbers (e.g. '2.500' or '7,5' alongside US numbers) are left alone."""
    text = "\n".join(p.text for p in doc.pages if p.status == "ok")
    pure_eu = (
        (_EU_DECIMAL.search(text) and _EU_THOUSANDS.search(text) or len(_EU_DECIMAL.findall(text)) >= 2)
        and not (_US_THOUSANDS.search(text) or _US_DECIMAL.search(text))
    )
    has_space = bool(
        _SPACE_THOUSANDS_DEC.search(text)
        or _SPACE_THOUSANDS_UNIT.search(text)
        or _SPACE_THOUSANDS_NBSP.search(text)
    )
    has_strict_eu = bool(_EU_STRICT_FULL.search(text))
    if not (pure_eu or has_space or has_strict_eu):
        return doc

    def conv_eu(m: re.Match) -> str:
        return m.group(0).replace(".", "").replace(",", ".")

    def conv_space(m: re.Match) -> str:
        return _conv_space_num(m.group(0))

    qmap = dict(doc.quote_map)
    pages = []
    changed_space = False
    changed_eu = False
    for pg in doc.pages:
        if pg.status != "ok":
            pages.append(pg)
            continue
        out = []
        for line in pg.text.split("\n"):
            new = line
            if has_space:
                s_new = _SPACE_THOUSANDS_DEC.sub(conv_space, new)
                s_new = _SPACE_THOUSANDS_NBSP.sub(conv_space, s_new)
                s_new = _SPACE_THOUSANDS_UNIT.sub(conv_space, s_new)
                if s_new != new:
                    changed_space = True
                    new = s_new
            if pure_eu:
                e_new = _EU_DECIMAL.sub(conv_eu, _EU_THOUSANDS.sub(conv_eu, new))
                if e_new != new:
                    changed_eu = True
                    new = e_new
            elif has_strict_eu:
                e_new = _EU_STRICT_FULL.sub(conv_eu, new)
                if e_new != new:
                    changed_eu = True
                    new = e_new
            if new != line:
                qmap[new.strip()] = line.strip()
            out.append(new)
        pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
    if not (changed_space or changed_eu):
        return doc
    notes = list(doc.table_notes)
    if changed_space:
        notes.append("space-separated thousands normalized; quotes show the original text")
    if changed_eu:
        notes.append("numbers read in European format (dot thousands, comma decimal); quotes show the original text")
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
