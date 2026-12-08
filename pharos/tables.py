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
# A continuation is only trusted when the page announces it by an explicit table reference
# ("Table 2 (continued)") or a bare "(continued)"; descriptive titles are not enough.
_CONT_BANNER = re.compile(
    r"^(?:table\s+[\w.\-]+\b.*?\(?\s*cont(?:inued|\.)\s*\)?|\(?\s*cont(?:inued|\.)\s*\)?)\s*:?$", re.I)
_PAGE_FOOTER = re.compile(r"^(?:page\s+\d+(?:\s+of\s+\d+)?|[-\u2013\u2014]\s*\d+\s*[-\u2013\u2014]|\d+)$", re.I)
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
    continued_from: Optional[int] = None  # page whose column binding this headerless continuation inherits
    col_defs: Optional[list[list]] = None  # models-in-rows column definitions (for continuation)
    cell_sources: Optional[dict] = None  # (row index, model index) -> raw row a merged cell was filled from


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
    label, hdr = _suffix(toks, _is_header_token)
    # Two cities/dates or two lines of prose are not a header. Two positively
    # identified model codes following an explicit header can be bound just as
    # safely as three codes, provided measurement rows corroborate below.
    explicit_two = (
        len(hdr) == 2 and " ".join(label).casefold().rstrip(":") in
        {"model", "models", "model no.", "model number", "catalogue model", "catalog model"}
        and all(re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*\d[A-Za-z0-9-]*", model) for model in hdr)
    )
    if (len(hdr) < 3 and not explicit_two) or len(set(hdr)) != len(hdr):
        return None
    ints = all(re.fullmatch(r"\d{3,5}", t) for t in hdr)
    if ints and [int(t) for t in hdr] != sorted(int(t) for t in hdr):
        return None
    if not ints and not all(re.search(r"[A-Za-z]", t) for t in hdr):
        return None
    return hdr


def _row_values(line: str) -> Optional[tuple[str, list[str], str]]:
    toks = line.split()
    unit = ""
    if toks and _TRAIL_UNIT.match(toks[-1]) and not _CELL.match(toks[-1]):
        unit = toks[-1]
        toks = toks[:-1]
    label, cells = _suffix(toks, lambda t: bool(_CELL.match(t)))
    if not cells or not label:
        return None
    return " ".join(label), cells, unit


def _row(line: str, k: int) -> Optional[tuple[str, list[str], str]]:
    parts = _row_values(line)
    return parts if parts is not None and len(parts[1]) == k else None


def _row_ditto(line: str, k: int, prev_cells: Optional[list[str]] = None) -> Optional[tuple[str, list[str], str]]:
    """Like _row, but ditto marks repeat the cell to their left, else the cell above."""
    toks = line.split()
    unit = ""
    if toks and _TRAIL_UNIT.match(toks[-1]) and not _CELL.match(toks[-1]) and not _DITTO.match(toks[-1]):
        unit = toks[-1]
        toks = toks[:-1]
    label, cells = _suffix(toks, lambda t: bool(_CELL.match(t)) or bool(_DITTO.match(t)))
    if len(cells) != k or not label or not any(_DITTO.match(c) for c in cells):
        return None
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
    return " ".join(label), resolved, unit


def propagate_merged_cells(rows: list[list[str]], first_data_col: int = 0) -> tuple[list[list[str]], dict]:
    """Fill vertically merged (empty or ditto) cells from the nearest non-empty cell above.
    Returns the grid and {(row, col): source row index} so callers can cite the source row."""
    out = [list(r) for r in rows]
    sources: dict[tuple[int, int], int] = {}
    for r_idx in range(1, len(out)):
        for c_idx in range(first_data_col, len(out[r_idx])):
            if out[r_idx][c_idx].strip() == "" or _DITTO.match(out[r_idx][c_idx].strip()):
                above = out[r_idx - 1][c_idx].strip()
                if above:
                    out[r_idx][c_idx] = out[r_idx - 1][c_idx]
                    sources[(r_idx, c_idx)] = sources.get((r_idx - 1, c_idx), r_idx - 1)
    return out, sources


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
                r = _row(lines[j], len(hdr)) or _row_ditto(lines[j], len(hdr), rows[-1][1] if rows else None)
                if r is None:
                    break
                rows.append((r[0], r[1], lines[j], r[2]))
                j += 1
            corroborated = len({re.sub(r"[^a-z]", "", row[0].casefold()) for row in rows
                                 if _UNIT_LABEL.match(row[0]) or row[3]})
            if len(rows) >= 2 and (len(hdr) >= 3 or corroborated >= 2):
                out.append(MultiTable(page.number, lines[i], hdr, rows, lines=[lines[i], *(r[2] for r in rows)]))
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
    (r"(?:rated )?(?:power|capacity)|rating", "Rated power", {"kva", "mva"}),
    (r"rated (?:maximum )?voltage", "Rated voltage", {"kv"}),
    (r"continuous current", "Continuous current", {"a"}),
    (r"main bus(?: rating)?", "Main bus", {"a"}),
    (r"short[ -]circuit(?: rating| withstand)?|sccr", "Short-circuit rating", {"ka"}),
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


_MODEL_COLUMN = re.compile(r"(?:offered\s+)?model(?: (?:no\.?|number|id))?|catalog(?:ue)? (?:no\.?|number)|type", re.I)
_RATING_UNIT = r"kVA|MVA|kV|V|%Z?|dB\s*\(\s*A\s*\)|dBA?|deg\s*[CF]|°\s*[CF]|[CF]|kW|W|kg|lbs?|mm|cm|m|in|kA|A|Hz"
_HEADER_UNIT = re.compile(rf"^(.*?)\s*(?:\(\s*({_RATING_UNIT})\s*\)|[\s,]+({_RATING_UNIT}))\s*$", re.I)
_EXTRA_MODEL_COLUMNS = (
    (r"kva|mva", "Rated power"),
    (r"basic impulse(?: insulation)? level(?:\s*\(bil\))?|(?:lightning )?impulse withstand(?: level)?", "BIL"),
    (r"primary", "Primary voltage"), (r"secondary", "Secondary voltage"),
    (r"(?:average |avg )?(?:winding |temp(?:erature)? )?rise", "Temperature rise"),
    (r"sound(?: level)?|noise(?: level)?", "Sound level"),
)


def _model_column(cell: str) -> Optional[tuple[str, str]]:
    if column := _grid_column(cell):
        return column
    header = _HEADER_UNIT.fullmatch(cell)
    label, unit = (header[1], header[2] or header[3]) if header else (cell, "")
    if label.casefold() in {"kva", "mva"}:
        unit = label
    if unit.casefold() == "%z":
        unit = "%"
    if not unit and label.casefold() in {"primary", "secondary"}:
        # Unitless nameplate winding entries use volts only when the value
        # is an unambiguous integer-volts figure or a grounded-wye pair.
        unit = "nameplate volts"
    for pattern, canonical, units in _GRID_COLUMNS:
        if unit.casefold() in units and re.fullmatch(pattern, label, re.I):
            return canonical, unit
    for pattern, canonical in _EXTRA_MODEL_COLUMNS:
        if re.fullmatch(pattern, label, re.I):
            return canonical, unit
    return None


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
        propagated, sources = propagate_merged_cells(body, first_data_col)
        cell_sources: dict[tuple[int, int], str] = {}
        rows = []
        for ri, (i, (label, unit)) in enumerate(enumerate(cols, start=first_data_col)):
            values = [row[i] for row in propagated]
            for (r_idx, c_idx), src in sources.items():
                if c_idx == i and values[r_idx]:
                    cell_sources[(ri, r_idx)] = lines[-len(body):][src]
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
            cell_sources=cell_sources or None,
        ))
    return out


