"""Document ingestion: text extraction with per-page read status.

Text PDFs, plain text and JSON are authoritative inputs. An opt-in local OCR pass returns
separate review text for scanned pages and leaves their extraction status unreadable.
"""
from __future__ import annotations

import base64
import binascii
import csv
import hashlib
import io
import json
import os
import re
import subprocess
from time import monotonic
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


DOCUMENT_PARSE_GENERATION = 5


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
    parse_generation: Optional[int] = None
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


_PAGE_MARKER = re.compile(r"^[ \t]*-{2,}\s*page\s+(\d{1,4})\s*-{2,}[ \t]*$", re.I | re.M)


def _split_page_markers(text: str) -> list[tuple[int, str]]:
    """Split a text document on "--- page N ---" lines so every quote is cited to the page it sits on.

    Only used when the markers are strictly increasing and nothing precedes the first one."""
    marks = list(_PAGE_MARKER.finditer(text))
    if not marks or text[: marks[0].start()].strip():
        return []
    nums = [int(m.group(1)) for m in marks]
    if any(b <= a for a, b in zip(nums, nums[1:])):
        return []
    out: list[tuple[int, str]] = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((nums[i], text[m.end():end].lstrip("\r\n")))
    return out


def detect_revision(first_page_text: str) -> Optional[str]:
    for line in first_page_text.splitlines()[:25]:
        m = _REV_RE.search(line)
        if m and m.group(1).lower() not in {"iew", "ise", "erse"}:
            return m.group(1).upper()
    return None


_CID = re.compile(r"\(cid:\d+\)")


_OCR_PAGE_ANNOTATION = re.compile(
    r"^\s*\[(?:scanned image\s*[-–—:]\s*)?OCR\s+confidence\s*[:=]?\s*\d+(?:\.\d+)?\s*%\s*\]\s*(?:\n|$)",
    re.I,
)


def _page_quality(text: str, has_images: bool) -> tuple[str, Optional[str]]:
    if _OCR_PAGE_ANNOTATION.match(text):
        return "unreadable", "page text is identified as an OCR transcription and requires review"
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
    r"wiring\s+diagram|schematic\s+diagram)\b",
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
            if img.format not in {"PNG", "JPEG", "TIFF", "BMP", "WEBP"} or img.width * img.height > 20_000_000 or getattr(img, "n_frames", 1) != 1:
                return None, {"ocr_accepted": False, "error": "unsupported_image_shape"}
            img_format = img.format
            text, meta = _run_tesseract_on_image(img, executable)
            meta["image_format"] = img_format
            return text, meta
    except (OSError, ValueError, RuntimeError, Image.DecompressionBombError, subprocess.SubprocessError):
        return None, {"ocr_accepted": False, "error": "ocr_failed"}


def _ocr_review_text(page: Any, executable: str) -> str | None:
    """Recognize raster text locally with a bounded, page-only Tesseract invocation."""
    largest_side = max(page.width, page.height)
    if largest_side <= 0:
        return None
    resolution = min(216, (72 * MAX_OCR_PIXELS) / largest_side)
    try:
        image = page.to_image(resolution=resolution).original
        if os.environ.get("PHAROS_OCR_ROTATION_REVIEW") == "1":
            return _ocr_orientations(image, executable)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        result = subprocess.run([executable, "stdin", "stdout", "-l", "eng", "--psm", "3"],
                                input=buffer.getvalue(), capture_output=True, check=True, timeout=10)
        text = result.stdout.decode("utf-8", errors="replace").strip()[:12000]
        return text if _page_quality(text, True)[0] == "ok" else None
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None


def _ocr_orientations(image: Any, executable: str) -> str | None:
    """Try cardinal orientations within a page budget; never promote OCR to authoritative text."""
    deadline = monotonic() + 10
    best: tuple[float, str] | None = None
    for rotation in (0, 90, 270, 180):
        available = deadline - monotonic()
        if available < 0.2:
            break
        buffer = io.BytesIO()
        (image.rotate(rotation, expand=True) if rotation else image).save(buffer, format="PNG")
        try:
            result = subprocess.run([executable, "stdin", "stdout", "-l", "eng", "--psm", "3", "tsv"],
                                    input=buffer.getvalue(), capture_output=True, check=True,
                                    timeout=min(3, available))
        except (OSError, subprocess.SubprocessError):
            continue
        rows = csv.DictReader(io.StringIO(result.stdout.decode("utf-8", errors="replace")), delimiter="\t")
        lines: dict[tuple, list[str]] = {}
        scores: list[tuple[float, int]] = []
        for row in rows:
            word = (row.get("text") or "").strip()
            if not word:
                continue
            try:
                confidence = float(row.get("conf") or "-1")
            except ValueError:
                continue
            if not 0 <= confidence <= 100:
                continue
            line = tuple(row.get(label) for label in ("block_num", "par_num", "line_num"))
            lines.setdefault(line, []).append(word)
            scores.append((confidence, len(word)))
        if not scores:
            continue
        text = "\n".join(" ".join(words) for words in lines.values())[:12000]
        score = sum(confidence * length for confidence, length in scores) / sum(length for _, length in scores)
        if score >= 55 and _page_quality(text, True)[0] == "ok" and (best is None or score > best[0]):
            best = (score, text)
    return best[1] if best else None


