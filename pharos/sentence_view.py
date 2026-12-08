"""Sentence-per-line view of a document, so a figure is read against its own sentence."""
from __future__ import annotations

import re

from .ingest import ParsedDocument

_SENTENCE_END = re.compile(r"(?<=[A-Za-z%\)]\.)\s+(?=[A-Z(])")


def sentence_view(doc: ParsedDocument) -> ParsedDocument:
    """One sentence per line, so a figure is read against its own sentence and not a neighbour's on the same line."""
    pages = []
    changed = False
    for page in doc.pages:
        if page.status != "ok" or page.ruled_tables:
            pages.append(page)
            continue
        lines = []
        for raw in page.text.splitlines():
            parts = _SENTENCE_END.split(raw.strip()) if len(raw) > 40 and "|" not in raw else [raw]
            if len(parts) > 1:
                lines.extend(parts)
                changed = True
            else:
                lines.append(raw)
        pages.append(page.model_copy(update={"text": chr(10).join(lines), "raw_text": page.raw_text or page.text}))
    return doc.model_copy(update={"pages": pages}) if changed else doc