_PIPE_RULE = re.compile(r"^\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?$")


def _pipe_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().removeprefix("|").removesuffix("|").split("|")]


def _pipe_row_tables(page: Page) -> list[MultiTable]:
    """Bind delimited model rows by column position, with or without a separator rule."""
    out: list[MultiTable] = []
    lines = [ln.strip() for ln in page.text.splitlines()]
    i = 0
    while i + 1 < len(lines):
        header = _property_cells(lines[i])
        model_cols = [k for k, cell in enumerate(header) if _MODEL_COLUMN.fullmatch(cell)]
        ruled = lines[i].startswith("|") and _is_rule(lines[i + 1])
        if len(header) < 2 or (len(model_cols) != 1 and not ruled):
            i += 1
            continue
        model_col = model_cols[0] if len(model_cols) == 1 else None
        start = i + 1 + ruled
        j = start
        while j < len(lines) and lines[j] and ("|" in lines[j]) == ("|" in lines[i]):
            cells = _property_cells(lines[j])
            if len(cells) != len(header) or _is_rule(lines[j]):
                break
            if model_col is not None and not re.fullmatch(r"[\w./-]+", cells[model_col]):
                break
            j += 1
        if j == start:
            i += 1
            continue
        body = [_property_cells(line) for line in lines[start:j]]
        header_raw, raw_rows = lines[i], lines[start:j]
        block = lines[i:j]
        i = j
        if model_col is None and len(body) != 1:
            continue
        cols = [(k, *column) for k, cell in enumerate(header)
                if k != model_col and (column := _model_column(cell))]
        if not cols or (model_col is None and len(cols) != len(header)):
            continue
        models = [row[model_col] for row in body] if model_col is not None else []
        rows = [(label, [row[k] for row in body], " | ".join([header_raw, *raw_rows]), unit)
                for k, label, unit in cols]
        out.append(MultiTable(page.number, header_raw, models, rows, model_raws=raw_rows, lines=block))
    return out


