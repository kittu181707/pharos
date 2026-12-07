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
_DITTO = re.compile(r'^(?:"|\'\'|ditto|do\.?)$', re.I)
_CONT_BANNER = re.compile(r"^(?:table\b.*?\(?\bcont(?:inued|\.?)\)?|\(?\s*cont(?:inued|\.?)\s*\)?)\s*:?$", re.I)
_PAGE_FOOTER = re.compile(r"^(?:page\s+\d+(?:\s+of\s+\d+)?|[-–—]\s*\d+\s*[-–—]|\d+)$", re.I)
_UNIT_LABEL = re.compile(r"^(.*?)\s*\(\s*(kVA|MVA|kV|V|%|kW|W|kg|lb|lbs|mm|cm|m|in|A|kA|Hz|weeks|days|t)\s*\)\s*:?$", re.I)
_TRAIL_UNIT = re.compile(r"^[A-Za-z%/]{1,5}$")


@dataclass
class MultiTable:
    page: int
    header_line: str
    models: list[str]
    rows: list[tuple[str, list[str], str, str]]  # label, cells, raw line, trailing unit
    model_raws: Optional[list[str]] = None  # models-in-rows tables: the raw row of each model
    lines: Optional[list[str]] = None  # every raw line the table occupies
    continued_from: Optional[int] = None  # source page when header was carried over across page boundary
    col_defs: Optional[list[list]] = None  # column definitions for models-in-rows continuation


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


def _is_cell_or_ditto(tok: str, allow_ditto: bool = False) -> bool:
    return bool(_CELL.match(tok)) or (allow_ditto and bool(_DITTO.match(tok)))


def _row(line: str, k: int, prev_cells: Optional[list[str]] = None, allow_ditto: bool = False) -> Optional[tuple[str, list[str], str]]:
    toks = line.split()
    unit = ""
    if toks and _TRAIL_UNIT.match(toks[-1]) and not _CELL.match(toks[-1]):
        unit = toks[-1]
        toks = toks[:-1]
    use_ditto = allow_ditto or (prev_cells is not None)
    label, cells = _suffix(toks, lambda t: _is_cell_or_ditto(t, allow_ditto=use_ditto))
    if len(cells) != k or not label:
        return None
    if use_ditto:
        resolved: list[str] = []
        for idx, c in enumerate(cells):
            if _DITTO.match(c):
                if resolved:
                    resolved.append(resolved[-1])
                elif prev_cells is not None:
                    resolved.append(prev_cells[idx])
                else:
                    return None
            else:
                resolved.append(c)
        cells = resolved
    return " ".join(label), cells, unit


def propagate_merged_cells(rows: list[list[str]], *, first_data_col: int = 0, propagate_col0: bool = False) -> list[list[str]]:
    """Expand vertically/horizontally merged (empty or ditto) cells in a 2D table grid."""
    if not rows:
        return []
    out = [list(r) for r in rows]
    for r_idx, row in enumerate(out):
        for c_idx in range(len(row)):
            if c_idx < first_data_col and not propagate_col0:
                continue
            val = row[c_idx].strip()
            if val == "" or _DITTO.match(val):
                if r_idx > 0 and out[r_idx - 1][c_idx].strip():
                    row[c_idx] = out[r_idx - 1][c_idx]
                elif c_idx > first_data_col and row[c_idx - 1].strip():
                    row[c_idx] = row[c_idx - 1]
    return out


def find_tables(page: Page) -> list[MultiTable]:
    lines = [ln.strip() for ln in page.text.splitlines()]
    out: list[MultiTable] = []
    i = 0
    while i < len(lines):
        hdr = _header(lines[i]) if lines[i] else None
        if hdr:
            rows = []
            tbl_lines = [lines[i]]
            j = i + 1
            while j < len(lines):
                if not lines[j]:
                    j += 1
                    continue
                prev_cells = rows[-1][1] if rows else None
                r = _row(lines[j], len(hdr), prev_cells=prev_cells)
                if r is None:
                    break
                rows.append((r[0], r[1], lines[j], r[2]))
                tbl_lines.append(lines[j])
                j += 1
            if len(rows) >= 2:
                out.append(MultiTable(page.number, lines[i], hdr, rows, lines=tbl_lines))
                i = j
                continue
        i += 1
    return out


