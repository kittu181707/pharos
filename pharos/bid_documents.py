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


EvidenceKind = Literal["price", "exclusion", "conditions", "validity", "payment", "warranty", "tax_and_freight",
                       "attachment_reference"]
_RULES = {
    "price": re.compile(r"\b(?:grand total|sub.?total|base (?:price|bid)|extended price|unit price|lot total|lump sum)\b", re.I),
    "exclusion": re.compile(
        r"\b(?:exclude[ds]?|exclusions?|not (?:included|covered|in scope|provided)|does not (?:include|cover)|"
        r"do not (?:include|cover)|by others|buyer['’]s (?:responsibility|expense)|"
        r"(?:owner|purchaser|customer)[’']s (?:responsibility|expense)|outside (?:our |the )?scope)\b", re.I,
    ),
    "conditions": re.compile(
        r"\b(?:subject to|conditional (?:on|upon)|unless|only if|provided that|contingent (?:on|upon)|"
        r"limited to|whichever (?:comes|occurs) first|volume discount|at additional cost|optional|escalation)\b", re.I,
    ),
    "validity": re.compile(r"\b(?:valid (?:until|through|for)|price validity|expiry date|expires?|expiration)\b", re.I),
    "payment": re.compile(r"\b(?:payment terms?|deposit|milestone payments?|balance due|net \d{1,3}|due upon)\b", re.I),
    "warranty": re.compile(r"\b(?:warrant(?:y|ies)|defect liability|extended coverage)\b", re.I),
    "attachment_reference": re.compile(
        r"^\s*(?:\[[0-9A-Za-z]{1,4}\]\s*)?(?:annex|appendix|addendum|attachment|exhibit)\s+[0-9A-Za-z]{1,16}\b"
        r"|\b(?:see|refer to|per|in accordance with|subject to|as (?:set out|specified) in)\s+"
        r"(?:(?:the|attached|enclosed)\s+){0,2}(?:annex|appendix|addendum|attachment|exhibit|"
        r"schedule\s+[0-9A-Za-z]{1,8}|[\w.-]+\.pdf)\b"
        r"|\b(?:attached|enclosed)\s+(?:terms|warranty|conditions|commercial (?:schedule|terms))\b", re.I,
    ),
    "tax_and_freight": re.compile(r"\b(?:tax(?:es)?|dut(?:y|ies)|freight|incoterms?|shipping|customs|transport charges)\b", re.I),
}
MAX_SIGNALS = 250
MAX_QUOTE = 1_000
MAX_PACKET_DOCUMENTS = 8
MAX_PACKET_BYTES = 2 * MAX_DOCUMENT_BYTES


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


class BidPacketReview(BaseModel):
    quotation: BidDocumentReview
    supplied_attachments: list[BidDocumentReview]
    needs_human: list[str]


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
                match = rule.search(line)
                if match is None:
                    continue
                # A cropped review lead must retain the qualifier that triggered it.
                start = max(0, min(match.start() - MAX_QUOTE // 3, len(line) - MAX_QUOTE))
                quote = line[start:start + MAX_QUOTE]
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
    if any(signal.kind == "attachment_reference" for signal in signals):
        hints.append("Obtain and verify referenced annexes, addenda or attached terms; a page reference does not prove they were reviewed.")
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


def preview_bid_packet(
    quotation: tuple[str, bytes], attachments: tuple[tuple[str, bytes], ...] = (),
) -> BidPacketReview:
    """Review explicitly supplied local files separately, without resolving references."""
    sources = (quotation, *attachments)
    if len(sources) > MAX_PACKET_DOCUMENTS:
        raise ValueError(f"Provide no more than {MAX_PACKET_DOCUMENTS} files per bid packet.")
    if sum(len(content) for _, content in sources) > MAX_PACKET_BYTES:
        raise ValueError(f"Bid packet exceeds the {MAX_PACKET_BYTES}-byte limit.")
    reviews = [preview_bid_document(name, content) for name, content in sources]
    return BidPacketReview(
        quotation=reviews[0], supplied_attachments=reviews[1:],
        needs_human=[
            "Check completeness, revision, document priority and conflicting terms against the supplier's original packet.",
            "Supplied files are not matched automatically to cited references; embedded PDF files and external links were not opened.",
            "No price, warranty, scope or executable offer has been accepted or normalized.",
        ],
    )


def _read_source(path: Path, remaining: int) -> tuple[str, bytes]:
    with path.open("rb") as source:
        content = source.read(min(MAX_DOCUMENT_BYTES, remaining) + 1)
    if len(content) > MAX_DOCUMENT_BYTES:
        raise ValueError(f"Document exceeds the {MAX_DOCUMENT_BYTES}-byte limit.")
    if len(content) > remaining:
        raise ValueError(f"Bid packet exceeds the {MAX_PACKET_BYTES}-byte limit.")
    return path.name, content


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("document", type=Path)
    parser.add_argument("--attachment", type=Path, action="append", default=[],
                        help="An explicitly supplied local PDF or text attachment; repeat as needed.")
    args = parser.parse_args(argv)
    try:
        if len(args.attachment) >= MAX_PACKET_DOCUMENTS:
            raise ValueError(f"Provide no more than {MAX_PACKET_DOCUMENTS} files per bid packet.")
        quotation = _read_source(args.document, MAX_PACKET_BYTES)
        if args.attachment:
            remaining = MAX_PACKET_BYTES - len(quotation[1])
            attachments = []
            for path in args.attachment:
                item = _read_source(path, remaining)
                attachments.append(item)
                remaining -= len(item[1])
            result = preview_bid_packet(quotation, tuple(attachments))
        else:
            result = preview_bid_document(*quotation)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