def find_row_tables(page: Page) -> list[MultiTable]:
    """Catalogue tables with one model per row and a column per parameter, transposed into models-in-columns form."""
    grids = [*_grid_row_tables(page), *_pipe_row_tables(page)]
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
                              model_raws=[r[2] for r in rows], lines=lines[i:j],
                              col_defs=[cols[k] for k in kept]))
        i = j
    return out


def model_tables(page: Page) -> list[MultiTable]:
    delimited = [*find_row_tables(page), *_model_property_tables(page)]
    covered = {line for table in delimited for line in table.lines or []}
    return [table for table in find_tables(page) if table.header_line not in covered] + delimited


def _ends_at_page_bottom(page: Page, table: MultiTable) -> bool:
    """True when the table reaches the end of the page text (ignoring blanks and page footers)."""
    if not table.lines:
        return False
    lines = [ln.strip() for ln in page.text.splitlines()]
    last = table.lines[-1].strip()
    idx = max((i for i, ln in enumerate(lines) if ln == last), default=-1)
    if idx < 0:
        return False
    return not [ln for ln in lines[idx + 1:] if ln and not _PAGE_FOOTER.match(ln)]


def _continue_table_on_page(page: Page, prev: MultiTable) -> Optional[MultiTable]:
    """Continue `prev` onto a page that opens with an explicit continuation banner and has no header of its own."""
    lines = [ln.strip() for ln in page.text.splitlines()]
    j = 0
    while j < len(lines) and not lines[j]:
        j += 1
    if j >= len(lines) or not _CONT_BANNER.match(lines[j]):
        return None
    banner = lines[j]
    j += 1
    while j < len(lines) and not lines[j]:
        j += 1
    if j >= len(lines) or lines[j] == prev.header_line or _row_columns(lines[j]) or (
            prev.model_raws is None and _header(lines[j]) and not _row(lines[j], len(prev.models))):
        return None  # the page carries its own header
    inherited = prev.continued_from or prev.page
    if prev.model_raws is not None and prev.col_defs:
        ncols = len(prev.col_defs)
        rows: list[tuple[str, list[str], str]] = []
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
            k += 1
        if not rows:
            return None
        return MultiTable(page.number, banner, [r[0] for r in rows],
                          [(prev.col_defs[c][0], [r[1][c] for r in rows], "", prev.col_defs[c][1] or "") for c in range(ncols)],
                          model_raws=[r[2] for r in rows], lines=[banner] + [r[2] for r in rows],
                          continued_from=inherited, col_defs=prev.col_defs)
    if prev.model_raws is not None:
        return None
    rows_col: list[tuple[str, list[str], str, str]] = []
    k = j
    while k < len(lines):
        if not lines[k]:
            k += 1
            continue
        r = _row(lines[k], len(prev.models)) or _row_ditto(lines[k], len(prev.models), rows_col[-1][1] if rows_col else None)
        if r is None:
            break
        rows_col.append((r[0], r[1], lines[k], r[2]))
        k += 1
    if not rows_col:
        return None
    return MultiTable(page.number, banner, prev.models, rows_col,
                      lines=[banner] + [r[2] for r in rows_col], continued_from=inherited)


