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
    aligned_cells: dict[str, str] = Field(default_factory=dict)
    ruled_tables: list[RuledTable] = Field(default_factory=list)
    raw_text: Optional[str] = None  # original text when `text` was rewritten by a model-column view


DOCUMENT_PARSE_GENERATION = 2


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
            review = None
            if status == "unreadable" and executable and remaining:
                remaining -= 1
                review = _ocr_review_text(page, executable)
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
            pages.append(Page(number=i, text=_CID.sub("\u2022", text), status=status, reason=reason,
                              ocr_text=review, aligned_cells=cells, ruled_tables=ruled_tables))
            page.close()
    return pages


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
            pages.append(Page(number=i, text=chunk, status=status, reason=reason))
    doc = ParsedDocument(role=role, name=name, revision=revision, sha256=sha, kind=kind, pages=pages, data=parsed,
                         parse_error=err, parse_generation=DOCUMENT_PARSE_GENERATION)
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
_EU_DECIMAL = re.compile(r"(?<![\d.,])\d+,\d{1,2}(?![\d,.])")
_US_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")
_US_DECIMAL = re.compile(r"(?<![\d.,])\d+\.\d{1,2}(?![\d,.])")


def european_numbers(doc: ParsedDocument) -> ParsedDocument:
    """Read a whole document as European format only when it proves itself: dot thousands and comma decimals appear
    and no US-style number does. The original line stays the quoted evidence. Mixed or ambiguous documents are left alone."""
    text = "\n".join(p.text for p in doc.pages if p.status == "ok")
    if not (_EU_DECIMAL.search(text) and _EU_THOUSANDS.search(text) or len(_EU_DECIMAL.findall(text)) >= 2):
        return doc
    if _US_THOUSANDS.search(text) or _US_DECIMAL.search(text):
        return doc

    def conv(m: re.Match) -> str:
        return m.group(0).replace(".", "").replace(",", ".")

    qmap = dict(doc.quote_map)
    pages = []
    for pg in doc.pages:
        if pg.status != "ok":
            pages.append(pg)
            continue
        out = []
        for line in pg.text.split("\n"):
            new = _EU_DECIMAL.sub(conv, _EU_THOUSANDS.sub(conv, line))
            if new != line:
                qmap[new.strip()] = line.strip()
            out.append(new)
        pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
    notes = list(doc.table_notes) + ["numbers read in European format (dot thousands, comma decimal); quotes show the original text"]
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