PRODUCT_DIMENSION_AXES = {
    "product length/depth": "length",
    "product length": "length",
    "product depth": "length",
    "product width": "width",
    "product height": "height",
}
_PRODUCT_DIMENSION_HEADER_SPAN_PT = 72


def _aligned_cells(page: Any) -> dict[str, str]:
    """Find explicit label/value pairs stacked in the same PDF column."""
    from operator import itemgetter

    from pdfplumber.utils import cluster_objects

    labels = {"primary voltage", "secondary voltage", "product weight", *PRODUCT_DIMENSION_AXES}
    rows = cluster_objects(page.extract_words(), itemgetter("top"), 2.5)
    cells: dict[str, list[str]] = {}
    axis_headers: list[tuple[str, float, str]] = []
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
            if label in PRODUCT_DIMENSION_AXES:
                axis_headers.append((label, word["top"], value))
            else:
                cells.setdefault(label, []).append(value)
    if len(axis_headers) == 3 and {PRODUCT_DIMENSION_AXES[label] for label, _, _ in axis_headers} == {"length", "width", "height"}:
        tops = [top for _, top, _ in axis_headers]
        if max(tops) - min(tops) <= _PRODUCT_DIMENSION_HEADER_SPAN_PT:
            for label, _, value in axis_headers:
                cells[label] = [value]
    return {label: values[0] for label, values in cells.items() if len(values) == 1}



def _has_substantial_raster(page: Any, images: list) -> bool:
    """Avoid invoking OCR for a logo on an otherwise native-text page."""
    area = page.width * page.height
    if area <= 0:
        return False
    for image in images:
        try:
            width = max(0, min(page.width, float(image["x1"])) - max(0, float(image["x0"])))
            height = max(0, min(page.height, float(image["y1"])) - max(0, float(image["y0"])))
        except (KeyError, TypeError, ValueError):
            continue
        if width * height >= 0.12 * area:
            return True
    return False


def _native_drawing_cue(text: str) -> str | None:
    return next((line.strip() for line in text.splitlines()
                 if any(pattern.search(line) for pattern in (_SLD_RE, _GA_RE, _DWG_NUM_RE))), None)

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
            try:
                images = page.images
            except (TypeError, ValueError, AttributeError):
                images = []
            has_images = bool(images)
            # A logo on a text-rich page is not a scan, but an image beside only a few words of native text
            # (a header over a pasted table or picture) can hide content that needs the OCR hook.
            is_hybrid = status == "ok" and bool(images) and (
                _has_substantial_raster(page, images) or len(text.strip()) < _HYBRID_TEXT_THRESHOLD)
            ocr_meta: dict[str, Any] = {}
            if is_hybrid:
                ocr_meta = {
                    "page_type": "hybrid",
                    "image_count": len(images),
                    "text_chars": len(text.strip()),
                }
            elif status == "unreadable" and has_images:
                ocr_meta = {"page_type": "scanned", "image_count": len(images)}

            review = None
            if executable and remaining and (status == "unreadable" or (is_hybrid and len(text.strip()) < _HYBRID_TEXT_THRESHOLD)):
                remaining -= 1
                review = _ocr_review_text(page, executable)
                if review:
                    ocr_meta["ocr_hook_invoked"] = True
            cells = {}
            if status == "ok" and re.search(r"\b(primary voltage|secondary voltage|product (?:weight|length|depth|height|width))\b", text, re.I):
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
            native_cue = _native_drawing_cue(text)
            if dwg_meta and native_cue:
                dwg_meta["native_cue_quote"] = native_cue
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
            if os.environ.get("PHAROS_PDF_PROCESS_ISOLATION") == "1":
                from .pdf_worker import parse_in_worker

                pages = parse_in_worker(data)
            else:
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
        marked = _split_page_markers(text)
        chunks = [c for _, c in marked] if marked else text.split("\f") if "\f" in text else [text]
        numbers = [n for n, _ in marked] if marked else list(range(1, len(chunks) + 1))
        if len(chunks) > MAX_DOCUMENT_PAGES:
            raise DocumentLimitError(f"Text document exceeds the {MAX_DOCUMENT_PAGES}-page limit.")
        for i, chunk in zip(numbers, chunks):
            status, reason = _page_quality(chunk, False)
            dwg_meta = detect_engineering_drawing(chunk)
            native_cue = _native_drawing_cue(chunk)
            if dwg_meta and native_cue:
                dwg_meta["native_cue_quote"] = native_cue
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
        parse_generation=DOCUMENT_PARSE_GENERATION,
        drawing_detected=bool(dwg_pages),
        needs_engineering_drawing_review=bool(dwg_pages),
        drawing_metadata=doc_dwg_meta,
    )
    if pages and pages[0].status == "ok" and kind != "json":
        doc.text_revision = detect_revision(pages[0].text)
    doc.raw_b64 = base64.b64encode(data).decode("ascii")
    return doc