def choose_column(models: list[str], offered: Optional[str]) -> Optional[int]:
    if not offered:
        return None
    exact = [i for i, model in enumerate(models) if model.casefold() == offered.strip().casefold()]
    if exact:
        return exact[0] if len(exact) == 1 else None
    same = [i for i, model in enumerate(models) if _norm(model) == _norm(offered)]
    if same:
        return same[0] if len(same) == 1 else None
    nums = re.findall(r"\d+", offered)
    if nums and all(re.fullmatch(r"\d{3,5}", m) for m in models):
        hits = [idx for idx, m in enumerate(models) if m == nums[0]]
        if len(hits) == 1 and re.search(r"kva|mva|kw|^\d+$", offered.strip().lower()):
            return hits[0]
    return None


def _synthetic(label: str, value: str, unit: str) -> str:
    if unit == "nameplate volts":
        unit = "V" if re.fullmatch(r"(?:\d[\d,]{2,}|\d[\d,]*(?:GrdY|Y)/\d[\d,]*)", value, re.I) else ""
    m = _UNIT_LABEL.match(label)
    if m:
        label, unit = m[1], m[2]
    core = _VALUE_NOTE.sub("", value).rstrip()
    if unit and (_VALUE_NUMBER.fullmatch(core) or (
            unit.casefold() in {"v", "kv"} and re.fullmatch(r"\d[\d.,]*(?:GrdY|Y)?/\d[\d.,]*", core, re.I))):
        annotation = value[len(core):].strip()
        value = f"{core} {unit}" + (f" {annotation}" if annotation else "")
    return f"{label}: {value}"


_CONTINUED_SUFFIX = re.compile(r"\b(?:continued|cont\.)[).: –—-]*$", re.I)
_TABLE_TITLE = re.compile(r"\b(?:table|ratings?|data|specifications?|characteristics)\b", re.I)
_ORPHAN_LABEL_ALIASES = {
    "heat loss": "Total losses",
    "heat losses": "Total losses",
    "rating": "Rated power",
    "capacity": "Rated power",
    "frequency rating": "Frequency",
    "rated current": "Continuous current",
    "product weight": "Total weight",
}
_CONTINUATION_FIELDS = {
    "Rated power": "rated_kva",
    "Rated voltage": "rated_voltage_kv",
    "Continuous current": "continuous_current_a",
    "Main bus": "main_bus_a",
    "Short-circuit rating": "short_circuit_ka",
    "BIL": "bil_kv",
    "NEMA type": "nema_type",
    "Primary voltage": "primary_voltage_v",
    "Secondary voltage": "secondary_voltage_v",
    "Impedance": "impedance_pct",
    "Winding connection": "winding_config",
    "Total losses": "heat_loss_kw",
    "Total weight": "total_weight_kg",
    "Heaviest transport weight": "heaviest_transport_weight_kg",
    "Frequency": "frequency_hz",
}