_COLS = [
    (re.compile(r"^(kva|mva|capacity|rating|power)$", re.I), "Rated power", "kVA"),
    (re.compile(r"^(hv|primary)$", re.I), "Primary voltage", None),
    (re.compile(r"^(lv|secondary)$", re.I), "Secondary voltage", None),
    (re.compile(r"^(z|impedance|%z)$", re.I), "Impedance", "%"),
    (re.compile(r"^(connection|vector|winding|group)$", re.I), "Winding connection", ""),
    (re.compile(r"^(loss|losses)$", re.I), "Total losses", None),
    (re.compile(r"^(mass|weight)$", re.I), "Total weight", None),
    (re.compile(r"^(heaviest|largest)$", re.I), "Heaviest transport weight", None),
]
_MODEL_HEAD = re.compile(r"^(model|type|catalog(ue)?(\s+no\.?)?|cat\.?\s*no\.?|part)\b", re.I)
_UNIT_TOKEN = re.compile(r"^\(\s*([A-Za-z%]{1,5})\s*\)$")


_SWG = re.compile(
    r"(?P<v>Rated\s+kV|Voltage\s+kV|Max\.?\s+kV)|(?P<c>Cont(?:\.|inuous)?\s+A)|(?P<b>Main\s+bus\s+A|Bus\s+A)|"
    r"(?P<s>SCCR\s+kA|Short[- ]circuit\s+kA|kA\s+SC)|(?P<i>BIL\s+kV)|(?P<e>Enclosure|NEMA)", re.I)
_SWG_COLS = {"v": ("Rated maximum voltage", "kV"), "c": ("Continuous current", "A"), "b": ("Main bus rating", "A"),
             "s": ("Short-circuit rating", "kA"), "i": ("BIL", "kV"), "e": ("Enclosure", "")}


def _row_columns(header: str) -> Optional[list[list]]:
    toks = header.split()
    if not toks or not _MODEL_HEAD.match(toks[0]):
        return None
    sw = [m.lastgroup for m in _SWG.finditer(" ".join(toks[1:]))]
    if len(sw) >= 3:
        return [list(_SWG_COLS[g]) for g in sw]
    cols: list[list] = []  # [label, unit]
    for t in toks[1:]:
        u = _UNIT_TOKEN.match(t)
        if u and cols:
            cols[-1][1] = u.group(1)
            continue
        for rx, label, unit in _COLS:
            if rx.match(t):
                cols.append([label, unit])
                break
    return cols if len(cols) >= 3 else None


_GRID_COLUMNS = [
    (r"rated (?:power|capacity)", "Rated power", {"kva", "mva"}),
    (r"rated (?:maximum )?voltage", "Rated voltage", {"kv"}),
    (r"continuous current", "Continuous current", {"a"}),
    (r"main bus(?: rating)?", "Main bus", {"a"}),
    (r"short[ -]circuit(?: rating| withstand)?", "Short-circuit rating", {"ka"}),
    (r"bil", "BIL", {"kv"}),
    (r"nema(?: type)?|enclosure", "NEMA type", {""}),
    (r"primary voltage|hv", "Primary voltage", {"v", "kv"}),
    (r"secondary voltage|lv", "Secondary voltage", {"v", "kv"}),
    (r"impedance|z", "Impedance", {"%"}),
    (r"winding(?: connection)?|vector group", "Winding connection", {""}),
    (r"(?:total )?losses", "Total losses", {"kw", "w"}),
    (r"total (?:weight|mass)", "Total weight", {"kg", "lb", "lbs", "t"}),
    (r"heaviest(?: (?:transport )?(?:piece|weight))?", "Heaviest transport weight", {"kg", "lb", "lbs", "t"}),
    (r"frequency", "Frequency", {"hz"}),
]


def _grid_column(cell: str) -> Optional[tuple[str, str]]:
    header = _UNIT_LABEL.fullmatch(cell)
    label, unit = (header[1], header[2]) if header else (cell, "")
    return next(((canonical, unit) for pattern, canonical, units in _GRID_COLUMNS
                 if unit.lower() in units and re.fullmatch(pattern, label, re.I)), None)


