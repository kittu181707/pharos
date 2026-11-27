"""Multi-model catalogue tables: use the offered model's column, never the first number on the row.

A datasheet that lists several models in columns is the classic way to read the wrong value. This module
finds such tables in the page text. If the offered model matches a column, that column's cells become
ordinary single-model lines (with the original table row kept as the citation). If the offered model is
not known or not in the table, the table's rows are withheld and the fields they would have supplied are
reported as conflicting instead of guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from .ingest import ParsedDocument, Page

_CELL = re.compile(r"^\d[\w,./\-]*$")
_UNIT_LABEL = re.compile(r"^(.*?)\s*\(\s*(kVA|MVA|kV|V|%|kW|W|kg|lb|lbs|mm|cm|m|in|A|kA|Hz|weeks|days|t)\s*\)\s*:?$", re.I)
_TRAIL_UNIT = re.compile(r"^[A-Za-z%/]{1,5}$")


@dataclass
class MultiTable:
    page: int
    header_line: str
    models: list[str]
    rows: list[tuple[str, list[str], str, str]]  # label, cells, raw line, trailing unit


def _norm(tok: str) -> str:
    return re.sub(r"[^a-z0-9]", "", tok.lower())


def _is_header_token(tok: str) -> bool:
    return bool(re.search(r"[A-Za-z]", tok) and re.search(r"\d", tok) and len(tok) >= 3) or bool(re.fullmatch(r"\d{3,5}", tok))


def _suffix(tokens: list[str], pred) -> tuple[list[str], list[str]]:
    k = 0
    while k < len(tokens) and pred(tokens[-1 - k]):
        k += 1
    return tokens[: len(tokens) - k], tokens[len(tokens) - k:]


def _header(line: str) -> Optional[list[str]]:
    toks = line.split()
    _label, hdr = _suffix(toks, _is_header_token)
    if len(hdr) < 3 or len(set(hdr)) != len(hdr):
        return None
    ints = all(re.fullmatch(r"\d{3,5}", t) for t in hdr)
    if ints and [int(t) for t in hdr] != sorted(int(t) for t in hdr):
        return None
    if not ints and not all(re.search(r"[A-Za-z]", t) for t in hdr):
        return None
    return hdr


def _row(line: str, k: int) -> Optional[tuple[str, list[str], str]]:
    toks = line.split()
    unit = ""
    if toks and _TRAIL_UNIT.match(toks[-1]) and not _CELL.match(toks[-1]):
        unit = toks[-1]
        toks = toks[:-1]
    label, cells = _suffix(toks, lambda t: bool(_CELL.match(t)))
    if len(cells) != k or not label:
        return None
    return " ".join(label), cells, unit


def find_tables(page: Page) -> list[MultiTable]:
    lines = [ln.strip() for ln in page.text.splitlines()]
    out: list[MultiTable] = []
    i = 0
    while i < len(lines):
        hdr = _header(lines[i]) if lines[i] else None
        if hdr:
            rows = []
            j = i + 1
            while j < len(lines):
                if not lines[j]:
                    j += 1
                    continue
                r = _row(lines[j], len(hdr))
                if r is None:
                    break
                rows.append((r[0], r[1], lines[j], r[2]))
                j += 1
            if len(rows) >= 2:
                out.append(MultiTable(page.number, lines[i], hdr, rows))
                i = j
                continue
        i += 1
    return out


def choose_column(models: list[str], offered: Optional[str]) -> Optional[int]:
    if not offered:
        return None
    o = _norm(offered)
    for idx, m in enumerate(models):
        if _norm(m) == o:
            return idx
    nums = re.findall(r"\d+", offered)
    if nums and all(re.fullmatch(r"\d{3,5}", m) for m in models):
        hits = [idx for idx, m in enumerate(models) if m == nums[0]]
        if len(hits) == 1 and re.search(r"kva|mva|kw|^\d+$", offered.strip().lower()):
            return hits[0]
    return None


def _synthetic(label: str, value: str, unit: str) -> str:
    m = _UNIT_LABEL.match(label)
    if m:
        return f"{m.group(1)}: {value} {m.group(2)}"
    return f"{label}: {value} {unit}".strip()


def apply_model_view(doc: ParsedDocument, offered: Optional[str]) -> ParsedDocument:
    """Return a copy of `doc` where multi-model tables are replaced by the offered model's lines (or withheld)."""
    if doc.role not in {"spec", "original", "alternate", "library"}:
        return doc
    pages: list[Page] = []
    quote_map: dict[str, str] = {}
    notes: list[str] = []
    ambiguous: list[dict] = []
    changed = False
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        tables = find_tables(page)
        if not tables:
            pages.append(page)
            continue
        changed = True
        drop = {r[2] for t in tables for r in t.rows} | {t.header_line for t in tables}
        keep = [ln for ln in page.text.splitlines() if ln.strip() not in drop]
        extra: list[str] = []
        for t in tables:
            col = choose_column(t.models, offered)
            if col is None:
                why = "no offered model was given" if not offered else f"the offered model '{offered}' is not in the table"
                notes.append(f"p.{t.page}: a table lists models {', '.join(t.models)}; {why}, so its rows were not used")
                ambiguous.append({"page": t.page, "models": t.models, "rows": [(r[0], r[1], r[2], r[3]) for r in t.rows]})
                continue
            notes.append(f"p.{t.page}: read column '{t.models[col]}' of a table listing {', '.join(t.models)}")
            for label, cells, raw, unit in t.rows:
                syn = _synthetic(label, cells[col], unit)
                extra.append(syn)
                quote_map[syn] = f"{t.header_line} | {raw}"
        pages.append(page.model_copy(update={"text": "\n".join(keep + extra), "raw_text": page.text}))
    if not changed:
        return doc
    return doc.model_copy(update={"pages": pages, "quote_map": quote_map, "table_notes": notes, "ambiguous_rows": ambiguous})