def _orphan_continuation_rows(
    page: Page, owned: set[str], quote_map: dict[str, str],
) -> tuple[list[str], list[tuple[str, list[str], str, str]]]:
    """Identify numeric rows on a declared continuation without a local column binding."""
    lines = [line.strip() for line in page.text.splitlines() if line.strip()]
    start = next((i for i, line in enumerate(lines[:10])
                  if len(line) <= 120 and _CONTINUED_SUFFIX.search(line)
                  and (_TABLE_TITLE.search(line) or line.strip("().: –—-").lower() in {"continued", "cont"})), None)
    if start is None:
        return [], []
    heading = quote_map.get(lines[start], lines[start])
    dropped: list[str] = []
    rows: list[tuple[str, list[str], str, str]] = []
    seen_fields: set[str] = set()
    for index, raw in enumerate(lines[start + 1:]):
        parts = _row_values(raw) if raw not in owned else None
        if parts is None or len(parts[1]) < 2 or not all(re.fullmatch(r"\d+(?:[.,]\d+)*", cell) for cell in parts[1]):
            if rows or index >= 3:
                break
            continue
        label, cells, trailing_unit = parts
        label_unit = _UNIT_LABEL.fullmatch(label)
        name, unit = (label_unit[1], label_unit[2]) if label_unit else (label, trailing_unit)
        name = name.rstrip(":").strip()
        name = _ORPHAN_LABEL_ALIASES.get(name.lower(), name)
        # Identifying a parameter to hold requires no guessed unit or sample value.
        field = next((_CONTINUATION_FIELDS[canonical] for pattern, canonical, _ in _GRID_COLUMNS
                      if re.fullmatch(pattern, name, re.I)), None)
        if field is not None:
            dropped.append(raw)
            if field not in seen_fields:
                seen_fields.add(field)
                rows.append((field, cells, f"{heading} | {quote_map.get(raw, raw)}", unit))
    return dropped, rows


def apply_model_view(doc: ParsedDocument, offered: Optional[str]) -> ParsedDocument:
    """Return a copy of `doc` where multi-model tables are replaced by the offered model's lines (or withheld)."""
    if doc.role not in {"spec", "original", "alternate", "library"}:
        return doc
    pages: list[Page] = []
    quote_map: dict[str, str] = dict(doc.quote_map)
    notes: list[str] = list(doc.table_notes)
    ambiguous: list[dict] = []
    changed = False
    table_on_previous_page = False
    carry: Optional[MultiTable] = None
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            table_on_previous_page = False
            carry = None
            continue
        tables = model_tables(page)
        cont = _continue_table_on_page(page, carry) if carry is not None else None
        if cont is not None:
            cont_lines = set(cont.lines or [])
            tables = [cont] + [t for t in tables if not cont_lines.intersection(t.lines or [])]
        carry = tables[-1] if tables and tables[-1].models and _ends_at_page_bottom(page, tables[-1]) else None
        drop = {line for table in tables for line in (table.lines or [table.header_line, *(row[2] for row in table.rows)])}
        orphan_lines, orphan_rows = _orphan_continuation_rows(page, drop, quote_map) if table_on_previous_page else ([], [])
        table_on_previous_page = any(table.models for table in tables) or bool(orphan_rows)
        if orphan_rows:
            reason = f"p.{page.number}: a continued table lists numeric values without a same-page model binding; its rows were withheld"
            notes.append(reason)
            ambiguous.append({"page": page.number, "models": [], "rows": orphan_rows, "unbound_continuation": reason})
            drop.update(orphan_lines)
        if not tables and not orphan_rows:
            pages.append(page)
            continue
        changed = True
        model_names = {model for table in tables for model in table.models}
        if model_names:
            for line in page.text.splitlines():
                text = line.strip()
                if _CATALOG_BAND.fullmatch(text) or _note_for_other_model(text, model_names, offered):
                    drop.add(text)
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
                notes.append(f"p.{t.page}: continued table from p.{t.continued_from} (explicit continuation banner); "
                             f"read column '{t.models[col]}'")
            elif t.models:
                notes.append(f"p.{t.page}: read column '{t.models[col]}' of a table listing {', '.join(t.models)}")
            else:
                notes.append(f"p.{t.page}: read the single data row of a ruled table")
            for ri, (label, cells, raw, unit) in enumerate(t.rows):
                if _TABLE_BLANK.fullmatch(cells[col]):
                    continue
                syn = _synthetic(label, cells[col], unit)
                extra.append(syn)
                native = f"{t.header_line} | {t.model_raws[col] if t.model_raws else raw}"
                quote_map[f"page:{t.page}:{syn}"] = native
                quote_map[syn] = native
                if t.cell_sources and (ri, col) in t.cell_sources:
                    quote_map[syn] += f" | {t.cell_sources[(ri, col)]}"
                    quote_map[f"page:{t.page}:{syn}"] = quote_map[syn]
                    notes.append(f"p.{t.page}: merged cell for {label} filled from the row above")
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
    carried: Optional[tuple[str, int, int, int]] = None  # header, nvals, pick, page it was declared on
    for pg in doc.pages:
        if pg.status != "ok":
            pages.append(pg)
            carried = None
            continue
        out: list[str] = []
        header: Optional[str] = None
        nvals, pick = 1, 0
        header_page = pg.number
        first_line = next((ln.strip() for ln in pg.text.split("\n") if ln.strip()), "")
        if carried is not None and _CONT_BANNER.match(first_line):
            header, nvals, pick, header_page = carried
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
            m = _UNIT_ROW.match(s) if header else None
            if not m:
                if header and s and not re.search(r"\d", s) and not _CONT_BANNER.match(s):
                    header = None  # a new heading ends the table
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
            qmap[syn.strip()] = f"{header} | {s}" if header_page == pg.number else s
            if header_page != pg.number:
                note = f"p.{pg.number}: continued unit-column table from p.{header_page}"
                if note not in notes:
                    notes.append(note)
            out.append(syn.strip())
            changed = True
        carried = (header, nvals, pick, header_page) if header else None
        pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
    if not changed:
        return doc
    notes.append("tables with a Unit column were read row by row" + ("; the Offered column was used, not the Standard one" if any("Offered" in (q or "") or "offered" in (q or "").lower() for q in qmap.values()) else ""))
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})