def _grid_row_tables(page: Page) -> list[MultiTable]:
    """Use the page's ruled cells for column alignment and its original text for citations."""
    out: list[MultiTable] = []
    page_text = "\n" + "\n".join(line.strip() for line in page.text.splitlines()) + "\n"
    for table in page.ruled_tables:
        header, *body = table.cells
        has_models = bool(re.fullmatch(r"model(?: (?:no\.?|number))?|catalog(?:ue)? (?:no\.?|number)", header[0], re.I))
        first_data_col = 1 if has_models else 0
        if (not has_models and len(body) != 1) or len(header) - first_data_col < 3:
            continue
        cols = [column for cell in header[first_data_col:] if (column := _grid_column(cell)) is not None]
        if len(cols) != len(header) - first_data_col or len({label for label, _ in cols}) != len(cols):
            continue
        if any(len(row) != len(header) for row in body):
            continue
        models = [row[0] for row in body] if has_models else []
        if any(not _is_header_token(model) or not re.fullmatch(r"[\w./-]+", model) for model in models):
            continue
        if len({_norm(model) for model in models}) != len(models):
            continue
        # Only rewrite a table whose crop matches a complete block on the page. This keeps nearby prose
        # and disallows guessing how cells were grouped when the text layer reads in a different order.
        lines = table.lines
        raw_rows = [" ".join(cell for cell in row if cell) for row in body]
        block = "\n".join(lines)
        if (len(lines) <= len(body) or f"\n{block}\n" not in page_text
                or raw_rows != [" ".join(line.split()) for line in lines[-len(body):]]):
            continue
        propagated_body = propagate_merged_cells(body, first_data_col=first_data_col, propagate_col0=False)
        rows = []
        for i, (label, unit) in enumerate(cols, start=first_data_col):
            values = [row[i] for row in propagated_body]
            if unit:
                values = [value if re.fullmatch(r"\d+(?:[.,]\d+)*", value) else "" for value in values]
            rows.append((label, values, " | ".join(lines), unit))
        out.append(MultiTable(
            page.number,
            " ".join(lines[:-len(body)]),
            models,
            rows,
            model_raws=lines[-len(body):],
            lines=lines,
        ))
    return out


def find_row_tables(page: Page) -> list[MultiTable]:
    """Catalogue tables with one model per row and a column per parameter, transposed into models-in-columns form."""
    grids = _grid_row_tables(page)
    covered_lines = {line for table in grids for line in table.lines or []}
    lines = [ln.strip() for ln in page.text.splitlines()]
    out: list[MultiTable] = list(grids)
    i = 0
    while i < len(lines):
        cols = _row_columns(lines[i]) if lines[i] else None
        if not cols:
            i += 1
            continue
        j = i + 1
        pending_units = None
        if j < len(lines) and lines[j] and all(_UNIT_TOKEN.match(t) for t in lines[j].split()):
            pending_units = [_UNIT_TOKEN.match(t).group(1) for t in lines[j].split()]
            j += 1
        rows: list[tuple[str, list[str], str]] = []
        while j < len(lines):
            if not lines[j]:
                j += 1
                continue
            toks = lines[j].split()
            if cols[-1][0] == "Enclosure" and len(toks) > len(cols) + 1:
                toks = toks[: len(cols)] + [" ".join(toks[len(cols):])]
            if len(toks) != len(cols) + 1 or not re.search(r"\d", toks[0]):
                break
            rows.append((toks[0], toks[1:], lines[j]))
            j += 1
        if len(rows) < 2:
            i += 1
            continue
        numeric = [k for k in range(len(cols)) if cols[k][0] != "Enclosure" and all(_CELL.match(r[1][k]) for r in rows)]
        lacking = [k for k in numeric if cols[k][1] is None]
        if pending_units and len(pending_units) == len(lacking):
            for k, u in zip(lacking, pending_units):
                cols[k][1] = u
        kept = [k for k in range(len(cols)) if cols[k][1] is not None or k not in numeric]
        header_text = lines[i]
        if covered_lines.intersection(lines[i:j]):
            i = j
            continue
        out.append(MultiTable(page.number, header_text, [r[0] for r in rows],
                              [(cols[k][0], [r[1][k] for r in rows], "", cols[k][1] or "") for k in kept],
                              model_raws=[r[2] for r in rows], lines=lines[i:j], col_defs=[cols[k] for k in kept]))
        i = j
    return out


def model_tables(page: Page) -> list[MultiTable]:
    row_tables = find_row_tables(page)
    row_headers = {line for table in row_tables for line in table.lines or []}
    return [table for table in find_tables(page) if table.header_line not in row_headers] + row_tables


def _ends_at_page_bottom(page: Page, table: MultiTable) -> bool:
    """True when `table` reaches the end of `page.text` (ignoring blank lines and page footers)."""
    if not table.lines:
        return False
    lines = [ln.strip() for ln in page.text.splitlines()]
    last_tbl = table.lines[-1].strip()
    idx = -1
    for i in range(len(lines) - 1, -1, -1):
        if lines[i] == last_tbl:
            idx = i
            break
    if idx < 0:
        return False
    trailing = [ln for ln in lines[idx + 1:] if ln and not _PAGE_FOOTER.match(ln)]
    return len(trailing) == 0


