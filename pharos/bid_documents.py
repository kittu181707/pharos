"""Local review intake for ordinary quotation PDFs and plain text.

Extract bounded, page-linked commercial snippets, not accepted bid terms.
This module does not send documents to a vendor, model, or hosted endpoint.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, Field

from .ingest import MAX_DOCUMENT_BYTES, ParsedDocument, parse_bytes


EvidenceKind = Literal["price", "exclusion", "conditions", "validity", "payment", "warranty", "tax_and_freight"]
_RULES = {
    "price": re.compile(r"\b(?:grand total|sub.?total|base (?:price|bid)|extended price|unit price|lot total|lump sum)\b", re.I),
    "exclusion": re.compile(r"\b(?:exclude[ds]?|exclusions?|not included|not in scope|by others|buyer.s responsibility)\b", re.I),
    "conditions": re.compile(r"\b(?:subject to|conditional on|unless|volume discount|at additional cost|optional|escalation)\b", re.I),
    "validity": re.compile(r"\b(?:valid (?:until|through|for)|price validity|expiry date|expires?|expiration)\b", re.I),
    "payment": re.compile(r"\b(?:payment terms?|deposit|milestone payments?|balance due|net \d{1,3}|due upon)\b", re.I),
    "warranty": re.compile(r"\b(?:warrant(?:y|ies)|defect liability|extended coverage)\b", re.I),
    "tax_and_freight": re.compile(r"\b(?:tax(?:es)?|dut(?:y|ies)|freight|incoterms?|shipping|customs|transport charges)\b", re.I),
}
MAX_SIGNALS = 250
MAX_QUOTE = 1_000


class DocumentSignal(BaseModel):
    kind: EvidenceKind
    page: int
    quote: str
    sha256: str
    extraction: Literal["document_text", "ocr_requires_review"]


class BidDocumentReview(BaseModel):
    document: str
    sha256: str
    revision: str | None
    pages: int
    unavailable_text_pages: list[int]
    ocr_review_pages: list[int]
    signals: list[DocumentSignal]
    omitted_signals: int
    needs_human: list[str] = Field(default_factory=list)
    notice: str = "Review leads only. No amount, item mapping, validity, or scope is accepted from these snippets."


def _scan(doc: ParsedDocument) -> BidDocumentReview:
    signals: list[DocumentSignal] = []
    unavailable, ocr, omitted = [], [], 0
    seen: set[tuple] = set()
    for page in doc.pages:
        if page.status == "ok":
            mode, text = "document_text", page.text
        else:
            unavailable.append(page.number)
            if not page.ocr_text:
                continue
            ocr.append(page.number)
            mode, text = "ocr_requires_review", page.ocr_text
        lines = text.splitlines()
        for i, line in enumerate(lines):
            cleaned = line.strip()
            if not cleaned:
                continue
            for kind, rule in _RULES.items():
                if not rule.search(cleaned):
                    continue
                quote = line[:MAX_QUOTE]
                # Preserve a likely text continuation only as a search lead, never as quoted machine facts.
                if (len(line) < MAX_QUOTE and cleaned.endswith((':', ';')) and i + 1 < len(lines)
                        and lines[i + 1].strip() and len(line) + len(lines[i + 1]) + 1 <= MAX_QUOTE):
                    quote += "\n" + lines[i + 1]
                key = (page.number, kind, quote)
                if key in seen:
                    continue
                seen.add(key)
                if len(signals) >= MAX_SIGNALS:
                    omitted += 1
                    continue
                signals.append(DocumentSignal(kind=kind, page=page.number, quote=quote, sha256=doc.sha256, extraction=mode))
    hints = ["Review source tables and commercial text and transcribe confirmed amounts, units, conditions and evidence before bid leveling."]
    if unavailable:
        hints.append("Review source pages without reliable native text. OCR snippets are unverified.")
    if omitted:
        hints.append("The review signal cap was reached. Inspect remaining pages for qualifications.")
    return BidDocumentReview(document=doc.name, sha256=doc.sha256, revision=doc.effective_revision,
                             pages=len(doc.pages), unavailable_text_pages=unavailable,
                             ocr_review_pages=ocr, signals=signals, omitted_signals=omitted, needs_human=hints)


def preview_bid_document(name: str, content: bytes) -> BidDocumentReview:
    if Path(name).suffix.lower() not in {".pdf", ".txt"}:
        raise ValueError("Provide a PDF or UTF-8 text quote.")
    if Path(name).suffix.lower() == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("The supplied PDF does not have a PDF header.")
    return _scan(parse_bytes(Path(name).name, content, "bid"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    args = parser.parse_args(argv)
    try:
        with args.document.open("rb") as source:
            content = source.read(MAX_DOCUMENT_BYTES + 1)
        result = preview_bid_document(args.document.name, content)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