# ----------------------------------------------------------------------------- property tables
# "Parameter | Value" pipe or aligned-space tables, "Item | Required | Offered" tables and header-banded tables whose
# value columns are winding sides become ordinary 'Label: value unit' lines; the original rows stay the citation.
_PROP_HEAD = re.compile(
    r"^(?:parameter|item|characteristic|description|property|attribute|specification|data|particulars)s?\b", re.I)
_OFFERED_COL = re.compile(r"offered|proposed|submitted|supplied|quoted|bid\b|actual|guaranteed|this\s+project|manufacturer", re.I)
_SPEC_COL = re.compile(r"required|requirement|specified|spec(?:ification)?\b|minimum|maximum|limit|standard|baseline|buyer|design\s+basis", re.I)
_SIDE_COL = re.compile(
    r"^(?:primary|secondary|h\.?v\.?|l\.?v\.?|high|low|line|neutral)(?:[\s-]+(?:side|winding|terminals?|bushings?|voltage))?$", re.I)
_SIDE_WORD = {"primary": "primary", "hv": "primary", "high": "primary", "secondary": "secondary", "lv": "secondary",
              "low": "secondary", "line": "line", "neutral": "neutral"}
_LABEL_UNIT = re.compile(r"^(.*?)\s*(?:\(\s*([^)\d][^)]{0,5})\s*\)|,\s*(kVA|MVA|kV|V|%|kW|W|kg|mm|A|kA|Hz|°\s*C|deg\s*C))\s*:?$", re.I)
_VALUE_NUMBER = re.compile(r"^[<>≤≥~]?\s*\d[\d.,]*$")
_TABLE_BLANK = re.compile(r"^(?:|[-–—]+|n/?a|none|not stated|tbd)$", re.I)
_BIL_ROW = re.compile(r"\b(?:bil|basic\s+impulse|impulse\s+withstand)\b", re.I)
_CATALOG_BAND = re.compile(r"[- ]*(?:section|range|sizes?)\b[^:]*:\s*\d[\d,]*(?:\s*/\s*\d[\d,]*)+\s*kVA\s*[- ]*", re.I)
_DOT_LEADER = re.compile(r"\s+\.{2,}\s+")
_NOTE_LINE = re.compile(r"^(?:footnote|note)(?:\s+\w+)?\s*:", re.I)
_VALUE_NOTE = re.compile(r"\s*(?:\[[\w]{1,3}\]|\(see\s+(?:foot)?note\s+\w+\))\s*$", re.I)