class InvalidDocumentContent(ValueError):
    """A document payload could not be decoded."""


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
            raise InvalidDocumentContent("Invalid base64 document content.") from exc
        name = inp.name or f"{inp.role}.bin"
    elif inp.text is not None:
        from .input_guards import encode_inline_text

        data = encode_inline_text(inp.text)
        name = inp.name or f"{inp.role}.txt"
    else:
        raise ValueError(f"document for role '{inp.role}' needs path, text or content_base64")
    return european_numbers(parse_bytes(name, data, inp.role, inp.revision))


_EU_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3})+(?:,\d+)?(?![\d.,])")
_EU_DECIMAL = re.compile(r"(?<![\d.,])\d+,\d{1,2}(?![\d,.])")
_US_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
_US_DECIMAL = re.compile(r"(?<![\d.,])\d+\.\d{1,2}(?![\d,.])")



# Change only explicit one-value rows. A space in a multi-model table may
# separate columns rather than mark thousands, and a bare "1.500" is ambiguous.
_INLINE_GROUPED_QUANTITY = re.compile(
    r"^(?P<label>(?:rated power|rated capacity|total weight|total losses|heat loss|"
    r"continuous current|rated voltage|primary voltage|secondary voltage|short[- ]circuit withstand|"
    r"impedance|basic insulation level|bil|frequency)\s*[:=]\s*)"
    r"(?P<number>\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,3})?"
    r"|\d{1,3}(?:\.\d{3})+,\d{1,3})"
    r"(?P<unit>\s*(?:MVA|kVA|kV|V|kW|W|kg|lbs?|Hz|kA|A|%|tonnes?))\s*$", re.I,
)


def _inline_grouped_quantity(line: str) -> str:
    match = _INLINE_GROUPED_QUANTITY.fullmatch(line.strip())
    if not match:
        return line
    number = match["number"]
    if "," in number and "." in number:
        number = number.replace(".", "")
    number = re.sub(r"[ \u00a0\u202f]", "", number).replace(",", ".")
    return match["label"] + number + match["unit"]


def european_numbers(doc: ParsedDocument) -> ParsedDocument:
    """Normalize strongly supported numeric formats while retaining the exact native quotation.

    Mixed-format documents can normalize only explicit single-value grouped
    engineering rows. Do not infer ambiguous tables or unqualified decimals.
    """
    text = "\n".join(p.text for p in doc.pages if p.status == "ok")
    pure_eu = (
        (_EU_DECIMAL.search(text) and _EU_THOUSANDS.search(text) or len(_EU_DECIMAL.findall(text)) >= 2)
        and not (_US_THOUSANDS.search(text) or _US_DECIMAL.search(text))
    )
    if not pure_eu and not any(_INLINE_GROUPED_QUANTITY.fullmatch(line.strip()) for line in text.splitlines()):
        return doc

    def conv(m: re.Match) -> str:
        return m.group(0).replace(".", "").replace(",", ".")

    qmap = dict(doc.quote_map)
    pages = []
    for pg in doc.pages:
        if pg.status != "ok":
            pages.append(pg)
            continue
        from .tables import model_tables

        out = []
        has_grouped_rows = any(_INLINE_GROUPED_QUANTITY.fullmatch(line.strip()) for line in pg.text.splitlines())
        contains_model_columns = has_grouped_rows and bool(model_tables(pg))
        for line in pg.text.split("\n"):
            new = line if contains_model_columns else _inline_grouped_quantity(line)
            if pure_eu:
                new = _EU_DECIMAL.sub(conv, _EU_THOUSANDS.sub(conv, new))
            if new != line:
                qmap[f"page:{pg.number}:{new.strip()}"] = line.strip()
                # Legacy transforms also consume generic mappings. Prefer the
                # page-local entry once an evidence page is known.
                qmap[new.strip()] = line.strip()
            out.append(new)
        pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
    notes = list(doc.table_notes) + ["grouped engineering quantities normalized where supported; quotes show the original text"]
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