def _continue_table_on_page(page: Page, prev: MultiTable) -> Optional[MultiTable]:
    """Continue `prev` onto `page` when the header was not repeated across a page boundary."""
    lines = [ln.strip() for ln in page.text.splitlines()]
    j = 0
    while j < len(lines) and (not lines[j] or _CONT_BANNER.match(lines[j])):
        j += 1
    if j >= len(lines):
        return None
    if lines[j] == prev.header_line or _row_columns(lines[j]):
        return None  # page already has its own header
    if prev.model_raws is None and _header(lines[j]) and not _row(lines[j], len(prev.models), allow_ditto=True):
        return None
    if prev.model_raws is not None and prev.col_defs:
        # models-in-rows continuation
        ncols = len(prev.col_defs)
        rows: list[tuple[str, list[str], str]] = []
        tbl_lines: list[str] = []
        k = j
        while k < len(lines):
            if not lines[k]:
                k += 1
                continue
            toks = lines[k].split()
            if prev.col_defs[-1][0] == "Enclosure" and len(toks) > ncols + 1:
                toks = toks[:ncols] + [" ".join(toks[ncols:])]
            if len(toks) != ncols + 1 or not re.search(r"\d", toks[0]):
                break
            rows.append((toks[0], toks[1:], lines[k]))
            tbl_lines.append(lines[k])
            k += 1
        if not rows:
            return None
        return MultiTable(
            page.number,
            prev.header_line,
            [r[0] for r in rows],
            [(prev.col_defs[c][0], [r[1][c] for r in rows], "", prev.col_defs[c][1] or "") for c in range(ncols)],
            model_raws=[r[2] for r in rows],
            lines=tbl_lines,
            continued_from=prev.continued_from or prev.page,
            col_defs=prev.col_defs,
        )
    # models-in-columns continuation
    rows_col: list[tuple[str, list[str], str, str]] = []
    tbl_lines = []
    prev_cells = prev.rows[-1][1] if prev.rows else None
    k = j
    while k < len(lines):
        if not lines[k]:
            k += 1
            continue
        r = _row(lines[k], len(prev.models), prev_cells=prev_cells)
        if r is None:
            break
        rows_col.append((r[0], r[1], lines[k], r[2]))
        tbl_lines.append(lines[k])
        prev_cells = r[1]
        k += 1
    if not rows_col:
        return None
    return MultiTable(
        page.number,
        prev.header_line,
        prev.models,
        rows_col,
        lines=tbl_lines,
        continued_from=prev.continued_from or prev.page,
    )


def model_tables_doc(doc: ParsedDocument) -> dict[int, list[MultiTable]]:
    """Find multi-model tables across all pages, carrying headers over across page boundaries."""
    by_page: dict[int, list[MultiTable]] = {}
    carry: Optional[MultiTable] = None
    for page in doc.pages:
        if page.status != "ok":
            carry = None
            continue
        tables = model_tables(page)
        if carry is not None:
            cont = _continue_table_on_page(page, carry)
            if cont is not None:
                cont_lines = set(cont.lines or [])
                tables = [cont] + [t for t in tables if not cont_lines.intersection(t.lines or [])]
        by_page[page.number] = tables
        carry = tables[-1] if tables and _ends_at_page_bottom(page, tables[-1]) else None
    return by_page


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
    quote_map: dict[str, str] = dict(doc.quote_map)
    notes: list[str] = list(doc.table_notes)
    ambiguous: list[dict] = []
    changed = False
    tables_by_page = model_tables_doc(doc)
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        tables = tables_by_page.get(page.number, [])
        if not tables:
            pages.append(page)
            continue
        changed = True
        drop = {line for table in tables for line in (table.lines or [table.header_line, *(row[2] for row in table.rows)])}
        keep = [ln for ln in page.text.splitlines() if ln.strip() not in drop]
        extra: list[str] = []
        for t in tables:
            col = choose_column(t.models, offered) if t.models else 0
            if col is None:
                why = "no offered model was given" if not offered else f"the offered model '{offered}' is not in the table"
                notes.append(f"p.{t.page}: a table lists models {', '.join(t.models)}; {why}, so its rows were not used")
                ambiguous.append({"page": t.page, "models": t.models, "rows": [(r[0], r[1], r[2], r[3]) for r in t.rows]})
                continue
            if t.continued_from:
                notes.append(f"p.{t.page}: continued table from p.{t.continued_from}")
            if t.models:
                notes.append(f"p.{t.page}: read column '{t.models[col]}' of a table listing {', '.join(t.models)}")
            else:
                notes.append(f"p.{t.page}: read the single data row of a ruled table")
            for label, cells, raw, unit in t.rows:
                if not cells[col]:
                    continue
                syn = _synthetic(label, cells[col], unit)
                extra.append(syn)
                row_cite = t.model_raws[col] if t.model_raws else raw
                quote_map[syn] = row_cite if t.continued_from else f"{t.header_line} | {row_cite}"
        pages.append(page.model_copy(update={"text": "\n".join(keep + extra), "raw_text": page.raw_text or page.text}))
    if not changed:
        return doc
    return doc.model_copy(update={"pages": pages, "quote_map": quote_map, "table_notes": notes, "ambiguous_rows": ambiguous})