def _note_for_other_model(line: str, models: set[str], offered: Optional[str]) -> bool:
    note = _NOTE_LINE.match(line)
    if not note or not offered:
        return False
    subject = re.match(r"\s*(?:model\s+)?([\w./-]+)(?=\s|:)", line[note.end():], re.I)
    if not subject or choose_column(sorted(models), subject[1]) is None or _norm(subject[1]) == _norm(offered):
        return False
    # Keep notes that name the selected model as well as another model.
    model_tokens = re.findall(r"[\w./-]+", line[note.end() + subject.end():])
    return all(_norm(token.rstrip(".")) != _norm(offered) for token in model_tokens)


def _property_cells(line: str) -> list[str]:
    if "|" in line:
        return _pipe_cells(line)
    if _DOT_LEADER.search(line):
        return [cell.strip() for cell in _DOT_LEADER.split(line, maxsplit=1)]
    return [cell.strip() for cell in re.split(r"\s{2,}|\t", line.strip())]


def _is_rule(line: str) -> bool:
    return bool(_PIPE_RULE.fullmatch(line.strip()) or re.fullmatch(r"[-=_+| ]{3,}", line.strip())) and "-" in line + "="


def _property_label_unit(label: str, unit: str = "") -> tuple[str, str]:
    if label.casefold() in {"kva", "mva"}:
        unit = label
    elif (match := _HEADER_UNIT.fullmatch(label)) and not re.search(r"\d\s*$", match[1]):
        label, unit = match[1], match[2] or match[3]
    return label, "%" if unit.casefold() == "%z" else unit


def _property_value(label: str, value: str, unit: str = "") -> str:
    label, unit = _property_label_unit(label, unit)
    return _synthetic(label, value, unit)


def _model_property_tables(page: Page) -> list[MultiTable]:
    """A delimited property matrix with one explicitly named model per column."""
    lines = [line.strip() for line in page.text.splitlines()]
    tables = []
    i = 0
    while i < len(lines):
        head = _property_cells(lines[i])
        models = head[1:]
        if (len(models) < 2 or not (_MODEL_COLUMN.fullmatch(head[0]) or _PROP_HEAD.fullmatch(head[0]))
                or not all(_is_header_token(m) and re.fullmatch(r"[\w./-]+", m) for m in models)):
            i += 1
            continue
        j = i + 1
        rows = []
        while j < len(lines) and ("|" in lines[j]) == ("|" in lines[i]):
            raw = lines[j]
            if _is_rule(raw):
                j += 1
                continue
            cells = _property_cells(raw)
            if len(cells) != len(head) or not cells[0] or _NOTE_LINE.match(raw):
                break
            label, unit = _property_label_unit(cells[0].rstrip(":"))
            rows.append((label, cells[1:], raw, unit))
            j += 1
        if rows:
            tables.append(MultiTable(page.number, lines[i], models, rows, lines=lines[i:j]))
        i = j
    return tables


def apply_property_tables(doc: ParsedDocument) -> ParsedDocument:
    if doc.role not in {"spec", "original", "alternate", "library"}:
        return doc
    qmap, notes, pages, changed = dict(doc.quote_map), list(doc.table_notes), [], False
    for pg in doc.pages:
        if pg.status != "ok":
            pages.append(pg)
            continue
        lines = pg.text.split("\n")
        out: list[str] = []
        i = 0
        page_changed = False
        while i < len(lines):
            head = _property_cells(lines[i].strip()) if lines[i].strip() else []
            if not (len(head) >= 2 and _PROP_HEAD.match(head[0]) and not any(_VALUE_NUMBER.match(c) for c in head[1:])):
                raw = lines[i].strip()
                if (len(head) == 2 and head[0] and not _NOTE_LINE.match(raw)
                        and (raw.startswith("|") or _DOT_LEADER.search(raw)
                             or (i + 1 < len(lines) and len(_property_cells(lines[i + 1])) == 2))
                        and re.fullmatch(r"[^:=|\d][^:=|]*", head[0].rstrip(":"))
                        and not _TABLE_BLANK.fullmatch(head[1])):
                    syn = _property_value(head[0].rstrip(":"), head[1])
                    out.append(syn)
                    qmap[f"page:{pg.number}:{syn}"] = raw
                    qmap[syn] = raw
                    i += 1
                    page_changed = True
                    continue
                out.append(lines[i])
                i += 1
                continue
            j = i + 1
            header_rows, header_raw = [head], [lines[i].strip()]
            while j < len(lines) and lines[j].strip() and (_is_rule(lines[j]) or (
                    (cells := _property_cells(lines[j].strip()))[0] == "" and len(cells) >= 2
                    and not any(re.search(r"\d", c) for c in cells))):
                if not _is_rule(lines[j]):
                    header_rows.append(_property_cells(lines[j].strip()))
                    header_raw.append(lines[j].strip())
                j += 1
            width = max(len(r) for r in header_rows)
            names = [" ".join(r[k] for r in header_rows if k < len(r) and r[k]) for k in range(width)]
            unit_col = next((k for k in range(1, width) if re.fullmatch(r"units?", names[k], re.I)), None)
            side_cols = [k for k in range(1, width) if _SIDE_COL.fullmatch(names[k].strip())]
            if len(side_cols) >= 2 and len(side_cols) == width - 1:
                mode, pick = "sides", side_cols
            else:
                value_cols = [k for k in range(1, width) if k != unit_col]
                if doc.role == "spec":
                    pool = [k for k in value_cols if _SPEC_COL.search(names[k])] or value_cols
                else:
                    pool = [k for k in value_cols if _OFFERED_COL.search(names[k])] or (value_cols if len(value_cols) == 1 else [])
                mode, pick = "offered", pool
                if len(pick) != 1:
                    out.extend(lines[i:j])
                    i = j
                    continue
            rows_end = j
            converted: list[str] = []
            while rows_end < len(lines) and lines[rows_end].strip():
                raw = lines[rows_end].strip()
                if _is_rule(raw):
                    rows_end += 1
                    continue
                cells = _property_cells(raw)
                if len(cells) != width or _NOTE_LINE.match(raw) or (cells[0] == "" and not any(cells)):
                    break
                label, unit = cells[0].rstrip(":").strip(), ""
                if (lu := _LABEL_UNIT.match(label)):
                    label, unit = lu[1].strip(), (lu[2] or lu[3]).strip()
                syn = None
                if label and mode == "offered" and pick[0] < len(cells) and not _TABLE_BLANK.fullmatch(cells[pick[0]]):
                    value = cells[pick[0]]
                    column_unit = _HEADER_UNIT.fullmatch(names[pick[0]])
                    unit = (column_unit[2] or column_unit[3]) if column_unit else ""
                    if unit_col is not None and re.fullmatch(_RATING_UNIT, cells[unit_col], re.I):
                        unit = cells[unit_col]
                    syn = _property_value(cells[0].rstrip(":").strip(), value, unit)
                elif label and mode == "sides" and _BIL_ROW.search(label):
                    parts = []
                    for k in pick:
                        word = _SIDE_WORD[re.split(r"[\s-]", names[k].strip().casefold().replace(".", ""))[0]]
                        if k < len(cells) and _VALUE_NUMBER.match(cells[k]):
                            parts.append(f"{cells[k]} {unit or 'kV'} {word}")
                    syn = f"{label}: " + ", ".join(parts) if len(parts) >= 2 else None
                elif label and mode == "sides":
                    figures = {cells[k] for k in pick if k < len(cells)}
                    if len(figures) == 1 and _VALUE_NUMBER.match(next(iter(figures))):
                        syn = f"{label}: {next(iter(figures))}" + (f" {unit}" if unit else "")  # one figure for every side
                if syn:
                    converted.append(syn)
                    qmap[syn] = " | ".join([*header_raw, raw])
                    qmap[f"page:{pg.number}:{syn}"] = qmap[syn]
                    page_changed = True
                else:
                    converted.append(lines[rows_end])
                rows_end += 1
            out.extend(lines[i:j])
            out.extend(converted)
            i = rows_end
        if page_changed:
            changed = True
            note = f"p.{pg.number}: a Parameter/Value table was read row by row"
            if note not in notes:
                notes.append(note)
            pages.append(pg.model_copy(update={"text": "\n".join(out), "raw_text": pg.raw_text or pg.text}))
        else:
            pages.append(pg)
    if not changed:
        return doc
    return doc.model_copy(update={"pages": pages, "quote_map": qmap, "table_notes": notes})