_UNIT_HEAD = re.compile(r"^(item|parameter|characteristic|description|property)\b(?P<mid>.*?)\bunit\b(?P<tail>.*)$", re.I)
_UNIT_ROW = re.compile(r"^(?P<label>[A-Za-z][^\n]*?)\s+(?P<unit>kVA|MVA|kV|V|%|kW|W|kg|lbs?|mm|A|kA|Hz|-|\u2013)\s+(?P<rest>\S.*)$")
_OFFERED = re.compile(r"offered|proposed|submitted|this project|bid", re.I)
_BASELINE = re.compile(r"standard|baseline|catalog", re.I)


def apply_unit_columns(doc: ParsedDocument) -> ParsedDocument:
    """Tables laid out as 'Item | Unit | Value ...' become 'Item: value unit' lines. When a Standard/Baseline column sits
    beside an Offered one, only the offered value is read; the original row stays the citation."""
    if doc.role not in {"spec", "original", "alternate", "library"}:
        return doc
    qmap = dict(doc.quote_map)
    notes = list(doc.table_notes)
    pages = []
    changed = False
    header: Optional[str] = None
    header_page: Optional[int] = None
    nvals, pick = 1, 0
    for pg in doc.pages:
        if pg.status != "ok":
            header = None
            header_page = None
            pages.append(pg)
            continue
        out: list[str] = []
        continued_noted = False
        for line in pg.text.split("\n"):
            s = line.strip()
            h = _UNIT_HEAD.match(s)
            if h:
                header = s
                header_page = pg.number
                tail = h.group("tail")
                if _OFFERED.search(tail) and _BASELINE.search(tail):
                    nvals = 2
                    pick = 1 if _OFFERED.search(tail).start() > _BASELINE.search(tail).start() else 0
                else:
                    nvals, pick = 1, 0
                out.append(line)
                continue
            if header and header_page != pg.number and (_CONT_BANNER.match(s) or _PAGE_FOOTER.match(s) or not s):
                out.append(line)
                continue
            m = _UNIT_ROW.match(s) if header else None
            if not m:
                if header and s and not re.search(r"\d", s):
                    header = None  # a new heading ends the table
                    header_page = None
                out.append(line)
                continue
            unit, rest = m.group("unit"), m.group("rest").split()
            text_unit = unit in {"-", "\u2013"}
            numeric_idx = [k for k, t in enumerate(rest) if re.fullmatch(r"[\d.,]+", t)]
            if nvals == 2:
                if len(rest) < 2:
                    out.append(line)
                    continue
                if not text_unit and len(numeric_idx) >= 2:
                    value = rest[numeric_idx[pick]]
                    tail_toks = [t for k, t in enumerate(rest) if k not in numeric_idx[:2]]
                else:
                    value, tail_toks = rest[pick], rest[2:]
            elif text_unit:
                value, tail_toks = " ".join(rest), []
            elif numeric_idx:
                value = rest[numeric_idx[0]]
                tail_toks = rest[: numeric_idx[0]] + rest[numeric_idx[0] + 1:]  # 'maximum 13.0' keeps its qualifier
            else:
                value, tail_toks = rest[0], rest[1:]
            syn = f"{m.group('label')}: {value}" + ("" if text_unit else f" {unit}") + (f" {' '.join(tail_toks)}" if tail_toks else "")
            if header_page == pg.number:
                qmap[syn.strip()] = f"{header} | {s}"
            else:
                qmap[syn.strip()] = s
                if not continued_noted:
                    notes.append(f"p.{pg.number}: continued unit-column table from p.{header_page}")
                    continued_noted = True
            out.append(syn.strip())
            changed = True
        pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
    if not changed:
        return doc
    notes.append("tables with a Unit column were read row by row" + ("; the Offered column was used, not the Standard one" if any("Offered" in (q or "") or "offered" in (q or "").lower() for q in qmap.values()) else ""))
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
