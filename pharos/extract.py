"""Rules-based field extraction with verified quotes.

The extractor reads text-based documents and returns, for every supported field, one of:
documented / not_stated / could_not_read / conflicting - each documented value carries the page
and the verbatim line it came from. No value is ever invented: if a line does not state a value
with a clear unit, the field stays not_stated.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from . import units as U
from .ingest import PRODUCT_DIMENSION_AXES, ParsedDocument
from .schemas import Evidence, FieldValue

NUM = U.NUM

EQUIPMENT_FIELDS = [
    "manufacturer",
    "model",
    "rated_kva",
    "primary_voltage_v",
    "secondary_voltage_v",
    "impedance_pct",
    "insulation_level_pct",
    "xd_subtransient_pct",
    "winding_config",
    "dimensions_mm",
    "heaviest_transport_weight_kg",
    "shipping_total_weight_kg",
    "total_weight_kg",
    "heat_loss_kw",
    "lead_time_weeks",
    "lead_time_start",
    "rated_voltage_kv",
    "continuous_current_a",
    "main_bus_a",
    "short_circuit_ka",
    "bil_kv",
    "tap_configuration",
    "temperature_rise_c",
    "nema_type",
    "frequency_hz",
    "overall_width_mm",
    "overall_length_mm",
    "overall_depth_mm",
    "overall_height_mm",
    "fuel_tank_l",
    "sound_level_dba",
    "efficiency_pct",
    "thd_pct",
    "voltage_dip_pct",
    "autonomy_min",
    "winding_material",
]
CONSTRAINT_FIELDS = [
    "elevator_capacity_kg",
    "slab_limit_kg_m2",
    "door_width_mm",
    "door_height_mm",
    "ceiling_clearance_mm",
    "cooling_capacity_kw",
    "handling_load_kg",
    "gross_lift_kg",
]
FIELD_LABELS = {
    "manufacturer": "Manufacturer",
    "model": "Model / type",
    "rated_kva": "Rated power (kVA)",
    "primary_voltage_v": "Primary voltage (V)",
    "secondary_voltage_v": "Secondary voltage (V)",
    "impedance_pct": "Impedance (%Z)",
    "insulation_level_pct": "Cable insulation level (%)",
    "xd_subtransient_pct": "Subtransient reactance Xd'' (%)",
    "winding_config": "Winding configuration",
    "dimensions_mm": "Overall dimensions (mm)",
    "heaviest_transport_weight_kg": "Heaviest transported section (kg)",
    "shipping_total_weight_kg": "Total shipping weight (kg)",
    "total_weight_kg": "Total weight (kg)",
    "heat_loss_kw": "Heat loss / rejection (kW)",
    "lead_time_weeks": "Quoted lead time (weeks)",
    "lead_time_start": "Lead-time start condition",
    "rated_voltage_kv": "Rated voltage (kV)",
    "continuous_current_a": "Rated continuous current (A)",
    "main_bus_a": "Main bus rating (A)",
    "short_circuit_ka": "Short-circuit / interrupting rating (kA)",
    "bil_kv": "Basic impulse level, BIL (kV)",
    "tap_configuration": "Transformer tap count and direction",
    "temperature_rise_c": "Temperature rise (°C)",
    "nema_type": "Enclosure type (NEMA)",
    "frequency_hz": "Frequency (Hz)",
    "overall_width_mm": "Overall width (mm)",
    "overall_length_mm": "Overall length (mm)",
    "overall_depth_mm": "Overall depth (mm)",
    "overall_height_mm": "Overall height (mm)",
    "fuel_tank_l": "Fuel tank capacity (L)",
    "sound_level_dba": "Sound level",
    "efficiency_pct": "Efficiency (%)",
    "thd_pct": "Total harmonic distortion (%)",
    "voltage_dip_pct": "Transient voltage dip (%)",
    "autonomy_min": "Battery autonomy / run time (min)",
    "winding_material": "Winding material",
    "standby_kw": "Standby rating (kW)",
    "prime_kw": "Prime rating (kW)",
    "continuous_kw": "Continuous rating (kW)",
    "rated_kw": "Rated power (kW)",
    "system_voltage": "System voltage (V)",
    "doe_efficiency_compliance": "DOE 2016 efficiency compliance",
    "seismic_qualification": "Seismic qualification",
    "seismic_sds": "Seismic design Sds (g)",
    "seismic_ip": "Seismic importance factor Ip",
    "elevator_capacity_kg": "Freight elevator capacity (kg)",
    "slab_limit_kg_m2": "Floor loading limit (kg/m²)",
    "door_width_mm": "Door clear width (mm)",
    "door_height_mm": "Door clear height (mm)",
    "ceiling_clearance_mm": "Ceiling / overhead clearance (mm)",
    "cooling_capacity_kw": "Room cooling capacity (kW)",
    "handling_load_kg": "Rigging and handling load per lift (kg)",
    "gross_lift_kg": "Documented gross weight of the whole lift (kg)",
}
FIELD_UNITS = {
    "rated_kva": "kVA",
    "primary_voltage_v": "V",
    "secondary_voltage_v": "V",
    "impedance_pct": "%",
    "insulation_level_pct": "%",
    "xd_subtransient_pct": "%",
    "dimensions_mm": "mm",
    "heaviest_transport_weight_kg": "kg",
    "shipping_total_weight_kg": "kg",
    "total_weight_kg": "kg",
    "heat_loss_kw": "kW",
    "lead_time_weeks": "weeks",
    "rated_voltage_kv": "kV",
    "continuous_current_a": "A",
    "main_bus_a": "A",
    "short_circuit_ka": "kA",
    "bil_kv": "kV",
    "temperature_rise_c": "°C",
    "frequency_hz": "Hz",
    "overall_width_mm": "mm",
    "overall_length_mm": "mm",
    "overall_depth_mm": "mm",
    "overall_height_mm": "mm",
    "fuel_tank_l": "L",
    "sound_level_dba": "dBA",
    "efficiency_pct": "%",
    "thd_pct": "%",
    "voltage_dip_pct": "%",
    "autonomy_min": "min",
    "standby_kw": "kW",
    "prime_kw": "kW",
    "continuous_kw": "kW",
    "rated_kw": "kW",
    "system_voltage": "V",
    "seismic_sds": "g",
    "elevator_capacity_kg": "kg",
    "slab_limit_kg_m2": "kg/m²",
    "door_width_mm": "mm",
    "door_height_mm": "mm",
    "ceiling_clearance_mm": "mm",
    "cooling_capacity_kw": "kW",
    "handling_load_kg": "kg",
    "gross_lift_kg": "kg",
}

# --------------------------------------------------------------------------- helpers
_TOL_RE = re.compile(r"(?:±|\+/-|\+-|plus or minus)\s*\d+(?:\.\d+)?\s*%?", re.I)
_TEMP_RE = re.compile(
    r"(?:\b(?:at|@)\s*\d{2,3}\s*°?\s*(?:deg\w*\.?\s*)?[CF]\b"
    r"|\(\s*\d{2,3}\s*°?\s*(?:deg\w*\.?\s*)?[CF]\s*\)"
    r"|\bref(?:erence|\.)?\s*(?:temp(?:erature|\.)?)?\s*\d{2,3}\s*°?\s*[CF]\b"
    r"|@\s*\d{2,3}\s*°?\s*[CF]\b)",
    re.I,
)
_STD_RE = re.compile(
    r"\b(?:IEEE|IEC|ANSI|NEMA|NFPA|UL|CSA|ISO|NEC|EN)\b[\s\-]*(?:Std\.?\s*)?[A-Z]?\d[\d.\-/]*(?:\.\d+)*",
    re.I,
)
_QUOTE_FIX = str.maketrans({"“": '"', "”": '"', "″": '"', "’": "'", "‘": "'", "′": "'"})


_LOADPCT_RE = re.compile(
    rf"(?:\bat\b|@)\s*{NUM}(?:\s*%?\s*(?:to|[-–])\s*{NUM})?\s*(?:%|percent\b)\s*(?:loading|load|rated|of\s+rated)\b", re.I,
)


def clean_line(line: str) -> str:
    s = line.translate(_QUOTE_FIX)
    s = _LOADPCT_RE.sub(" ", s)
    s = _TOL_RE.sub(" ", s)
    s = _TEMP_RE.sub(" ", s)
    s = _STD_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def verify_quote(page_text: str, quote: str) -> bool:
    """A quote verifies if every part (parts of a table-row citation are joined by ' | ') is on the page."""
    text = norm_ws(page_text).lower()
    return all(norm_ws(part).lower() in text for part in quote.split(" | ") if part.strip())


@dataclass
class Cand:
    value: Any
    page: int
    quote: str
    unit: Optional[str] = None
    explicit_unit: bool = True
    qualifier: Optional[str] = None
    detail: Any = None
    note: Optional[str] = None
    kind: str = ""
    extra_quotes: list[tuple[int, str]] = field(default_factory=list)


def _qualifier(line: str) -> Optional[str]:
    low = line.lower()
    if re.search(r"\b(not less than|at least|minimum|min\.?|no less than)\b|≥|>=", low):
        return "min"
    if re.search(
        r"\b(?:not\s+(?:to\s+)?(?:more|greater|exceed(?:ing)?)|no\s+(?:more|greater)\s+than|maximum|max\.?|at\s+most|up\s+to)\b|≤|<=",
        low,
    ):
        return "max"
    return None


_EDITORIAL_DIVIDER = re.compile(r"\*{10,}")
SPEC_OBLIGATION = re.compile(r"\b(?:shall|must|required(?: to)?|is mandatory|is prohibited|not permitted)\b", re.I)
SPEC_DIRECTIVE = re.compile(
    r"^(?:provide|include|supply|furnish|install|submit|deliver|have|meet|withstand|comply with|be equipped with)\b", re.I,
)
_SPEC_COORDINATOR = re.compile(r"(?:,\s*|\s+)(?:and|as well as|along with|plus)\s+", re.I)
_SPEC_QUANTITY = re.compile(rf"\b{NUM}\s*(?:[a-zA-Z°]+|%)")


def _split_spec_line(line: str) -> list[str]:
    """Separate instructions without splitting a shared subject or a numeric range."""
    separators = list(_SPEC_COORDINATOR.finditer(line))
    parts = []
    start = 0
    for index, separator in enumerate(separators):
        left = line[start:separator.start()].rstrip()
        end = separators[index + 1].start() if index + 1 < len(separators) else len(line)
        right = line[separator.end():end].strip()
        if not (SPEC_OBLIGATION.search(left) or SPEC_DIRECTIVE.match(left) or _SPEC_QUANTITY.search(left)):
            continue
        if right and right[0].isalpha() and (SPEC_OBLIGATION.search(right) or SPEC_DIRECTIVE.match(right)):
            parts.append(left)
            start = separator.end()
    return [*parts, line[start:]]


def spec_clause_view(doc: ParsedDocument) -> ParsedDocument:
    """Keep independent instructions on separate lines, cited in their native text."""
    quote_map = dict(doc.quote_map)
    pages = []
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        lines = []
        changed = False
        for raw in page.text.splitlines():
            line = raw.strip()
            parts = _split_spec_line(line)
            if len(parts) == 1:
                lines.append(raw)
                continue
            if line in quote_map:
                native_parts = _split_spec_line(quote_map[line])
                if len(native_parts) != len(parts):
                    lines.append(raw)
                    continue
                quote_map.update(zip(parts, native_parts))
            lines.extend(parts)
            changed = True
        pages.append(page.model_copy(update={"text": "\n".join(lines), "raw_text": page.raw_text or page.text})
                     if changed else page)
    if all(page is original for page, original in zip(pages, doc.pages)):
        return doc
    return doc.model_copy(update={"pages": pages, "quote_map": quote_map})


def _lines(doc: ParsedDocument) -> Iterable[tuple[int, str]]:
    editorial = False
    after_divider = False
    for p in doc.pages:
        if p.status != "ok":
            after_divider = False
            continue
        for raw in p.text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if doc.role == "spec" and _EDITORIAL_DIVIDER.fullmatch(line):
                after_divider = not editorial
                editorial = False
                continue
            if after_divider:
                # Guide specifications explicitly fence drafting instructions
                # for the spec writer. Their examples never set project values.
                editorial = line.upper().startswith("NOTE:")
                after_divider = False
            if not editorial:
                yield p.number, line


# --------------------------------------------------------------------------- field scanners
_KVA_RE = re.compile(rf"({NUM})((?:\s*/\s*(?:{NUM}))*)\s*(kVA|MVA)\b", re.I)
_KVA_LABEL_FIRST = re.compile(rf"\b(kva|mva)\b\)?\s*(?:rating)?\s*[:=]\s*({NUM})", re.I)
_CATALOG_CATEGORY = re.compile(r"^\s*(?:category|catalog(?:ue)? family|product family)\b", re.I)
_KVA_EXCL = re.compile(r"\b(short[- ]circuit|fault|aic|sccr|withstand|no[- ]load|loss(?:es)?|inrush|bil)\b", re.I)
_AUXILIARY_RATING = re.compile(r"\b(?:auxiliary|tertiary)\s+(?:winding|transformer)\b", re.I)
_FORCED = re.compile(r"\b(ONAF|KNAF|OFAF|ODAF|FA|AF|forced|fan[- ]cooled|fans?)\b", re.I)
_SELF = re.compile(r"\b(ONAN|KNAN|OA|AA|self[- ]cooled|natural)\b", re.I)


_EXPLICIT_VA = re.compile(rf"^\s*(?:power|volt[- ]ampere) rating\s*[:=]?\s*({NUM})\s*VA\s*$", re.I)
_COOLING = r"(?:ONAN|ONAF|KNAN|KNAF|OFAF|ODAF|OFWF|OA|FA|AA|AF|self[- ]cooled|natural(?:ly)?[- ]cooled|forced(?:[- ]air)?|fan[- ]cooled)"
_COOLING_TAIL = re.compile(rf"\s*[(\[]?\s*({_COOLING}(?:\s*[/,]\s*{_COOLING})*)\b", re.I)
_COOLING_HEAD = re.compile(rf"\b({_COOLING})\b[\s:=\-–(\[]*(?:rating\s*)?[:=]?\s*$", re.I)


def _base_kva_rating(s: str) -> Optional[tuple[Optional[str], str]]:
    """The self-cooled (ONAN/OA/AA) figure of a rating stated for several cooling classes ('1500 kVA ONAN / 2000 kVA
    ONAF', '1500/2000 kVA ONAN/ONAF'): the base rating is the one a unit is bought on, not the forced-cooled one.
    None when no cooling class is stated, so the first figure is read as before; ('', '') when only forced ratings are."""
    matches = list(_KVA_RE.finditer(s))
    rated: list[tuple[Optional[str], str, str]] = []
    previous_end = 0
    for m in matches:
        figures = [m.group(1), *re.findall(NUM, m.group(2) or "")]
        tail = _COOLING_TAIL.match(s, m.end())
        tokens = re.split(r"\s*[/,]\s*", tail.group(1)) if tail else []
        head = _COOLING_HEAD.search(s[previous_end:m.start()])
        for index, figure in enumerate(figures):
            cooling = tokens[index] if len(tokens) == len(figures) else (tokens[0] if tokens and len(figures) == 1 else None)
            if cooling is None and len(figures) == 1 and head:
                cooling = head.group(1)
            rated.append((cooling, figure, m.group(3)))
        previous_end = tail.end() if tail else m.end()
    if not any(c for c, _, _ in rated):
        return None
    selfs = [(f, u) for c, f, u in rated if c and _SELF.search(c)]
    if selfs:
        return selfs[0]
    return ("", "") if all(c and _FORCED.search(c) for c, _, _ in rated) else None


def scan_rated_kva(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines_with_bil_separated(doc):
        s = clean_line(line)
        if _KVA_EXCL.search(s) or _CATALOG_CATEGORY.search(s):
            continue
        m = _KVA_RE.search(s)
        labelled = None if m else _KVA_LABEL_FIRST.search(s)
        match = m or labelled
        if match and (_AUXILIARY_RATING.search(s, 0, match.start())
                      or _AUXILIARY_RATING.match(s[match.end():].lstrip(" ("))):
            continue  # A component rating is not the main unit rating.
        mv: Optional[float] = None
        if m:
            base = _base_kva_rating(s)
            figure, unit = base if base else (m.group(1), m.group(3))
            first = U.parse_number(figure) if figure else None
            if first is not None:
                mv = U.kva_from(first, unit)
        elif labelled:
            first = U.parse_number(labelled.group(2))
            if first is not None:
                mv = U.kva_from(first, labelled.group(1))
        if mv is None:
            small_rating = _EXPLICIT_VA.fullmatch(s)
            raw_value = U.parse_number(small_rating[1]) if small_rating else None
            if raw_value is None:
                continue
            mv = raw_value / 1000
        if _FORCED.search(s) and not _SELF.search(s):
            continue  # forced-cooled rating is not the base rating
        out.append(Cand(mv, page, line, "kVA", qualifier=_qualifier(line)))
    return out


_VOLT_NUM = rf"({NUM})\s*(?:(?:GrdY|Y|Δ)(?:\s*/\s*{NUM})?)?\s*(kV|V)\b"
_RATIO_RE = re.compile(
    rf"({NUM})\s*(kV|V)?\s*(?:/|-|–|—|to|:)\s*({NUM})\s*[YyΔ]?(?:\s*/\s*{NUM})?\s*(kV|V)\b",
    re.I,
)
_PRI_LABEL = re.compile(r"\b(primary|hv|h\.v\.|high[- ]?voltage|input)\b", re.I)
_SEC_LABEL = re.compile(r"\b(secondary|lv|l\.v\.|low[- ]?voltage|output)\b", re.I)
_VOLT_EXCL = re.compile(r"\b(bil|insulation|withstand|impulse|test|tap|taps)\b", re.I)
_VOLT_RANGE = re.compile(r"\bclass\b|\band\s+below\b|\bup\s+to\b|\bnot\s+exceeding\b|\bnot\s+more\s+than\b|\bgreater\s+than\b|\bless\s+than\b|\bmaximum\b|\bmax\.", re.I)


# "System voltage" can be contextual (e.g. "BIL for the 15 kV system voltage"), not
# a selected winding. Only a label followed by its value can bind it to a side.
_SYSTEM_VOLTAGE = re.compile(r"\bsystem\s+voltage\b", re.I)
_NOMINAL_SYSTEM_VOLTAGE = re.compile(
    rf"^\s*(?:side\s+|winding\s+)?(?:nominal\s+|rated\s+)?system\s+voltage\b"
    rf"\s*(?:\(\s*(?:[kK]?[Vv]|(?:line|phase)[ -]to[ -](?:line|phase|neutral)|L[ -]?[LN])\s*\)\s*)?"
    rf"(?:[:=]\s*|(?:is|shall\s+be|must\s+be)\s+)?{_VOLT_NUM}",
    re.I,
)
_NONSELECTED_SYSTEM_VOLTAGE = re.compile(
    r"\b(?:or|either|selectable|optional|options?|through|range|upwards?)\b"
    r"|\b(?:not\s+(?:selected|configured|installed|offered)|unselected)\b|[\[\]<>≤≥]", re.I,
)
_VOLTAGE_CEILING_CONTEXT = re.compile(
    r"\b(?:min(?:imum)?|max(?:imum)?|at\s+(?:least|most)|not\s+(?:below|above|under|over)|and\s+above)\b",
    re.I,
)


_PAIR_LABEL = re.compile(r"\b(?:hv\s*/\s*lv|h\.?v\.?\s*/\s*l\.?v\.?|primary\s*/\s*secondary|high\s*/\s*low)\b", re.I)
_VOLT_TOKEN = re.compile(_VOLT_NUM, re.I)
_VOLT_CONFIGURATION = re.compile(rf"({NUM})\s*(?:kV|V)?\s*([Xx×/])\s*({NUM})(?:\s*(?:kV|V)\b|\s*$)", re.I)
_VOLT_BAND = re.compile(rf"\b({NUM})\s*(kV|V)?\s*(?:\bto\b|[-–—])\s*({NUM})\s*(kV|V)\b", re.I)


def _volt_tokens(seg: str) -> list[float]:
    out = []
    for m in _VOLT_TOKEN.finditer(seg):
        n = U.parse_number(m.group(1))
        v = U.volts_from(n, m.group(2)) if n is not None else None
        if v is not None and v > 0:
            out.append(v)
    return out


def _ratio_pair(s: str) -> Optional[tuple[float, float]]:
    m = _RATIO_RE.search(s)
    if not m:
        return None
    a, b = U.parse_number(m.group(1)), U.parse_number(m.group(3))
    ua, ub = m.group(2) or m.group(4), m.group(4)
    if a is None or b is None:
        return None
    va, vb = U.volts_from(a, ua), U.volts_from(b, ub)
    if va is None or vb is None or vb <= 0:
        return None
    if m.group(2) is None and abs(va / vb - 1.732) < 0.02:
        return None  # 480/277 V is line-to-line / line-to-neutral, not a voltage ratio
    return (va, vb) if va > vb else None


_LINE_TO_NEUTRAL = re.compile(r"\b(?:line|phase|ph)[- ]?to[- ]?(?:neutral|ground)\b|\bL[- ]?(?:N|G)\b(?![\w-])", re.I)
_LINE_TO_LINE = re.compile(r"\b(?:line|phase|ph)[- ]?to[- ]?(?:line|phase)\b|\bL[- ]?L\b(?![\w-])", re.I)
_WYE_SYSTEM = re.compile(r"\b(?:wye|star)\b|(?-i:\b\d+(?:\.\d+)?\s*(?:kV|V)?\s*Y\b|\bY[- ]?connected\b|\bYn\b)", re.I)


def voltage_basis(text: str) -> Optional[dict[str, Any]]:
    """The reference a stated voltage is measured against: 'LN' (line-to-neutral) or 'LL' (line-to-line), with whether the
    same clause states a wye system. None when the clause states no basis, or states both (then no single basis)."""
    neutral, line = bool(_LINE_TO_NEUTRAL.search(text)), bool(_LINE_TO_LINE.search(text))
    if neutral == line:
        return None
    return {"basis": "LN" if neutral else "LL", "wye": bool(_WYE_SYSTEM.search(text))}


def _has_winding_system_voltage(text: str) -> bool:
    return any(_NOMINAL_SYSTEM_VOLTAGE.match(text[match.end():])
               for label in (_PRI_LABEL, _SEC_LABEL) for match in label.finditer(text))


def _voltage_lines(doc: ParsedDocument) -> Iterable[tuple[int, str]]:
    for page, line in _lines_with_bil_separated(doc):
        # Keep separately labeled nominal, class and BIL clauses independently citeable.
        for clause in rating_clauses(line) if _has_winding_system_voltage(line) else (line,):
            yield page, clause


_WINDING_PAIR = re.compile(
    rf"(?P<hv>{NUM})(?:\s*(?:GrdY|Y)\s*/\s*{NUM})?\s*(?P<hunit>kV|V)?\s*(?:delta)?\s*[-–—/]\s*"
    rf"(?P<lv>{NUM})\s*(?:GrdY|Y)\s*/\s*{NUM}\s*(?P<lunit>kV|V)?\b", re.I,
)

_INPUT_OUTPUT_PAIR = re.compile(
    rf"\binput\s*/\s*output(?:\s+voltages?)?\s*[:|=]?\s*({NUM})\s*(kV|V)?\s*/\s*({NUM})\s*(kV|V)\b", re.I)
_VOLT_LABEL_PAIR = re.compile(r"\b(?:HV\s*/\s*LV|primary\s*/\s*secondary)\s*:", re.I)
_DELTA_PAIR = re.compile(
    rf"({NUM})\s*(kV|V)\s*delta\s*/\s*({NUM})\s*Y\s*/\s*{NUM}\s*(kV|V)\b", re.I,
)


def scan_voltages(doc: ParsedDocument) -> tuple[list[Cand], list[Cand]]:
    pri: list[Cand] = []
    sec: list[Cand] = []
    for page, line in _voltage_lines(doc):
        cleaned = re.sub(r"\([^)]*\b(?:tapping|taps?|tolerance|regulation)\b[^)]*\)", "", clean_line(line))
        # PDF text extraction may place two full sentences on one line. Apply ceiling/class
        # exclusions to the voltage clause, not to an unrelated preceding rating (e.g. kVA).
        clauses = re.split(r"(?<=[.!?])\s+(?=[A-Z])", cleaned)
        for s in clauses:
            if _VOLT_EXCL.search(s) or _VOLT_RANGE.search(s):
                continue  # a range, ceiling or class describes the product line, not this unit
            if not re.search(r"\b(volt|voltage|ratio|primary|secondary|hv|lv|kv|v)\b|\bdelta\b|\d\s*(?:grdy|y)\s*/\s*\d", s.lower()):
                continue
            pair = _WINDING_PAIR.search(s)
            if pair and not (_PRI_LABEL.search(s) or _SEC_LABEL.search(s)):
                hunit, lunit = pair["hunit"], pair["lunit"]
                hv, lv = U.parse_number(pair["hv"]), U.parse_number(pair["lv"])
                if hv is not None and lv is not None:
                    if not hunit and not lunit and hv >= 100 and lv >= 100 and (
                            re.match(r"^voltage\s*:", s, re.I) or re.search(r"\b(?:delta|Δ)\b", s, re.I)
                            or (hv >= 1000 and hv > lv)):
                        hunit = lunit = "V"  # "13800 delta - 480Y/277": bare figures on a winding pair are volts
                    high = U.volts_from(hv, hunit or lunit) if hunit or lunit else None
                    low = U.volts_from(lv, lunit or hunit) if hunit or lunit else None
                    if high and low and high > low:
                        pri.append(Cand(high, page, line, "V"))
                        sec.append(Cand(low, page, line, "V"))
                        continue
            has_system_voltage = bool(_SYSTEM_VOLTAGE.search(s))
            if has_system_voltage and not _has_winding_system_voltage(s):
                continue
            if _PAIR_LABEL.search(s) and not has_system_voltage:
                explicit = _DELTA_PAIR.search(s) if _VOLT_LABEL_PAIR.search(s) else None
                pr = ((U.volts_from(U.parse_number(explicit[1]), explicit[2]),
                       U.volts_from(U.parse_number(explicit[3]), explicit[4])) if explicit else _ratio_pair(s))
                if pr:
                    pri.append(Cand(pr[0], page, line, "V"))
                    sec.append(Cand(pr[1], page, line, "V"))
                continue
            io_pair = _INPUT_OUTPUT_PAIR.search(s)
            if io_pair:  # "Input / output | 480 V / 480 V": the first figure is the input side, the second the output side
                unit_a, unit_b = io_pair[2] or io_pair[4], io_pair[4] or io_pair[2]
                va = U.volts_from(U.parse_number(io_pair[1]), unit_a) if unit_a and U.parse_number(io_pair[1]) is not None else None
                vb = U.volts_from(U.parse_number(io_pair[3]), unit_b) if unit_b and U.parse_number(io_pair[3]) is not None else None
                if va and vb:
                    pri.append(Cand(va, page, line, "V"))
                    sec.append(Cand(vb, page, line, "V"))
                    continue
            labels = sorted([(m.start(), m.end(), "p") for m in _PRI_LABEL.finditer(s)] + [(m.start(), m.end(), "s") for m in _SEC_LABEL.finditer(s)])
            if labels:
                segs = [s[: labels[0][0]]]
                for i, (_, e, _k) in enumerate(labels):
                    segs.append(s[e: labels[i + 1][0] if i + 1 < len(labels) else len(s)])
                # A wrapped title may start with the trailing label of the previous line:
                # "primary, 208Y/120V secondary". The comma ends the primary phrase.
                trailing_first_label = (
                    len(labels) > 1 and s[labels[0][1]:].lstrip().startswith(",")
                    and any(_volt_tokens(seg) for seg in segs[1:-1])
                )
                before_style = not _volt_tokens(segs[-1]) and (bool(_volt_tokens(segs[0])) or trailing_first_label)
                assigned = False
                for i, (_, _e, kind) in enumerate(labels):
                    seg = segs[i] if before_style else segs[i + 1]
                    toks = _volt_tokens(seg)
                    target = pri if kind == "p" else sec
                    if _SYSTEM_VOLTAGE.search(seg):
                        assigned = True
                        if (not before_style and _NOMINAL_SYSTEM_VOLTAGE.match(seg)
                                and not _NONSELECTED_SYSTEM_VOLTAGE.search(seg)
                                and not _VOLTAGE_CEILING_CONTEXT.search(s)
                                and not _VOLT_BAND.search(seg) and len(toks) == 1
                                and not _VOLT_CONFIGURATION.search(seg)):
                            target.append(Cand(toks[0], page, line, "V", detail=voltage_basis(seg)))
                        continue
                    configuration = _VOLT_CONFIGURATION.search(seg)
                    if configuration:
                        first, second = U.parse_number(configuration[1]), U.parse_number(configuration[3])
                        # A pair of tap/configuration ratings cannot establish a single selected voltage.
                        # A three-phase line/neutral pair has a distinct square-root-of-three relationship.
                        if configuration[2] != "/" or first is None or not second or abs(first / second - 1.732) >= 0.02:
                            assigned = True
                            continue
                    band = _VOLT_BAND.search(seg)
                    if band:
                        assigned = True
                        if doc.role == "spec" and len(toks) == (2 if band[2] else 1):
                            start, end = U.parse_number(band[1]), U.parse_number(band[3])
                            lo = U.volts_from(start, band[2] or band[4]) if start is not None else None
                            hi = U.volts_from(end, band[4]) if end is not None else None
                            if lo is not None and hi is not None and 0 < lo < hi:
                                target.append(Cand(hi, page, line, "V", detail={"range": [lo, hi]}))
                        continue
                    if toks:
                        v = toks[-1] if before_style else toks[0]
                        target.append(Cand(v, page, line, "V", detail=voltage_basis(seg)))
                        assigned = True
                if assigned:
                    continue
            pr = None if has_system_voltage else _ratio_pair(s)
            if pr:
                pri.append(Cand(pr[0], page, line, "V"))
                sec.append(Cand(pr[1], page, line, "V"))
    if doc.role != "spec" and not doc.table_notes:
        for page in doc.pages:
            for label, target in (("primary voltage", pri), ("secondary voltage", sec)):
                value = page.aligned_cells.get(label, "")
                parsed = _volt_tokens(value) if _VOLT_TOKEN.fullmatch(value) else []
                if parsed:
                    quote = f"{label} | {value}"
                    if _evidence(doc, page.number, quote).verified:
                        target.append(Cand(parsed[0], page.number, quote, "V", note="PDF label aligned with value"))
    return pri, sec


_IMP_LABEL = re.compile(r"(%\s*i?z\b|\bz\s*%|\bz\s*\(\s*%\s*\)|\bz(?=\s*[:=])|\bpercent(?:age)?\s+impedance|\bimpedance\b|\bimp\.)", re.I)
_IMP_EXCL = re.compile(r"zero[- ]sequence|\bz0\b|\bx0\b|\br0\b|\bnegative[- ]sequence|impedance\s+toleran|toleran\w*\s+(?:on|of)\s+(?:the\s+)?impedance|of\s+nominal\s+value|impedance\s+values?\s+(?:greater|less)\s+than", re.I)
_TIER1 = re.compile(rf"[^\d\n]{{0,40}}?({NUM})\s*(%|percent|per\s*cent|pu|p\.u\.)", re.I)
_TIER0 = re.compile(rf"[^\d\n]{{0,12}}?\(\s*%\s*\)[\s:=.\-–—]*({NUM})\b", re.I)
_TIER2 = re.compile(rf"[\s:=\-–—.]*({NUM})\b(?!\s*(?:kv|v\b|kva|ohm|Ω|mm|kg))(?!\s*[-–—]\s*\d)", re.I)


_TOL_VALUE = re.compile(r"(?:±|\+/-|\+-|plus or minus)\s*(\d+(?:\.\d+)?)\s*%?", re.I)
_TOL_POINTS = re.compile(r"\s*(?:%\s*)?(?:percent(?:age)?\s+points?|pct\.?\s*points?|points?|pp|absolute)", re.I)


def scan_impedance(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _rating_lines(doc):
        if _IMP_EXCL.search(line):
            continue
        tol_m = _TOL_VALUE.search(line)
        tol = float(tol_m.group(1)) if tol_m else None
        tol_pts = None
        if tol_m and _TOL_POINTS.match(line[tol_m.end():]):
            tol, tol_pts = None, tol  # "+/-0.5 percentage points" is an absolute band, not a share of the value
        s = clean_line(line)
        for lm in _IMP_LABEL.finditer(s):
            rest = s[lm.end():]
            m0 = _TIER0.match(rest)
            if m0:
                n0 = U.parse_number(m0.group(1))
                if n0 is not None and 0 < n0 <= 30:
                    out.append(Cand(n0, page, line, "%", qualifier=_qualifier(line), detail={"tolerance_pct": tol, "tolerance_pts": tol_pts}))
                    break
            m1 = _TIER1.match(rest)
            if m1 and re.match(r"\s*[-–—]\s*\d", rest[m1.end():]):
                continue  # a range such as '5.5 % - 6.0 %' is not a single value
            if m1:
                n = U.parse_number(m1.group(1))
                unit = m1.group(2).lower()
                if n is None or not (0 < n <= 30 or unit in {"pu", "p.u."}):
                    continue
                if unit in {"pu", "p.u."}:
                    out.append(Cand(n * 100.0, page, line, "%", qualifier=_qualifier(line), note="stated in per-unit; converted to %", detail={"tolerance_pct": tol, "tolerance_pts": tol_pts}))
                else:
                    out.append(Cand(n, page, line, "%", qualifier=_qualifier(line), detail={"tolerance_pct": tol, "tolerance_pts": tol_pts}))
                break
            m2 = _TIER2.match(rest)
            if m2:
                n = U.parse_number(m2.group(1))
                if n is None:
                    continue
                if 0 < n < 1:
                    out.append(Cand(n * 100.0, page, line, "%", explicit_unit=False, qualifier=_qualifier(line),
                                    note="no unit stated; value below 1 read as per-unit", detail={"tolerance_pct": tol, "tolerance_pts": tol_pts}))
                    break
                if 1 <= n <= 30:
                    pct_label = "%" in lm.group(0)
                    out.append(Cand(n, page, line, "%", explicit_unit=pct_label, qualifier=_qualifier(line),
                                    note=None if pct_label else "no unit stated; read as percent", detail={"tolerance_pct": tol, "tolerance_pts": tol_pts}))
                    break
    return out


_XD_RE = re.compile(
    r"(sub-?transient\s+reactance|x\s*\"\s*d\b|x\s*d\s*\"|x\s*d\s*'{2}|x\s*'{2}\s*d\b|\bxd\"|\bx\"d)",
    re.I,
)


def scan_xd(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = clean_line(line)
        s = s.replace("''", '"')
        m = _XD_RE.search(s)
        if not m:
            continue
        rest = s[m.end():]
        mm = re.search(rf"[^\d\n]{{0,30}}?({NUM})\s*(%|pu|p\.u\.)?", rest, re.I)
        if not mm:
            continue
        n = U.parse_number(mm.group(1))
        if n is None:
            continue
        unit = (mm.group(2) or "").lower()
        if unit in {"pu", "p.u."} or (not unit and n < 1):
            out.append(Cand(n * 100.0, page, line, "%", explicit_unit=bool(unit), note="per-unit converted to %"))
        else:
            out.append(Cand(n, page, line, "%", explicit_unit=bool(unit)))
    return out


_WIND_LABEL = re.compile(r"(vector\s+group|winding\s+(?:connection|configuration|arrangement)s?|connected|connections?|configuration|phase\s+(?:displacement|relationship)|connection\s+group)", re.I)
_IEC_GROUP = re.compile(r"\b(YNyn\d{0,2}|Ynyn\d{0,2}|YNd\d{0,2}|Ynd\d{0,2}|Dyn\d{0,2}|Dy\d{1,2}|Dd\d{0,2}|Yd\d{0,2}|Yyn\d{0,2}|Yy\d{0,2})\b")
_WORD_FAMILIES = [
    (re.compile(r"\bdelta[\s\-–/]*(?:solidly\s+|resistance\s+)?(?:grounded\s+)?(?:wye|star|y)\b", re.I), "delta-wye"),
    (re.compile(r"\bdelta[\s\-–/]*delta\b", re.I), "delta-delta"),
    (re.compile(r"\b(?:wye|star|y)[\s\-–/]*(?:grounded\s+)?delta\b", re.I), "wye-delta"),
    (re.compile(r"\b(?:wye|star|y)[\s\-–/]*(?:grounded\s+)?(?:wye|star|y)\b", re.I), "wye-wye"),
]


_WIND_SIDES = {
    "primary": re.compile(r"\b(primary|hv|h\.v\.|high[- ]?voltage|input)\b", re.I),
    "secondary": re.compile(r"\b(secondary|lv|l\.v\.|low[- ]?voltage|output)\b", re.I),
}
_CONN_WORD = re.compile(r"\b(delta|wye|star)\b", re.I)


def _side_windings(line: str) -> dict[str, str]:
    """Read clause-scoped phrasings such as 'delta primary, wye secondary' or 'primary: delta, secondary: wye'.

    A connector word belongs to the side named in the same clause, so 'delta primary, wye secondary' cannot
    assign wye to the primary.
    """
    found: dict[str, str] = {}
    for clause in re.split(r"[,;|/]", line):
        conn = _CONN_WORD.search(clause)
        if not conn:
            continue
        sides = [side for side, label in _WIND_SIDES.items() if label.search(clause)]
        if len(sides) == 1:
            found.setdefault(sides[0], conn.group(1).lower())
    return found


def _iec_family(token: str) -> Optional[str]:
    t = token.lower()
    if t.startswith("dd"):
        return "delta-delta"
    if t.startswith("dy"):
        return "delta-wye"
    if re.match(r"yn?d", t):
        return "wye-delta"
    if re.match(r"yn?yn?", t):
        return "wye-wye"
    return None


def scan_winding(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    pri_conn: Optional[tuple[int, str, str]] = None
    sec_conn: Optional[tuple[int, str, str]] = None
    for page, line in _lines(doc):
        m = _WIND_LABEL.search(line)
        rest = line[m.end():] if m else ""
        found = False
        if m:
            g = _IEC_GROUP.search(rest)
            if g:
                fam = _iec_family(g.group(1))
                if fam:
                    out.append(Cand(fam, page, line, None, detail={"raw": g.group(1)}))
                    found = True
            if not found:
                for rx, fam in _WORD_FAMILIES:
                    if rx.search(rest):
                        out.append(Cand(fam, page, line, None, detail={"raw": norm_ws(rest)[:40]}))
                        found = True
                        break
        if found:
            continue
        words = _side_windings(line)
        if words:
            if not pri_conn and words.get("primary"):
                pri_conn = (page, line, words["primary"])
            if not sec_conn and words.get("secondary"):
                sec_conn = (page, line, words["secondary"])
        if not (pri_conn and sec_conn):
            pm = re.search(r"\bprimary\b[^\n]{0,40}?\b(delta|wye|star)\b", line, re.I)
            sm = re.search(r"\bsecondary\b[^\n]{0,40}?\b(delta|wye|star)\b", line, re.I)
            if pm and not pri_conn:
                pri_conn = (page, line, pm.group(1).lower())
            if sm and not sec_conn:
                sec_conn = (page, line, sm.group(1).lower())
    if not out:
        fam_hits: dict[str, tuple[int, str]] = {}
        for page, line in _lines(doc):
            if _VOLT_EXCL.search(line):
                continue
            for rx, fam in _WORD_FAMILIES[:2] + _WORD_FAMILIES[2:]:
                if rx.search(line) and not re.search(r"\b(primary|secondary)\b", line, re.I):
                    fam_hits.setdefault(fam, (page, line))
        iec = re.compile(r"\b(YNyn\d{1,2}|Ynyn\d{1,2}|YNd\d{1,2}|Ynd\d{1,2}|Dyn\d{1,2}|Dy\d{1,2}|Dd\d{1,2}|Yd\d{1,2}|Yyn\d{1,2}|Yy\d{1,2})\b")
        for page, line in _lines(doc):
            g = iec.search(line)
            if g and _iec_family(g.group(1)):
                fam_hits.setdefault(_iec_family(g.group(1)) or "", (page, line))
        if len(fam_hits) == 1:
            fam, (page, line) = next(iter(fam_hits.items()))
            out.append(Cand(fam, page, line, None, detail={"raw": norm_ws(line)[:40]}, note="family read from an explicit connection phrase without a label"))
    if not out and pri_conn and sec_conn:
        norm = {"star": "wye", "wye": "wye", "delta": "delta"}
        fam = f"{norm[pri_conn[2]]}-{norm[sec_conn[2]]}"
        c = Cand(fam, pri_conn[0], pri_conn[1], None, detail={"raw": f"primary {pri_conn[2]}, secondary {sec_conn[2]}"})
        c.extra_quotes.append((sec_conn[0], sec_conn[1]))
        out.append(c)
    return out


_UNIT_RE = r"(mm|cm|m|inches|inch|in|feet|ft|\")"
_ITEM = rf"(?:([LWDH])\s*[=:]?\s*)?({NUM})\s*{_UNIT_RE}?(?:\s*\(([LWDH])\))?"
_TRIPLE = re.compile(rf"{_ITEM}\s*[x×X*]\s*{_ITEM}\s*[x×X*]\s*{_ITEM}(?![\w/])", re.I)
_ORDER = re.compile(r"\b([LWDH])\s*[x×X*]\s*([LWDH])\s*[x×X*]\s*([LWDH])\b")
_ORDER_WORDS = re.compile(r"\b(length|width|depth|height)\s*[x×X*]\s*(length|width|depth|height)\s*[x×X*]\s*(length|width|depth|height)\b", re.I)
_DIM_LABEL = re.compile(r"(dimension|footprint|overall\s+size|\bsize\b|\bL\s*[x×]\s*W|\bW\s*[x×]\s*D)", re.I)
_SINGLE_DIM_LABEL = re.compile(r"^\s*(?:overall\s+)?(?:length|width|depth|height)\b", re.I)
_SINGLE_DIM = re.compile(rf"^\s*(?:overall\s+)?(length|width|depth|height)\b[^\d\n]{{0,25}}?({NUM})\s*{_UNIT_RE}", re.I)
_DIM_HEADER_UNITS = re.compile(rf"\(\s*{_UNIT_RE}\s*\)", re.I)
_DIM_SUFFIX_UNIT = re.compile(rf"^\s*\(\s*{_UNIT_RE}\s*\)", re.I)
_LABELLED_DIM_ITEM = re.compile(rf"(?<![A-Za-z])([LWDH])\s*[=:]?\s*({NUM})(?:\s*{_UNIT_RE})?(?![\w/])", re.I)
_DIM_GROUPED_NUMBER = re.compile(
    rf"(?<![\d.,])\d{{1,3}}(?:(?:[ \u00a0\u202f]+|['’]|[.,][ \u00a0\u202f]+)\d{{3}})+"
    rf"(?:[.,]\d+)?(?![\d.,])(?=\s*(?:{_UNIT_RE}(?![\w/])|[x×X*]|[LWDH]\s|$))",
    re.I,
)
_DIM_COMPOUND_LENGTH = re.compile(
    rf"""{NUM}\s*(?:f(?:oo|ee)t\b|ft\b|['′])\s*(?:and\s+)?{NUM}\s*(?:inch(?:es)?\b|in\b|["″])""",
    re.I,
)
_DIM_NEGATIVE_LENGTH = re.compile(
    rf"(?<![\w.])[-−]\s*\d+(?:[.,]\d+)?(?![\d.,])(?=\s*(?:{_UNIT_RE}(?![\w/])|[x×X*]|[LWDH]\s|$))",
    re.I,
)
_DIM_KEY = {"l": "length", "w": "width", "d": "length", "h": "height", "length": "length", "width": "width", "depth": "length", "height": "height"}


def _convert_dimension_axes(
    items: list[tuple[str, str | None]], prefix: str, suffix: str,
) -> list[float] | None:
    """Convert explicit axis units; only fill omitted units from a clear shared default."""
    explicit = [U.length_to_mm(1, unit) if unit else None for _, unit in items]
    if any(unit is not None and factor is None for (_, unit), factor in zip(items, explicit, strict=True)):
        return None
    if None in explicit:
        headers = _DIM_HEADER_UNITS.findall(prefix)
        suffix_unit = _DIM_SUFFIX_UNIT.match(suffix)
        if suffix_unit is not None:
            headers.append(suffix_unit[1])
        defaults = {U.length_to_mm(1, unit) for unit in headers}
        if not defaults and explicit[-1] is not None:
            # A trailing unit describes the whole group only if no other
            # printed per-axis unit contradicts that convention.
            defaults = {factor for factor in explicit if factor is not None}
        if len(defaults) != 1 or None in defaults:
            return None
        (default,) = defaults
    else:
        default = None
    mm_values = []
    for (text, _), factor in zip(items, explicit, strict=True):
        number = U.parse_number(text)
        use = factor if factor is not None else default
        if number is None or use is None:
            return None
        mm = number * use
        if not math.isfinite(mm) or mm <= 0:
            return None
        mm_values.append(mm)
    return mm_values


def _unresolved_dimensions(page: int, line: str, reason: str) -> Cand:
    return Cand(None, page, line, "mm", kind="unresolved_dimension", note=reason)


_ALIGNED_DIM_VALUE = re.compile(rf"({NUM})\s*{_UNIT_RE}", re.I)


def _aligned_product_dimensions(doc: ParsedDocument, offered_model: Optional[str]) -> list[Cand]:
    """Read an intact, same-page native PDF axes strip with independent citations."""
    if doc.kind != "pdf" or doc.role == "spec" or doc.table_notes:
        return []
    _, identities = scan_identity(doc)
    models = {str(identity.value).casefold() for identity in identities}
    if len(models) != 1 or (offered_model and offered_model.strip().casefold() not in models):
        return []
    by_page = {identity.page: identity.quote for identity in identities}
    candidates = []
    for page in doc.pages:
        if page.status != "ok" or page.number not in by_page:
            continue
        native = page.raw_text or page.text
        identity_quote = by_page[page.number]
        if not verify_quote(native, identity_quote):
            continue
        values: dict[str, float] = {}
        quotes: list[str] = []
        for label, axis in PRODUCT_DIMENSION_AXES.items():
            cell = page.aligned_cells.get(label, "")
            match = _ALIGNED_DIM_VALUE.fullmatch(cell)
            if not match:
                continue
            amount = U.parse_number(match[1])
            mm = U.length_to_mm(amount, match[2]) if amount is not None else None
            labels = list(re.finditer(rf"(?<![\w/]){re.escape(label)}(?![\w/])", native, re.I))
            if mm is None or not math.isfinite(mm) or mm <= 0 or len(labels) != 1:
                continue
            quote = f"{labels[0].group()} | {cell}"
            if not verify_quote(native, quote) or axis in values:
                break
            values[axis] = mm
            quotes.append(quote)
        else:
            if set(values) == {"length", "width", "height"}:
                candidate = Cand(values, page.number, quotes[0], "mm", detail={"ordered": True})
                candidate.extra_quotes = [(page.number, quote) for quote in [*quotes[1:], identity_quote]]
                candidates.append(candidate)
    return candidates


def scan_dimensions(doc: ParsedDocument, offered_model: Optional[str] = None) -> list[Cand]:
    out: list[Cand] = []
    singles: dict[int, dict[str, tuple[float, str]]] = {}
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        labelled = bool(_DIM_LABEL.search(s))
        single_label = bool(_SINGLE_DIM_LABEL.match(s))
        m = _TRIPLE.search(s)
        if labelled or single_label or m:
            if re.search(r"\b(door|opening|corridor|elevator|room|clearance)\b", s, re.I):
                continue
            if (labelled or single_label) and (_DIM_GROUPED_NUMBER.search(s) or _DIM_COMPOUND_LENGTH.search(s)):
                out.append(_unresolved_dimensions(
                    page, line, "Dimension number grouping or compound length units require confirmation.",
                ))
                continue
            if (labelled or single_label) and _DIM_NEGATIVE_LENGTH.search(s):
                out.append(_unresolved_dimensions(
                    page, line, "A dimension is negative; confirm a positive length and unit for each axis.",
                ))
                continue
            if m and labelled:
                g = m.groups()
                items = [(g[0], g[1], g[2], g[3]), (g[4], g[5], g[6], g[7]), (g[8], g[9], g[10], g[11])]
                vals = _convert_dimension_axes([(it[1], it[2]) for it in items], s[:m.start()], s[m.end():])
                if vals is None:
                    out.append(_unresolved_dimensions(
                        page, line, "Dimension units or values are ambiguous; confirm a positive length and unit for each axis.",
                    ))
                    continue
                letters = [(it[0] or it[3] or "").lower() for it in items]
                keys = None
                if all(letters) and len({_DIM_KEY[x] for x in letters}) == 3:
                    keys = [_DIM_KEY[x] for x in letters]
                else:
                    om = _ORDER.search(s)
                    if om:
                        keys = [_DIM_KEY[x.lower()] for x in om.groups()]
                    else:
                        ow = _ORDER_WORDS.search(s)
                        if ow:
                            keys = [_DIM_KEY[x.lower()] for x in ow.groups()]
                if keys and len(set(keys)) == 3:
                    out.append(Cand(dict(zip(keys, vals)), page, line, "mm", detail={"ordered": True}))
                else:
                    out.append(Cand({"unordered": sorted(vals)}, page, line, "mm", detail={"ordered": False}))
                continue
        if labelled and not m:
            items = list(_LABELLED_DIM_ITEM.finditer(s))
            keys = [_DIM_KEY[item[1].lower()] for item in items]
            if len(items) == 3 and set(keys) == {"length", "width", "height"}:
                vals = _convert_dimension_axes(
                    [(it[2], it[3]) for it in items], s[:items[0].start()], s[items[-1].end():],
                )
                if vals is None:
                    out.append(_unresolved_dimensions(
                        page, line, "Dimension units or values are ambiguous; confirm a positive length and unit for each axis.",
                    ))
                else:
                    out.append(Cand(dict(zip(keys, vals)), page, line, "mm", detail={"ordered": True}))
                continue
        sm = _SINGLE_DIM.match(s)
        if sm:
            n = U.parse_number(sm[2])
            mm = U.length_to_mm(n, sm[3]) if n is not None else None
            if mm is not None and math.isfinite(mm) and mm > 0:
                key = _DIM_KEY[sm[1].lower()]
                singles.setdefault(page, {}).setdefault(key, (mm, line))
    if not out:
        for page, d in singles.items():
            if {"length", "width", "height"} <= set(d):
                lines = [d[k][1] for k in ("length", "width", "height")]
                c = Cand({k: d[k][0] for k in ("length", "width", "height")}, page, lines[0], "mm", detail={"ordered": True})
                c.extra_quotes = [(page, x) for x in lines[1:]]
                out.append(c)
    out.extend(_aligned_product_dimensions(doc, offered_model))
    return out


_W_RE = re.compile(rf"({NUM})\s*(kgs?|tonnes?|metric tons?|short tons?|us tons?|long tons?|t|lbs?\.?|pounds|kips?)(?![/\w²])", re.I)
_W_AMBIG = re.compile(rf"({NUM})\s*(tons?)\b", re.I)
_HEAVIEST = re.compile(r"\b(heaviest|largest|maximum|max\.?)\b", re.I)
_SECTION_WORDS = re.compile(r"\b(section|piece|split|segment|lift|lifting|shipping group|shipping unit)\b", re.I)
_SHIP_WORDS = re.compile(r"\b(shipping|shipped|ships?|shipment|transport(?:ation|ed)?)\b", re.I)
_COMPONENT_WORDS = re.compile(r"\b(core|coil|tank|radiator|conservator|bushing|skid|assembly|cabinet|enclosure|module|cubicle|vessel|crate|housing)\b", re.I)
_TOTAL_WORDS = re.compile(r"\b(total|net|gross|operating|in[- ]service|complete(?:d)?|installed|filled)\b", re.I)
_UNIT_SUBJECT = re.compile(r"\b(transformer|unit|equipment|assembly|switchgear|lineup)\b", re.I)
_OIL = re.compile(r"\b(oil|coolant|fluid|liquid)\b", re.I)


_BRACKET_W = re.compile(r"\(\s*(kgs?|lbs?|tonnes?|t|kips?)\s*\)", re.I)
_TRAILING_NUM = re.compile(rf"({NUM})\s*$")


def _weight_match(s: str) -> Optional[tuple[float, str, int]]:
    """(value, unit, start) from 'N kg' or from a bare trailing number whose unit is in a '(lb)' header."""
    m = _W_RE.search(s)
    if m:
        n = U.parse_number(m.group(1))
        return (n, m.group(2), m.start()) if n is not None else None
    b = _BRACKET_W.search(s)
    if b and len(re.findall(NUM, s[b.end():])) == 1:  # '(Lb) 225 1500 7500' is a rating list, not a weight
        t = _TRAILING_NUM.search(s)
        if t and t.start() > b.end() - 1:
            n = U.parse_number(t.group(1))
            if n is not None:
                return (n, b.group(1), b.start())
    return None


def scan_weights(doc: ParsedDocument) -> dict[str, list[Cand]]:
    res: dict[str, list[Cand]] = {"heaviest": [], "section": [], "ship_total": [], "total": []}
    ambiguous_notes: list[tuple[int, str]] = []
    lines = list(_lines(doc))
    for i, (page, line) in enumerate(lines):
        s = line.translate(_QUOTE_FIX)
        quote = line
        wm = _weight_match(s)
        if (doc.role == "spec" and i > 0 and lines[i - 1][0] == page
                and re.search(r"\b(?:weigh(?:s|ing)?|weight|mass)\s*$", lines[i - 1][1], re.I)):
            previous = lines[i - 1][1].translate(_QUOTE_FIX)
            combined = previous + " " + s
            combined_wm = _weight_match(combined)
            if combined_wm is not None:
                s, wm = combined, combined_wm
                quote = f"{lines[i - 1][1]} | {line}"
        m = wm
        if not m:
            if _W_AMBIG.search(s) and re.search(r"\b(weight|mass|section|piece|lift|heaviest)\b", s, re.I):
                ambiguous_notes.append((page, line))
            continue
        n, w_unit, w_start = m
        metric_equivalent = re.search(rf"\(\s*({NUM})\s*kg\s*\)", s[w_start:], re.I)
        kg = U.weight_to_kg(n, w_unit)
        if kg is not None and metric_equivalent:
            stated_kg = U.parse_number(metric_equivalent[1])
            if stated_kg is not None and U.same_number(kg, stated_kg, rel=0.005):
                kg = stated_kg
        if kg is None:
            continue
        low = s.lower()
        has_weight_word = re.search(r"\b(weight|weigh(?:s|ing)?|mass|wt\.?)\b", low) is not None
        is_heaviest = bool(_HEAVIEST.search(s)) and bool(_SECTION_WORDS.search(s) or _SHIP_WORDS.search(s) or re.search(r"\b(unit|package|crate)\b", low))
        is_section = bool(_SECTION_WORDS.search(s)) or (bool(_COMPONENT_WORDS.search(s)) and bool(_SHIP_WORDS.search(s)))
        is_total = bool(_TOTAL_WORDS.search(s)) and has_weight_word
        is_ship_total = bool(_SHIP_WORDS.search(s)) and has_weight_word
        if _OIL.search(s) and not (is_section or is_heaviest or is_total):
            continue
        if is_heaviest:
            res["heaviest"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s)))
        elif is_section and (_SHIP_WORDS.search(s) or has_weight_word or re.search(r"\b(section|piece)\s*\w{0,3}\b", low)) and not is_total:
            res["section"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s), detail={"label": norm_ws(s[:w_start]).strip(" :-–—|")}))
        elif is_ship_total and re.search(r"\b(complete|entire|whole|overall)\s+(unit|transformer|assembly|switchgear|lineup|equipment)\b", low):
            res["total"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s), note="shipping weight of the complete unit read as total weight"))
        elif is_total and not is_ship_total:
            res["total"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s)))
        elif is_ship_total:
            res["ship_total"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s)))
        elif is_total:
            res["total"].append(Cand(kg, page, quote, "kg", qualifier=_qualifier(s)))
        elif ((has_weight_word or (doc.role == "spec" and _UNIT_SUBJECT.search(s)))
              and (_qualifier(s) == "max" or _HEAVIEST.search(s)) and not _COMPONENT_WORDS.search(s)):
            # "Maximum weight", "weight shall not exceed N", "The transformer shall not exceed N kg": a limit on the unit.
            res["total"].append(Cand(kg, page, quote, "kg", explicit_unit=True, qualifier=_qualifier(s) or "max",
                                     note="limit on weight read as total weight"))
        elif has_weight_word and re.match(r"^\s*(?:approx\.?\s*)?(?:unit\s+)?(?:weight|mass)\b", low):
            res["total"].append(Cand(kg, page, quote, "kg", explicit_unit=True,
                                     note="unqualified 'weight' read as total weight"))
    if doc.role != "spec" and not doc.table_notes:
        for page in doc.pages:
            value = page.aligned_cells.get("product weight", "")
            match = _W_RE.fullmatch(value)
            amount = U.parse_number(match[1]) if match else None
            kg = U.weight_to_kg(amount, match[2]) if match and amount is not None else None
            quote = f"Product Weight | {value}"
            if kg is not None and _evidence(doc, page.number, quote).verified:
                res["total"].append(Cand(kg, page.number, quote, "kg", note="PDF label aligned with product weight"))
    res["_ambiguous"] = [Cand(None, p, q, None) for p, q in ambiguous_notes]  # type: ignore[assignment]
    return res


_HEAT_TOTAL = re.compile(r"(total\s+(?:losses|loss|heat)|heat\s+(?:loss|rejection|dissipation)|losses?\s*,?\s*total|\blosses?\b[^\n]{0,40}\btotal\b)", re.I)
_NOLOAD = re.compile(r"\bno[- ]load\s+loss(?:es)?\b", re.I)
_LOADLOSS = re.compile(r"(?<!no[- ])(?<!no)\bload\s+loss(?:es)?\b", re.I)
_P_RE = re.compile(rf"({NUM})\s*(kW|W|MW|BTU/h|BTU/hr|BTUH)\b", re.I)


_BRACKET_P = re.compile(r"\(\s*(kW|W|MW|BTU/h|BTU/hr|BTUH)\s*\)", re.I)


def _power_match(s: str) -> Optional[tuple[float, str]]:
    m = _P_RE.search(s)
    if m:
        n = U.parse_number(m.group(1))
        return (n, m.group(2)) if n is not None else None
    b = _BRACKET_P.search(s)
    if b and len(re.findall(NUM, s[b.end():])) == 1:
        t = _TRAILING_NUM.search(s)
        if t and t.start() > b.end() - 1:
            n = U.parse_number(t.group(1))
            if n is not None:
                return (n, b.group(1))
    return None


def scan_heat(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    nl: Optional[Cand] = None
    ll: Optional[Cand] = None
    for page, line in _lines(doc):
        s = clean_line(line)
        pm = _power_match(s)
        if not pm:
            continue
        kw = U.power_to_kw(pm[0], pm[1])
        if kw is None:
            continue
        if _NOLOAD.search(s) and not _HEAT_TOTAL.search(s):
            nl = nl or Cand(kw, page, line, "kW")
        elif _LOADLOSS.search(s) and not _HEAT_TOTAL.search(s):
            ll = ll or Cand(kw, page, line, "kW")
        elif _HEAT_TOTAL.search(s):
            out.append(Cand(kw, page, line, "kW", qualifier=_qualifier(line)))
    if not out and nl and ll:
        c = Cand(nl.value + ll.value, nl.page, nl.quote, "kW", detail={"sum_of": ["no-load loss", "load loss"]},
                 note="sum of no-load loss and load loss")
        c.extra_quotes.append((ll.page, ll.quote))
        out.append(c)
    return out


_LT_LABEL = re.compile(
    r"(lead\s*time|delivery(?:\s+(?:time|period|readiness))?|ex[- ]works|ship(?:ping)?\s+lead|production\s+time|manufactur(?:e|ing)\s+(?:time|lead)|(?:on[- ]site\s+)?readiness|availab(?:le|ility))",
    re.I,
)
_LT_SKIP = re.compile(r"\b(transit|installation|commissioning|erection|site\s+work)\b", re.I)
_CLAUSE_SPLIT = re.compile(r";|(?<=[a-z0-9])\.\s+(?=[A-Z])")
_LT_VAL = re.compile(rf"({NUM})\s*(?:(?:-|–|—|to)\s*({NUM})\s*)?(weeks?|wks?|wk|days?|months?|mos?)\b", re.I)
_START_ORDER = re.compile(
    r"\b(aro|(?:after|from|upon)\s+receipt\s+of\s+(?:(?:purchase\s+)?order|po)|from\s+(?:po|p\.o\.|purchase\s+order|order)(?:\s+(?:placement|release|receipt))?|after\s+(?:purchase\s+order|po|order)\b|from\s+order\s+release|after\s+order\s+(?:placement|release|confirmation))",
    re.I,
)
_START_APPR = re.compile(
    r"\b(ara|after\s+(?:receipt\s+of\s+)?(?:approved|approval)|from\s+(?:approved|approval)|after\s+(?:drawing|submittal)\s+approval|from\s+(?:drawing|submittal)\s+approval|from\s+approved\s+(?:drawings?|submittals?)|approved\s+(?:drawings?|submittals?)|after\s+release\s+for\s+(?:manufacture|production))",
    re.I,
)


def scan_lead_time(doc: ParsedDocument) -> tuple[list[Cand], list[Cand]]:
    lts: list[Cand] = []
    starts: list[Cand] = []
    lines = list(_lines(doc))
    for idx, (page, line) in enumerate(lines):
        s = line.translate(_QUOTE_FIX)
        if not _LT_LABEL.search(s):
            continue
        clauses = [c for c in _CLAUSE_SPLIT.split(s) if c.strip()]
        for clause in clauses:
            if _LT_SKIP.search(clause):
                continue
            lm = _LT_LABEL.search(clause)
            has_start = bool(_START_ORDER.search(clause) or _START_APPR.search(clause))
            if not lm and not has_start:
                continue
            m = (_LT_VAL.search(clause[lm.end():]) if lm else None) or _LT_VAL.search(clause)
            if not m:
                continue
            lo = U.parse_number(m.group(1))
            hi = U.parse_number(m.group(2)) if m.group(2) else lo
            if lo is None or hi is None:
                continue
            wlo, approx = U.time_to_weeks(lo, m.group(3))
            whi, _ = U.time_to_weeks(hi, m.group(3))
            if wlo is None or whi is None:
                continue
            lo_w, hi_w = min(wlo, whi), max(wlo, whi)
            note = "months converted at 52/12 weeks per month" if approx else None
            quote = line if len(clauses) == 1 else clause.strip()
            lts.append(Cand(hi_w, page, line, "weeks", explicit_unit=not approx, detail={"min": lo_w, "max": hi_w}, note=note, qualifier=_qualifier(line)))
            window = clause
            ctx_line = line
            if len(clauses) == 1 and not (_START_ORDER.search(window) or _START_APPR.search(window)):
                nxt = lines[idx + 1][1] if idx + 1 < len(lines) and lines[idx + 1][0] == page else ""
                if _START_ORDER.search(nxt) or _START_APPR.search(nxt):
                    window, ctx_line = nxt, nxt
            kind = "order" if _START_ORDER.search(window) else "approval" if _START_APPR.search(window) else None
            if kind:
                c = Cand(kind, page, ctx_line, None)
                if ctx_line != line:
                    c.extra_quotes.append((page, line))
                starts.append(c)
            del quote
    return lts, starts


_MAN_RE = re.compile(r"^\s*(?:manufacturer|supplier|vendor(?:\s+name)?|make|maker|offered\s+by|producer|manufactured\s+by)\s*[:=\-–]\s*(.{2,60})$", re.I)
_MODEL_STRONG = re.compile(r"^\s*(?:(?:offered|proposed|quoted|supplied|submitted)\s+)?(?:model(?:\s*(?:no\.?|number|designation))?|catalog(?:ue)?\s*(?:no\.?|number)|part\s*(?:no\.?|number)|product\s*code|type\s*designation)\s*[:#=\-–]\s*([A-Za-z0-9][A-Za-z0-9\-_/\. ]{2,40})$", re.I)
_MODEL_WEAK = re.compile(r"^\s*(?:designation|product|item|our\s+reference|reference)\s*[:#=\-–]\s*([A-Za-z0-9][A-Za-z0-9\-_/\.]{2,40})$", re.I)


def scan_identity(doc: ParsedDocument) -> tuple[list[Cand], list[Cand]]:
    mans: list[Cand] = []
    models: list[Cand] = []
    for page, line in _lines(doc):
        line = line.lstrip("\u2022 ")
        m = _MAN_RE.match(line)
        if m:
            mans.append(Cand(norm_ws(m.group(1)), page, line))
        m = _MODEL_STRONG.match(line)
        if m:
            models.append(Cand(norm_ws(m.group(1)), page, line))
            continue
        m = _MODEL_WEAK.match(line)
        if m and re.search(r"\d", m.group(1)):
            models.append(Cand(norm_ws(m.group(1)), page, line))
    return mans, models


# A count of phases or wires ("480Y/277 V, 3-phase 4-wire") is a configuration, not a second alternative rating.
_LIST_SEP = r"(?:,|/|\band\b|\bor\b)"
_LISTISH = re.compile(
    rf"{NUM}\s*(?:kV|V|kA)?\s*{_LIST_SEP}\s*{NUM}(?!\s*[- ]?\s*(?:phase|ph\b|wire|pole|w\b|Hz\b))"
    # an ampere rating followed by a voltage ("2000 A, 480Y/277 V") is two different quantities, not alternatives
    rf"|{NUM}\s*A\b\s*{_LIST_SEP}\s*{NUM}(?!\s*[- ]?\s*(?:phase|ph\b|wire|pole|w\b|Hz\b))(?!(?:\s*[YΔ]\s*/\s*{NUM})?\s*(?:kV|V)\b)"
    rf"|{NUM}\s*{_LIST_SEP}\s*{NUM}(?!\s*[- ]?\s*(?:phase|ph\b|wire|pole|w\b|Hz\b))", re.I)


_RATED_VOLTAGE_LABEL = re.compile(
    r"\b(?:rated|maximum|max\.?|nominal|system)\s+(?:maximum\s+)?(?:design\s+)?voltage|voltage\s+(?:class|rating)\b",
    re.I,
)
_GUIDE_OPTION_RUN = re.compile(r"\[[^\[\]\n]{1,56}\](?:[ \t]*\[[^\[\]\n]{1,56}\])+")
_GUIDE_VOLTAGE_OPTION = re.compile(r"\d[\d., \u00a0\u202f]*(?P<unit>kV|V)?", re.I)
_GUIDE_EXTERNAL_OPTION = re.compile(r"(?:_{2,}|as (?:indicated|specified|shown|scheduled)(?:\b.*)?|not applicable)", re.I)


def _has_unselected_voltage_options(line: str) -> bool:
    """Identify unissued adjacent voltage choices, never assigning a value."""
    label = _RATED_VOLTAGE_LABEL.search(line)
    if label is None:
        return False
    run = _GUIDE_OPTION_RUN.search(line, pos=label.end())
    if run is None or not re.fullmatch(r"[A-Za-z \t:=,-]{0,72}", line[label.end():run.start()]):
        return False
    options = [option.strip() for option in re.findall(r"\[([^\[\]]+)\]", run.group())]
    numbers = [match for option in options if (match := _GUIDE_VOLTAGE_OPTION.fullmatch(option))]
    shared_unit = re.match(r"\s*(?:kV|V)\b", line[run.end():], re.I)
    has_unit = bool(shared_unit) or any(match["unit"] for match in numbers)
    return has_unit and (
        len(numbers) >= 2 or (bool(numbers) and any(_GUIDE_EXTERNAL_OPTION.fullmatch(option) for option in options))
    )


def scan_rated_voltage(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = clean_line(line)
        wye = re.search(rf"({NUM})\s*(?:Y|WYE|Δ|D|DELTA)\s*/\s*{NUM}\s*(kV|V)\b", s, re.I)
        # "Ratings: Main bus 3200 A minimum, 480Y/277 V, 3-phase 4-wire": a ratings list on an assembly that states its
        # system in wye notation (and no transformer kVA rating) gives the rated voltage without the word "voltage".
        ratings_list = bool(wye and re.match(r"\s*(?:\d+(?:\.\d+)*[.)]?\s*)?(?:ratings?|(?:main\s+)?bus(?:\s+rating)?|system|equipment"
                                                         r"|(?:lineup|assembly|switchboard|switchgear|panelboard|ups|generator(?:\s+set)?)[^:\d]{0,30})\s*:", s, re.I) and not re.search(r"\b[kM]VA\b", s))
        if not (_RATED_VOLTAGE_LABEL.search(s) or ratings_list) or (doc.role == "spec" and _has_unselected_voltage_options(line)):
            continue
        if re.search(r"\b(primary|secondary|hv|lv|bil|impulse|withstand|test|up\s+to|not\s+exceeding)\b", s, re.I) or _LISTISH.search(s):
            continue
        # 480Y/277 V is a 480 V system: the line-to-line value is the rated voltage
        m = wye or (None if ratings_list else re.search(rf"({NUM})\s*(kV|V)\b", s))
        if m:
            n = U.parse_number(m.group(1))
            v = U.volts_from(n, m.group(m.lastindex)) if n is not None else None
            if v:
                out.append(Cand(v / 1000.0, page, line, "kV", qualifier=_qualifier(line)))
    return out


_OTHER_BUS_CURRENT = re.compile(
    r"\b(?:DC|control|ground|earth|neutral|auxiliary)\s+bus(?:es)?\b|"
    r"\bbus\b[^\n]{0,100}\d\s*V\s*D\.?C\b",
    re.I,
)


def scan_currents(doc: ParsedDocument) -> tuple[list[Cand], list[Cand]]:
    cont: list[Cand] = []
    bus: list[Cand] = []
    for page, line in _lines(doc):
        s = clean_line(line)
        if _OTHER_BUS_CURRENT.search(s):
            continue
        if not re.search(r"\b(continuous\s+current|rated\s+current|ampacity|bus(?:\s+(?:rating|current|ampacity))?|main\s+breaker)\b", s, re.I):
            continue
        if _LISTISH.search(s) or re.search(r"\bup\s+to\b|\bnot\s+exceeding\b|\bavailable\b", s, re.I):
            continue
        m = re.search(rf"({NUM})\s*(?:A\b|amps?\b|amperes?\b)", s)
        if not m:
            continue
        n = U.parse_number(m.group(1))
        if n is None:
            continue
        c = Cand(n, page, line, "A", qualifier=_qualifier(line))
        (bus if re.search(r"\bbus\b", s, re.I) else cont).append(c)
    return cont, bus


def scan_short_circuit(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    assemblies: list[Cand] = []
    stated: list[Cand] = []
    for page, line in _lines(doc):
        s = clean_line(line)
        if not re.search(r"\b(short[- ]circuit|interrupting|sccr|aic|fault\s+(?:current|rating)|short[- ]time\s+(?:withstand|current))\b", s, re.I):
            continue
        if re.search(r"\b(peak|crest|momentary|arc\s+flash|incident\s+energy)\b", s, re.I) or _LISTISH.search(s):
            continue
        m = re.search(rf"({NUM})\s*kA(?:IC)?\b", s, re.I)  # "50 kAIC" is an interrupting rating in kA
        if m:
            n = U.parse_number(m.group(1))
            if n is not None:
                candidate = Cand(n, page, line, "kA", qualifier=_qualifier(line))
                out.append(candidate)
                if re.search(r"\b(?:assembly|switchgear|switchboard)\s+(?:SCCR|short[- ]circuit\s+(?:current\s+)?rating)\b", s, re.I):
                    assemblies.append(candidate)
                elif (re.search(r"\b(?:short[- ]circuit\s+(?:current\s+)?rating|SCCR)\b", s, re.I)
                      and not re.search(r"\b(?:interrupting|AIC|breakers?|devices?|fuses?|trip|components?)\b", s, re.I)):
                    stated.append(candidate)
    if assemblies and any(not U.same_number(c.value, a.value, rel=1e-6) for c in stated for a in assemblies):
        # The document gives a labelled short-circuit rating that its own assembly rating contradicts: neither is
        # chosen. Component interrupting ratings (breakers, devices) still never override or conflict with it.
        return [*stated, *assemblies]
    return assemblies or out


BIL_LABEL = re.compile(r"\b(?:BIL|basic\s+impulse(?:\s+(?:insulation|withstand))?(?:\s+(?:level|rating|voltage))?"
                       r"|(?:lightning\s+)?impulse\s+withstand(?:\s+(?:level|rating|voltage))?)\b", re.I)
_IMPULSE_TEST = re.compile(
    rf"\blightning\s+impulse\s+test\s*,?\s*(?P<side>primary|secondary|HV|LV)\s*:\s*"
    rf"full[- ]wave\s+(?P<value>{NUM})\s*kV\s*(?:crest|peak)?\s*[,;]?\s*passed\b", re.I,
)
TAP_LABEL = re.compile(r"\btaps?\b", re.I)
RISE_LABEL = re.compile(
    r"\b(?:(?:avg\.?\s+|average\s+)?winding\s+(?:temperature\s+)?rise|(?:average\s+)?temp(?:erature|\.)?\s+rise|average\s+rise)\b"
    r"|^rise(?=\s*(?::|=|\d))|(?<=\b[CF])\s+(?:average\s+|winding\s+)*rise\b", re.I)
# Dotted table leaders and a question mark used as a digit aren't sentence boundaries.
CLAUSE_SPLIT = re.compile(
    r";|(?<!\bStd\.)(?<!\bRev\.)(?<!\bNo\.)(?<!\bEd\.)(?<!\d\?)(?<=[.!?])(?<![.\s][.!?])\s+", re.I,
)
VOLTAGE_CLAUSE_BREAK = re.compile(
    r"[,\t]\s*(?=(?:(?:minimum|maximum)\s+)?(?:BIL\b|basic\s+impulse\b|impulse\s+withstand\b"
    r"|(?:primary|secondary)\s+(?:(?:nominal|rated)\s+)?(?:system\s+voltage|voltage|BIL)\b"
    r"|(?:rated|system|operating|nominal)\s+voltage\b"
    r"|(?:equipment|insulation|voltage)\s+class\s*[:=]"
    r"|(?:percent\s+)?impedance\b(?!\s+toleran)|(?:winding\s+)?(?:temperature\s+)?rise\b|sound(?:\s+level)?\b|NEMA\s*\d"
    r"|\d[\d.]*\s*(?:deg\s*)?[CF]\s+(?:winding\s+)?rise\b))", re.I)
# An uncertain digit ("1?0 kV") is kept as a candidate so that it can be held for a person to read.
_BIL_VALUE = re.compile(rf"({NUM}|[\d.,]*[?#][\d.,?#]*)\s*kV\b", re.I)
_ADDITIONAL_BIL_VALUE = re.compile(rf"\s*(?:[/–-]|,|\bor\b|\band\b|\bto\b)\s*{NUM}", re.I)
_RATING_CONNECTOR = (
    r"\s*[:=,≥≤|]?\s*(?:\(\s*(?:kV|°?\s*C)\s*\)\s*)?[:=]?\s*"
    r"(?:(?:shall\s+(?:be|not\s+exceed)|must\s+(?:be|not\s+exceed)|of|is|not\s+(?:less|more)\s+than|"
    r"no\s+(?:less|more)\s+than|at\s+(?:least|most)|(?:min|max)(?:imum)?)\b\s*[:=]?\s*)*"
)


def rating_clauses(line: str) -> Iterable[str]:
    for clause in CLAUSE_SPLIT.split(line):
        yield from (part.strip() for part in VOLTAGE_CLAUSE_BREAK.split(clause) if part.strip())


def _rating_lines(doc: ParsedDocument) -> Iterable[tuple[int, str]]:
    for page, line in _lines(doc):
        yield from ((page, clause) for clause in rating_clauses(line))


def _lines_with_bil_separated(doc: ParsedDocument) -> Iterable[tuple[int, str]]:
    for page, line in _lines(doc):
        for clause in rating_clauses(line) if BIL_LABEL.search(line) else (line,):
            yield page, clause


_BIL_SIDE = re.compile(
    r"(?<![\w-])(primary|secondary|h\.?v\.?|l\.?v\.?|high[- ](?:side|voltage)|low[- ](?:side|voltage)|line|neutral)"
    r"(?![\w-])(?!\s*[-–]?\s*to\b)(?:\s+(?:side|winding|terminals?|bushings?|end))?", re.I)
_BIL_SIDE_NAME = {"primary": "primary", "hv": "primary", "high": "primary", "secondary": "secondary", "lv": "secondary",
                  "low": "secondary", "line": "line", "neutral": "neutral"}
_BIL_SIDE_BEFORE = re.compile(r"\s*[:=]?\s*(?:\(\s*)?(?:is\s+|of\s+|at\s+)?")
_BIL_SIDE_AFTER = re.compile(r"\s*(?:\)\s*)?(?:on\s+the\s+|at\s+the\s+|for\s+the\s+|for\s+|on\s+|at\s+|\(\s*)?")
_BIL_PAIR_VALUES = re.compile(rf"({NUM})\s*/\s*({NUM})\s*kV\b", re.I)
_BIL_PAIR_LABEL = re.compile(r"\b(h\.?v\.?|primary|high|line)\s*/\s*(l\.?v\.?|secondary|low|neutral)\b", re.I)


def _bil_side_name(token: str) -> str:
    return _BIL_SIDE_NAME[re.split(r"[\s-]", token.strip().casefold().replace(".", ""))[0]]


def _sided_bil(part: str) -> list[tuple[str, re.Match]]:
    """Bind each BIL figure in a clause to the winding side it names ('95 kV primary, 30 kV secondary'). Empty unless
    every figure is bound to a side and at least two distinct sides are named."""
    values = list(_BIL_VALUE.finditer(part))
    sides = list(_BIL_SIDE.finditer(part))
    if len(values) < 2 or len(sides) < 2:
        return []
    bound = []
    for value in values:
        hit = None
        for side in sides:
            if side.end() <= value.start() and _BIL_SIDE_BEFORE.fullmatch(part[side.end():value.start()]):
                hit = side
        if hit is None:
            for side in sides:
                if value.end() <= side.start() and _BIL_SIDE_AFTER.fullmatch(part[value.end():side.start()]):
                    hit = side
                    break
        if hit is None:
            return []
        bound.append((_bil_side_name(hit[1]), value))
    names = {n for n, _ in bound}
    if len(names) < 2 or (names & {"line", "neutral"} and not {"line", "neutral"} <= names):
        return []
    return bound


def _paired_bil(part: str) -> list[tuple[str, Optional[float]]]:
    """'BIL (HV/LV): 95/30 kV' binds the figures to the sides in the order the label names them."""
    label, pair = _BIL_PAIR_LABEL.search(part), _BIL_PAIR_VALUES.search(part)
    if not label or not pair or label.start() > pair.start():
        return []
    return [(_bil_side_name(label[1]), U.parse_number(pair[1])), (_bil_side_name(label[2]), U.parse_number(pair[2]))]


def _single_bil_side(part: str) -> Optional[str]:
    found = {_bil_side_name(m[1]) for m in _BIL_SIDE.finditer(part)}
    names = found - {"line", "neutral"}
    if len(names) == 1 and not found - names:
        return next(iter(names))
    if len(found) == 1 and (adjoining := re.search(
            rf"\b(line|neutral)\b(?:\s+(?:terminal|bushing)s?)?\s+{BIL_LABEL.pattern}|{BIL_LABEL.pattern}\s*\(\s*(line|neutral)\b", part, re.I)):
        return _bil_side_name(adjoining[1] or adjoining[2])  # 'Neutral BIL: 110 kV', 'BIL (neutral): 110 kV'
    return None


_BIL_WAVESHAPE = re.compile(r"\b\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*(?:µs|μs|us|microseconds?)", re.I)
_BIL_CONTEXT_BEFORE = re.compile(
    r"\b(?:for|at|on|per|with|in|rated|nominal|system|class|tested\s+(?:at|to|on)|applies\s+to)\b(?:\s+(?:the|a|an|rated|nominal|system))*\s*$", re.I)
_BIL_CONTEXT_AFTER = re.compile(r"\s*\)?\s*(?:system|class|nominal|rated\s+voltage)\b", re.I)


def _bil_context_values(part: str, values: list[re.Match], labels: list[re.Match]) -> list[re.Match]:
    """kV figures that only say which system or winding the BIL belongs to ('95 kV for 13.8 kV system voltage'): a
    figure is context when another figure is bound to the label and this one follows 'for/at/on/per...' or '... class'."""
    def adjacent(value: re.Match) -> bool:
        return any(label.end() <= value.start() and re.fullmatch(r"\s*\)?" + _RATING_CONNECTOR, part[label.end():value.start()], re.I)
                   for label in labels)
    core = [v for v in values if adjacent(v)]
    if len(core) != 1:
        return []
    return [v for v in values if v is not core[0] and v.start() > core[0].end()
            and (_BIL_CONTEXT_BEFORE.search(part[core[0].end():v.start()]) or _BIL_CONTEXT_AFTER.match(part[v.end():]))
            and not _BIL_SIDE.match(part[v.end():].lstrip(" ,(")) ]


def scan_bil(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        if doc.role != "spec":
            for test in _IMPULSE_TEST.finditer(line):
                out.append(Cand(U.parse_number(test["value"]), page, line, "kV",
                                detail={"side": _bil_side_name(test["side"]), "impulse_test": True}))
        if not BIL_LABEL.search(line):
            continue
        for part in rating_clauses(line):
            quote = part
            part = _BIL_WAVESHAPE.sub(lambda m: " " * len(m.group(0)), part)
            values = list(_BIL_VALUE.finditer(part))
            labels = list(BIL_LABEL.finditer(part))
            if not values or not labels:
                continue
            context = _bil_context_values(part, values, labels)
            if context:
                for m in sorted(context, key=lambda m: -m.start()):
                    part = part[:m.start()] + " " * (m.end() - m.start()) + part[m.end():]
                values = [v for v in values if v not in context]
            sided = [(n, U.parse_number(v[1])) for n, v in _sided_bil(part)] or _paired_bil(part)
            if sided:
                out.extend(Cand(number, page, quote, "kV", qualifier=_qualifier(quote), detail={"side": name}) for name, number in sided)
                continue
            side = _single_bil_side(part)
            binding_text = part
            for side_match in reversed(list(_BIL_SIDE.finditer(part))):
                binding_text = binding_text[:side_match.start()] + " " * len(side_match.group()) + binding_text[side_match.end():]
            # "BIL (primary): 95 kV": with the side word blanked the parentheses are empty and must not break the binding.
            binding_text = re.sub(r"\(\s*\)", lambda m: " " * len(m.group(0)), binding_text)
            bound = any(
                (label.end() <= value.start()
                 and re.fullmatch(r"\s*\)?" + _RATING_CONNECTOR, binding_text[label.end():value.start()], re.I))
                or (value.end() <= label.start() and re.fullmatch(r"\s*\(?\s*", part[value.end():label.start()]))
                for label in labels for value in values
            )
            single_value = len(values) == 1 and not _ADDITIONAL_BIL_VALUE.match(part[values[0].end():])
            number = U.parse_number(values[0][1]) if bound and single_value and not _LISTISH.search(part) else None
            detail = {"side": side} if side else {}
            readings = {n for value in values if (n := U.parse_number(value[1])) is not None}
            if number is None and len(readings) > 1 and not _has_uncertain_digits(quote):
                detail["distinct_readings"] = True
            out.append(Cand(number, page, quote, "kV", qualifier=_qualifier(quote), detail=detail))
    return out


_TAP_NUMBERS = {word: i for i, word in enumerate(
    ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
)}
_TAP_COUNT = r"(?:\d+|" + "|".join(_TAP_NUMBERS) + r")"
_TAP_STEP = rf"({NUM})\s*(?:%|percent\b|per\s+cent\b)"
_TAP_PREFIX = r"(?:(?:provide|furnish|includes?|with|at least)\s+)?(?:taps?\s*:\s*)?"
_TAP_BOTH = re.compile(
    rf"{_TAP_PREFIX}({_TAP_COUNT})\s+(?:{_TAP_STEP}\s+)?taps?\s+(?:each\s+)?"
    r"(above\s+and\s+below|below\s+and\s+above)(?:\s+nominal)?[.\s]*", re.I)
_TAP_SIDE = rf"({_TAP_COUNT})\s+(?:{_TAP_STEP}\s+)?(?:taps?\s+)?(above|below)"
_TAP_DIRECTION_COUNT = re.compile(_TAP_SIDE, re.I)
_TAP_PAIR = re.compile(rf"{_TAP_PREFIX}{_TAP_SIDE}\s*(?:and|,)\s*{_TAP_SIDE}(?:\s+nominal)?[.\s]*", re.I)
_TAP_SHARED_STEP = re.compile(
    rf"(?P<counts>.*?)\s*(?:at\s+{_TAP_STEP}(?:\s+(?:each|FCBN|FCAN))?|,\s*{_TAP_STEP}\s+each)[.\s]*$", re.I,
)
_SIGNED_TAP_STEPS = re.compile(
    rf"\+\s*(\d+)\s*/\s*[-−–]\s*(\d+)\s+steps?\s+(?:of|at)\s+{_TAP_STEP}[.\s]*", re.I,
)
_TAP_MODE = re.compile(r"\b(de[- ]energized|off[- ](?:load|circuit)|on[- ]load|load[- ]tap[- ]changing)\b", re.I)
_TAP_CONTEXT = re.compile(
    rf"(?:\s+(?:nominal|rated)\s+(?:(?:primary|secondary)\s+)?voltage)?"
    rf"(?:,\s*full\s+(?:kVA\s+)?capacity)?"
    rf"(?:,\s*{_TAP_MODE.pattern})?[.\s]*$", re.I,
)
# "four 2.5 percent taps, two above and two below": a total followed by its split into the two directions.
_TAP_TOTAL_THEN_SPLIT = re.compile(
    rf"^({_TAP_COUNT})\s+{_TAP_STEP}\s+taps?\s*,\s*({_TAP_COUNT})\s+above\s+and\s+({_TAP_COUNT})\s+below\b", re.I)
_NO_TAPS = re.compile(r"(?:no\s+taps?(?:\s+(?:furnished|provided|included|required))?"
                      r"|taps?\s*:\s*(?:none|0))[.\s]*", re.I)
_RATING_LIST_PREFIX = re.compile(r"^(?:[A-Z]\.|\d+(?:\.\d+)+[.)]?|\d+[.)]|\(\d+\)|[-•])\s+")
_RISE_UNIT = r"(?:°\s*|deg(?:rees?)?\.?\s*)?"
_RISE_VALUE = re.compile(
    rf"({NUM})\s*(?:{_RISE_UNIT}[CF]?\s*/\s*({NUM}))?\s*{_RISE_UNIT}([CF])\b", re.I)  # '65 C' or the dual rating '55/65 C'
_RISE_AMBIENT = re.compile(
    rf"[,(]?\s*(?:(?:over|above|at|in|with|based\s+on)\s+)?(?:an?\s+)?(?:(?:max(?:imum)?|average)\s+)?ambient"
    rf"(?:\s+temperature)?(?:\s+of)?\s*[:=]?\s*({NUM})\s*{_RISE_UNIT}C\b\)?"
    rf"|[,(]?\s*(?:(?:over|above|at|in|with)\s+)?(?:an?\s+)?({NUM})\s*{_RISE_UNIT}C\s+(?:max(?:imum)?\s+)?ambient\)?", re.I)
_RISE_TAIL = re.compile(
    r"\s*(?:(?:(?:max(?:imum)?|limit|average|winding|temperature|rise|by\s+resistance|over\s+ambient|above\s+ambient)\b)\s*)*[.\s]*", re.I)
# "..., 220 degrees C insulation system": the insulation class temperature rides beside the rise but is not a rise.
_INSULATION_COMPANION = re.compile(
    rf"\s*[,;(]?\s*(?:and\s+)?(?:an?\s+)?(?:class\s+)?{NUM}\s*{_RISE_UNIT}[CF]\s*(?:class\s+)?insulation(?:\s+(?:system|class|rating))?\)?", re.I)
_OTHER_RISE_BASIS = re.compile(r"\b(?:enclosure|cabinet|surface|(?:top[- ]?)?oil|core|tank|coolant|ambient|hot[- ]?spot)\b", re.I)


_TAP_NUMBER_WORD = re.compile(r"\b(?:" + "|".join(_TAP_NUMBERS) + r")\b", re.I)
_TAP_NOMINAL_VOLTS = re.compile(rf"\s*\(\s*(?:nominal\s+)?{NUM}\s*k?V(?:\s+nominal)?\s*\)[.\s]*$", re.I)
_TAP_POSITION = re.compile(rf"([+\-−–]?)\s*({NUM})\s*%")
_TAP_POSITION_LIST = re.compile(rf"(?:[+\-−–]?\s*{NUM}\s*%\s*(?:,|/|;|\band\b)?\s*)+[.\s]*")
_TAP_EXCLUDED_POSITION = re.compile(
    rf"no\s+[+\-−–]?\s*{NUM}\s*%\s*(?:tap\s+)?(?:position|tap|step)s?\b[.\s]*", re.I)


def _is_heading(clause: str) -> bool:
    """A title or section heading names a topic but states no requirement: no figure, no number word, no
    label:value or 'no taps' statement and no obligation wording. Only requirement clauses count as evidence."""
    return not (re.search(r"\d|[:=]", clause) or _TAP_NUMBER_WORD.search(clause) or SPEC_OBLIGATION.search(clause)
                or SPEC_DIRECTIVE.match(clause) or _NO_TAPS.search(clause))


def _tap_positions(text: str) -> Optional[dict]:
    """A list of tap positions as percentages of nominal ('+5%, +2.5%, 0%, -2.5%'). Every non-zero position must carry
    its sign, otherwise above/below cannot be told apart and nothing is read."""
    if not _TAP_POSITION_LIST.fullmatch(text.strip()):
        return None
    above: list[float] = []
    below: list[float] = []
    for sign, number in _TAP_POSITION.findall(text):
        amount = U.parse_number(number)
        if amount is None:
            return None
        if amount == 0:
            continue
        if not sign:
            return None
        (above if sign == "+" else below).append(amount)
    if not above and not below:
        return None
    value: dict[str, Any] = {"above": len(above), "below": len(below)}
    for direction, steps in (("above", above), ("below", below)):
        steps = sorted(steps)
        if steps and all(U.same_number(step, (index + 1) * steps[0], rel=1e-6) for index, step in enumerate(steps)):
            value[f"{direction}_step_pct"] = steps[0]
    return dict(sorted(value.items()))


def scan_transformer_taps(doc: ParsedDocument) -> list[Cand]:
    def count(token: str) -> int:
        return int(token) if token.isdecimal() else _TAP_NUMBERS[token.casefold()]

    out = []
    for page, line in _lines(doc):
        clauses = [raw.strip() for raw in CLAUSE_SPLIT.split(line)]
        for clause in clauses:
            if not TAP_LABEL.search(clause) or _is_heading(clause):
                continue
            s = _TAP_NOMINAL_VOLTS.sub("", _RATING_LIST_PREFIX.sub("", clause))
            label = TAP_LABEL.search(s)
            labelled = re.match(r"\s*[:=]\s*(.*)", s[label.end():]) if label else None
            body = labelled[1] if labelled else None
            if body is None and not (_TAP_DIRECTION_COUNT.search(s)
                                     or _NO_TAPS.fullmatch(s) or SPEC_OBLIGATION.search(s) or _TAP_BOTH.fullmatch(s)):
                continue
            modes = {"on_load" if m[0].lower().startswith(("on", "load")) else "de_energized"
                     for m in _TAP_MODE.finditer(s)}
            mode = next(iter(modes)) if len(modes) == 1 else None
            if body is not None:
                body = _TAP_CONTEXT.sub("", body).strip()
            shared = _TAP_SHARED_STEP.fullmatch(body) if body is not None else None
            if shared:
                body = shared["counts"].strip()
            if body is not None:
                body = re.sub(r"(?<=\d)\s*[x×]\s*(?=" + _TAP_STEP + r"\s+(?:FC[AB]N|above|below)\b)", " ", body, flags=re.I)
                total_split = _TAP_TOTAL_THEN_SPLIT.match(body)
                if total_split and count(total_split[1]) == count(total_split[3]) + count(total_split[4]):
                    body = (f"{total_split[3]} {total_split[2]}% above and {total_split[4]} {total_split[2]}% below"
                            + body[total_split.end():])
                body = re.sub(r"\bFCAN\b", "above", body, flags=re.I)
                body = re.sub(r"\bFCBN\b", "below", body, flags=re.I)
            value = None
            extra: list[tuple[int, str]] = []
            for text in ([s] if body is None else [s, f"taps: {body}"]):
                if _NO_TAPS.fullmatch(text):
                    value = {"above": 0, "below": 0}
                elif both := _TAP_BOTH.fullmatch(text):
                    value = {"above": count(both[1]), "below": count(both[1])}
                    if both[2]:
                        value.update(above_step_pct=U.parse_number(both[2]), below_step_pct=U.parse_number(both[2]))
                elif (pair := _TAP_PAIR.fullmatch(text)) and pair[3].casefold() != pair[6].casefold():
                    value = {pair[3].casefold(): count(pair[1]), pair[6].casefold(): count(pair[4])}
                    for step, direction in ((pair[2], pair[3]), (pair[5], pair[6])):
                        if step:
                            value[f"{direction.casefold()}_step_pct"] = U.parse_number(step)
                    if shared:
                        step = U.parse_number(shared[2] or shared[3])
                        for direction in ("above", "below"):
                            if not re.search(r"\bFC(?:AN|BN)\b", shared[0], re.I) or (
                                    ("fcan" if direction == "above" else "fcbn") in shared[0].casefold()):
                                value.setdefault(f"{direction}_step_pct", step)
                elif body is not None and (signed := _SIGNED_TAP_STEPS.fullmatch(body)):
                    step = U.parse_number(signed[3])
                    value = {"above": int(signed[1]), "below": int(signed[2]),
                             "above_step_pct": step, "below_step_pct": step}
                elif body is not None and (listed := _tap_positions(body)) is not None:
                    value = listed
                    # The supplier's own exclusion ("No -5% position") belongs with the list it qualifies.
                    extra = [(page, other) for other in clauses
                             if other != clause and _TAP_EXCLUDED_POSITION.fullmatch(other)]
                if value is not None:
                    break
            cand = Cand(dict(sorted(value.items())) if value is not None else None, page, clause,
                        qualifier=_qualifier(clause), detail={"mode": mode} if mode else None)
            cand.extra_quotes = extra
            out.append(cand)
    return out


_RISE_CONTEXT = re.compile(
    r"\s*(?:(?:max(?:imum)?|average|winding|rise|temperature)\b\s*)*[,(]?\s*(?:(?:\d[\d.,]*\s*(?:kV|V|kVA|MVA)\b)|(?:at|for|on|with|per|based\s+on|rated|class|unit|transformer|applies\s+to)\b).*",
    re.I)


def _rise_context(rest: str) -> bool:
    """'65 C at rated 1500 kVA' / '65 C for the 13.8 kV unit': the rest names the unit, not another temperature."""
    return bool(_RISE_CONTEXT.fullmatch(rest) and not _RISE_VALUE.search(rest)
                and not _CONDITIONAL_MARKER.search(rest) and not _OPTIONAL_MARKER.search(rest))


def _rise_basis(prefix: str) -> str:
    if re.search(r"hot[- ]?spot", prefix, re.I):
        return "hot_spot"
    if re.search(r"oil", prefix, re.I):
        return "top_oil"
    return "other" if _OTHER_RISE_BASIS.search(prefix) else "average"


def scan_temperature_rise(doc: ParsedDocument) -> list[Cand]:
    """Average winding rise limits and ratings. A dual rating ('55/65 C') is read at its base (first) figure and keeps
    both; an ambient the rise is stated over travels with the value; another basis (hot spot, top oil) is tagged."""
    out = []
    for page, line in _lines(doc):
        for raw in rating_clauses(line):
            clause = raw.strip()
            label = RISE_LABEL.search(clause)
            if not label or _is_heading(clause):
                continue
            detail: dict[str, Any] = {"basis": _rise_basis(clause[:label.start()])}
            prefix, tail = clause[:label.start()], clause[label.end():]
            tail = re.sub(r"^\s*\(\s*(?:avg\.?|average)\s+winding\s*\)\s*", " ", tail, flags=re.I)
            ambient = _RISE_AMBIENT.search(tail) or _RISE_AMBIENT.search(prefix)
            if ambient:
                detail["ambient_c"] = U.parse_number(ambient[1] or ambient[2])
                tail, prefix = _RISE_AMBIENT.sub(" ", tail), _RISE_AMBIENT.sub(" ", prefix)
            match, rest = None, ""
            if label.group(0)[:1].isspace():  # value-first form: '65 C rise over 30 C ambient'
                for m in _RISE_VALUE.finditer(prefix):
                    match = m
                if match and not prefix[match.end():].strip() and not _OTHER_RISE_BASIS.search(prefix[:match.start()]):
                    detail["basis"], rest = _rise_basis(prefix[:match.start()]), tail
                else:
                    match = None
            else:
                match = _RISE_VALUE.search(tail)
                lead = tail[:match.start()] if match else ""
                standard_parenthetical = re.fullmatch(r"\s*per\s+(?:UL|IEEE|IEC|ANSI)\s+[\w.-]+\s*\(\s*", lead, re.I)
                if match and detail["basis"] == "average" and (re.fullmatch(_RATING_CONNECTOR, lead, re.I) or standard_parenthetical):
                    rest = tail[match.end():]
                    if standard_parenthetical and rest.rstrip(". ").endswith(")"):
                        rest = rest.rstrip(". ")[:-1]
                else:
                    match = None
            value = None
            if match:
                rest = _INSULATION_COMPANION.sub(" ", rest)
            if match and (other := re.fullmatch(
                    rf"\s*\(\s*(?:equivalent\s+)?({NUM})\s*{_RISE_UNIT}([CF])\s*(?:rise)?\s*\)\s*\.?\s*",
                    rest, re.I)):
                first, converted = U.parse_number(match[1]), U.parse_number(other[1])
                if (first is not None and converted is not None and match[3].lower() != other[2].lower()
                        and abs(first * (5 / 9 if match[3].lower() == "f" else 9 / 5) - converted) <= 0.5):
                    rest = ""
            if match and (_RISE_TAIL.fullmatch(rest) or _rise_context(rest)):
                first = U.parse_number(match[1])
                second = U.parse_number(match[2]) if match[2] else None
                value = first if second is None or first is None else min(first, second)
                if second is not None:
                    detail["dual"] = [first, second]
                if value is not None and match[3].casefold() == "f":
                    value *= 5 / 9  # A temperature difference has no Fahrenheit offset.
            if match and value is None and (other := _RISE_VALUE.search(rest)):
                if re.fullmatch(r"\s*(?:or|,|and)\s*", rest[:other.start()], re.I) and (
                        (match[1], match[3].lower()) != (other[1], other[3].lower())):
                    detail["distinct_readings"] = True
            out.append(Cand(value, page, clause, "°C", qualifier=_qualifier(clause), detail=detail))
    return out


def _resolve_sided_bil(doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    """One BIL per winding side. A side stated twice with different figures, or a figure with no side beside sided
    ones, cannot be bound and goes to a person."""
    by_side: dict[str, list[Cand]] = {}
    for c in cands:
        by_side.setdefault((c.detail or {}).get("side") or "", []).append(c)
    named = [side for side in by_side if side]
    if len(named) <= 1 and all(U.same_number(cands[0].value, c.value, rel=2e-3) for c in cands):
        resolved = _resolve_numeric("bil_kv", doc, cands)
        if resolved.status == "documented" and named:
            resolved.detail = {**(resolved.detail or {}), "side": named[0]}
        return resolved  # one figure, however many lines restate it
    if "" in by_side or any(not all(U.same_number(g[0].value, c.value, rel=2e-3) for c in g) for g in by_side.values()):
        return FieldValue(field="bil_kv", status="conflicting", unit="kV", evidence=_evidence_for(doc, cands), confidence=0.0,
                          notes=["The BIL figures cannot be bound to one value per winding side; confirm each side."])
    values = {side: group[0].value for side, group in by_side.items()}
    bad = [p.number for p in doc.pages if p.status != "ok"]
    return FieldValue(
        field="bil_kv", status="documented", unit="kV", qualifier=next((c.qualifier for c in cands if c.qualifier), None),
        value=next(iter(values.values())) if len(values) == 1 else values,
        detail={"side": next(iter(values))} if len(values) == 1 else {"sides": sorted(values)},
        evidence=_evidence_for(doc, cands),
        confidence=_confidence(cands, doc, corroborated=len({(c.page, c.quote) for c in cands}) > 1),
        notes=[f"page(s) {bad} could not be read; a contradicting value there would be missed"] if bad else [],
        unreadable_pages=bad,
    )


def _resolve_labelled_rating(field_name: str, doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    if field_name == "temperature_rise_c":
        # A hot-spot or top-oil rise is another quantity: it never stands in for, or conflicts with, the average winding rise.
        average = [c for c in cands if (c.detail or {}).get("basis") == "average"]
        if any(c.value is not None for c in average):
            cands = average
    unresolved = [c for c in cands if c.value is None]
    stated = [c for c in cands if c.value is not None and not (c.detail or {}).get("impulse_test")]
    if field_name == "bil_kv" and stated:
        stated_sides = {(c.detail or {}).get("side") for c in stated}
        cands = [c for c in cands if not (c.detail or {}).get("impulse_test")
                 or None in stated_sides or c.detail["side"] in stated_sides]
    if unresolved or (cands and not stated):
        if doc.role != "spec" and stated:
            resolved = _resolve_labelled_rating(field_name, doc, [c for c in cands if c.value is not None])
            if resolved.status == "conflicting" and not (resolved.detail or {}).get("unresolved_basis"):
                return resolved
        note = ("The impulse test states a test voltage. Confirm the nameplate BIL." if not unresolved
                else "Confirm the value and its basis in the cited clause.")
        bad = [p.number for p in doc.pages if p.status != "ok"]
        distinct = any((c.detail or {}).get("distinct_readings") for c in unresolved)
        return FieldValue(field=field_name, status="conflicting", unit=FIELD_UNITS.get(field_name),
                          evidence=_evidence_for(doc, cands), confidence=0.0, unreadable_pages=bad,
                          detail={"unresolved_basis": True} if doc.role != "spec" and not distinct else None,
                          notes=[note])
    if field_name == "bil_kv" and any((c.detail or {}).get("side") for c in cands):
        return _resolve_sided_bil(doc, cands)
    if field_name == "tap_configuration":
        resolved = _resolve_string(field_name, doc, cands)
        if resolved.status == "documented":
            resolved.qualifier = cands[0].qualifier
            modes = {c.detail["mode"] for c in cands if c.detail and "mode" in c.detail}
            if len(modes) > 1:
                return FieldValue(field=field_name, status="conflicting", evidence=resolved.evidence,
                                  confidence=0.0, notes=["The document states different tap operating modes."])
            if modes:
                resolved.detail = {"mode": modes.pop()}
        return resolved
    resolved = _resolve_numeric(field_name, doc, cands)
    if field_name == "temperature_rise_c" and resolved.status == "documented":
        extra = {key: c.detail[key] for c in cands if c.detail for key in ("ambient_c", "dual") if key in c.detail}
        if extra:
            resolved.detail = {**(resolved.detail or {}), **extra}
    return resolved


def scan_nema(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        for m in re.finditer(r"\bNEMA\s*(?:type\s*)?(\d{1,2}[A-Za-z]{0,2})\b", line):
            out.append(Cand(m.group(1).upper(), page, line, None))
    return out


def scan_frequency(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        for m in re.finditer(rf"({NUM})\s*Hz\b", line, re.I):
            n = U.parse_number(m.group(1))
            if n in (50.0, 60.0):
                out.append(Cand(n, page, line, "Hz"))
    return out


# --------------------------------------------------------------------------- constraint scanners
_ELEV = re.compile(r"\b(elevator|lift|hoist)\b", re.I)
_CAP = re.compile(r"\b(capacity|rated|rating|limit|load|max(?:imum)?)\b", re.I)
_FREIGHT = re.compile(r"\b(freight|service|goods|cargo|material)\b", re.I)


def scan_elevator(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if not (_ELEV.search(s) and _CAP.search(s)) or re.search(r"\bcrane\b", s, re.I):
            continue
        m = _W_RE.search(s)
        if not m:
            continue
        n = U.parse_number(m.group(1))
        kg = U.weight_to_kg(n, m.group(2)) if n is not None else None
        if kg is not None:
            out.append(Cand(kg, page, line, "kg", detail={"freight": bool(_FREIGHT.search(s))}))
    freight = [c for c in out if c.detail and c.detail.get("freight")]
    return freight or out


_PRESS_RE = re.compile(rf"({NUM})\s*(kg/m2|kg/m²|kg\s+per\s+(?:square\s+met(?:er|re)|m2|m²)|kPa|kN/m2|kN/m²|psf|lbs?/ft2|lbs?/ft²|lbs?/sq\.? ?ft|lbs?\s+per\s+(?:square\s+foot|sq\.? ?ft))", re.I)


def scan_slab(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if not re.search(r"\b(floor|slab|loading|load)\b", s, re.I):
            continue
        m = _PRESS_RE.search(s)
        if not m:
            continue
        n = U.parse_number(m.group(1))
        v = U.pressure_to_kg_m2(n, m.group(2)) if n is not None else None
        if v is not None:
            out.append(Cand(v, page, line, "kg/m²"))
    return out


_DOOR = re.compile(r"\b(door|doorway|opening|entrance)\b", re.I)
_PAIR = re.compile(rf"({NUM})\s*{_UNIT_RE}?\s*[x×X*]\s*({NUM})\s*{_UNIT_RE}?(?![\w/])")


def scan_door(doc: ParsedDocument) -> tuple[list[Cand], list[Cand]]:
    widths: list[Cand] = []
    heights: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if not _DOOR.search(s):
            continue
        wh = re.search(rf"({NUM})\s*{_UNIT_RE}?\s*(?:wide|w)\b[^\d\n]{{0,12}}?(?:[x×X*]|\bby\b)[^\d\n]{{0,5}}({NUM})\s*{_UNIT_RE}?\s*(?:high|tall|h)\b", s, re.I)
        if wh:
            unit = wh.group(2) or wh.group(4)
            if unit:
                a, b = U.parse_number(wh.group(1)), U.parse_number(wh.group(3))
                wa = U.length_to_mm(a, unit) if a is not None else None
                hb = U.length_to_mm(b, unit) if b is not None else None
                if wa is not None and hb is not None:
                    widths.append(Cand(wa, page, line, "mm"))
                    heights.append(Cand(hb, page, line, "mm"))
                    continue
        pm = _PAIR.search(s)
        if pm and re.search(r"\b(w\s*[x×]\s*h|width\s*[x×]\s*height)\b", s, re.I):
            unit = pm.group(2) or pm.group(4)
            if unit is None:
                um = re.search(r"\b(mm|cm|in|inches|m)\b", s, re.I)
                unit = um.group(1) if um else None
            if unit:
                a, b = U.parse_number(pm.group(1)), U.parse_number(pm.group(3))
                wa = U.length_to_mm(a, unit) if a is not None else None
                hb = U.length_to_mm(b, unit) if b is not None else None
                if wa is not None and hb is not None:
                    widths.append(Cand(wa, page, line, "mm"))
                    heights.append(Cand(hb, page, line, "mm"))
                    continue
        for key, bucket in (("width", widths), ("height", heights)):
            m = re.search(rf"\b(?:clear\s+)?{key}\b[^\d\n]{{0,25}}?({NUM})\s*{_UNIT_RE}", s, re.I)
            if m:
                n = U.parse_number(m.group(1))
                mm = U.length_to_mm(n, m.group(2)) if n is not None else None
                if mm is not None:
                    bucket.append(Cand(mm, page, line, "mm"))
    return widths, heights


def scan_ceiling(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if not re.search(r"\b(ceiling|overhead|headroom|clear\s+height)\b", s, re.I):
            continue
        m = re.search(rf"({NUM})\s*{_UNIT_RE}", s)
        if m:
            n = U.parse_number(m.group(1))
            mm = U.length_to_mm(n, m.group(2)) if n is not None else None
            if mm is not None:
                out.append(Cand(mm, page, line, "mm"))
    return out


def scan_cooling(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = clean_line(line)
        if not re.search(r"\b(cooling|heat\s+(?:removal|rejection|load|gain)|hvac|crah)\b", s, re.I):
            continue
        if not re.search(r"\b(capacity|limit|available|allowable|allowance|rated|max(?:imum)?)\b", s, re.I):
            continue
        m = _P_RE.search(s)
        if m:
            n = U.parse_number(m.group(1))
            kw = U.power_to_kw(n, m.group(2)) if n is not None else None
            if kw is not None:
                out.append(Cand(kw, page, line, "kW"))
    return out


# --------------------------------------------------------------------------- resolution
# --------------------------------------------------------------------------- unit-aware limit quantities
# Single-valued labelled limits (an overall width, a tank volume, a sound level, an efficiency, a run-time).
# Each value is converted to one canonical unit before any comparison, so "225 cm" is never compared with
# "2200 mm" as bare numbers.
QUANTITY_FIELDS = [
    "overall_width_mm", "overall_length_mm", "overall_depth_mm", "overall_height_mm",
    "fuel_tank_l", "sound_level_dba", "efficiency_pct", "thd_pct", "voltage_dip_pct", "autonomy_min", "winding_material",
    "standby_kw", "prime_kw", "continuous_kw", "rated_kw", "system_voltage",
    "doe_efficiency_compliance", "seismic_qualification", "seismic_sds", "seismic_ip", "insulation_level_pct",
]
STRING_QUANTITY_FIELDS = {"winding_material", "system_voltage", "doe_efficiency_compliance", "seismic_qualification"}
AXIS_QUANTITY_FIELDS = {"overall_width_mm", "overall_length_mm", "overall_depth_mm", "overall_height_mm"}
MIN_DEFAULT_QUANTITY_FIELDS = {"fuel_tank_l", "efficiency_pct", "autonomy_min", "standby_kw", "prime_kw", "continuous_kw",
                               "rated_kw", "seismic_sds", "seismic_ip"}  # a capability: unqualified means "at least"
MAX_DEFAULT_QUANTITY_FIELDS = {"sound_level_dba", "thd_pct", "voltage_dip_pct"}  # an emission: unqualified means "at most"

_AXIS_LINE = re.compile(
    rf"^\s*(?:(?:maximum|minimum|max\.?|min\.?)\s+)?(?:(?:overall|unit|package|assembly|enclosure|installed|transformer|equipment|switchgear|cabinet)\s+)*"
    rf"(width|length|depth|height)\b[^\d\n]{{0,30}}?({NUM})\s*(mm|cm|m|inches|inch|in|feet|ft|\"|')(?![\w²³/])",
    re.I,
)
_AXIS_EXCLUDE = re.compile(r"\b(door|doorway|opening|corridor|elevator|room|clearance|tank|cable|bushing|radiator)\b", re.I)
_VOLUME = re.compile(
    rf"({NUM})\s*(US\s+gal(?:lons?)?|imp(?:erial)?\.?\s+gal(?:lons?)?|gal(?:lons?)?|litres?|liters?|L|m3|m³|"
    rf"cubic\s+(?:metres?|meters?))(?![\w²³/])",
    re.I,
)
_FUEL_TANK_LABEL = re.compile(r"\bfuel\b[^\n:]{0,30}\b(?:tank|capacity|storage)\b|\b(?:tank|storage)\b[^\n:]{0,20}\bfuel\b", re.I)
_SOUND_LABEL = re.compile(r"\b(?:sound|noise|acoustic)", re.I)
_DBA = re.compile(rf"({NUM})\s*(dB\s*\(\s*A\s*\)|dBA|dB)(?![\w(])", re.I)
_SOUND_DISTANCE = re.compile(
    rf"(?:\bat\b|@)\s*({NUM})\s*(m|metres?|meters?|ft|feet)\b"
    rf"(?:\s*\(\s*({NUM})\s*(m|metres?|meters?|ft|feet)\s*\))?", re.I,
)
_PCT = re.compile(rf"({NUM})\s*(?:%|percent\b|per\s+cent\b)", re.I)
_INSULATION_LEVEL = re.compile(
    rf"\binsulation\s+level\s*[:=]?\s*(?:of\s+)?(?P<after>{NUM})\s*(?:%|percent\b|per\s+cent\b)"
    rf"|(?P<before>{NUM})\s*(?:%|percent\b|per\s+cent\b)\s+insulation\s+level\b", re.I,
)
_EFF_LABEL = re.compile(r"\befficien", re.I)
_DIP_LABEL = re.compile(r"\bvoltage\s+(?:dip|sag)\b|\b(?:dip|sag)\s+(?:in\s+)?voltage\b", re.I)
_DIP_CONTEXT = re.compile(rf"\b(?:at|@)\s*{NUM}\s*(?:%|percent)\s*(?:load|step)?", re.I)
_THD_LABEL = re.compile(r"\bTHD[iv]?\b|harmonic\s+distortion", re.I)
_RUNTIME_LABEL = re.compile(
    r"\b(?:autonomy|run[- ]?time|backup\s+time|battery\s+(?:life|time)|ride[- ]?through"
    r"|(?:(?:sub-?)?base|day|fuel)\s+tank|fuel\s+(?:supply|capacity))\b", re.I)
_DURATION = re.compile(rf"({NUM})\s*(minutes?|mins?|hours?|hrs?|h|seconds?|secs?)(?![\w])", re.I)
_MATERIAL = re.compile(r"\b(copper|alumin(?:i)?um)\b", re.I)
_NEGATED_PAREN = re.compile(r"\([^)]*\b(?:not|no|n't|without|unavailable|cannot)\b[^)]*\)", re.I)


def _after_label(s: str) -> str:
    """The value part of 'label: value', without percentages quoted for a load condition."""
    body = s.split(":", 1)[1] if ":" in s else s
    return _LOADPCT_RE.sub(" ", body)


def _distance_m(match: Optional[re.Match]) -> Optional[float]:
    if match is None:
        return None
    n = U.parse_number(match[1])
    unit = "ft" if match[2].lower() in {"ft", "feet"} else "m"
    mm = U.length_to_mm(n, unit) if n is not None else None
    if mm is not None and match[3]:
        other = U.parse_number(match[3])
        other_unit = "ft" if match[4].lower() in {"ft", "feet"} else "m"
        converted = U.length_to_mm(other, other_unit) if other is not None else None
        if converted is not None and other_unit != unit:
            # "1 m (3 ft)": a rounded conversion in the parenthesis (within 12%) is the same distance, not a different one.
            if not math.isclose(mm, converted, rel_tol=0.12):
                return None
            if other_unit == "m":
                mm = converted
    return None if mm is None else round(mm / 1000.0, 4)


# --------------------------------------------------------------------------- power, system voltage, DOE and seismic statements
_KW_VALUE = re.compile(rf"({NUM})\s*(kWe?|MWe?)(?![\w/])", re.I)
_KW_CLASSES = (
    ("standby_kw", re.compile(r"\b(?:standby|stand-by|emergency)\b", re.I)),
    ("prime_kw", re.compile(r"\bprime\b", re.I)),
    ("continuous_kw", re.compile(r"\b(?:continuous|base[- ]?load)\b", re.I)),
)
_KW_LABEL = re.compile(r"\b(?:standby|stand-by|prime|continuous|emergency|rating|rated|output|capacity|power|ups)\b", re.I)
_KW_EXCLUDE = re.compile(
    r"\b(?:heat|loss(?:es)?|rejection|dissipat\w*|cooling|radiat\w*|consumption|fuel|load\s*bank|motor|starting|step\s+load|block\s+load|"
    r"cooling|auxiliary|aux\.?|parasitic)\b", re.I,
)
_SYSV = re.compile(
    rf"(?<![\w.])({NUM})\s*(?:(?:Y|WYE|Δ|D|DELTA)\s*)?(?:/\s*({NUM})\s*)?(kV|V|volts?)(?:\s*(?:ac|AC|dc|DC))?(?![\w])", re.I,
)
_SYSV_LABEL = re.compile(r"\b(?:volt(?:age)?|system|service|supply|output|distribution|busway)\b|^product\s*:", re.I)
_SYSV_EXCLUDE = re.compile(
    r"\b(?:primary|secondary|winding|HV|LV|bil|withstand|impulse|control|battery|starting|tap|taps|heater|insulation|test|"
    r"short[- ]circuit|fault|drop|dip|dc|aux(?:iliary)?|ct|pt|coil|trip)\b", re.I,
)
_NEGATION = re.compile(r"\b(?:not|no|non|without|n/a|none|cannot|unavailable|excluded|nor)\b|n/a", re.I)
_SEISMIC_WORD = re.compile(r"\bseismic(?:ally)?\b", re.I)
_SEISMIC_CODE = re.compile(r"\b(?:IBC|ASCE\s*7(?:-\d+)?|OSHPD|IEEE\s*(?:Std\.?\s*)?693)\b", re.I)
_SDS = re.compile(rf"\bS[dD][sS]\b\s*(?:=|:|≥|>=|of)?\s*({NUM})", re.I)
_IP_FACTOR = re.compile(rf"(?:\bIp\b|\bimportance\s+factor(?:\s*\(?Ip\)?)?)\s*(?:=|:|≥|>=|of)?\s*({NUM})")
_DOE_WORD = re.compile(r"\bDOE\b|10\s*CFR\s*(?:part\s*)?431|department\s+of\s+energy", re.I)
_DOE_YEAR = re.compile(r"\b(20[012]\d)\b")


def _voltage_class(match: re.Match) -> Optional[str]:
    ll = U.parse_number(match[1])
    if ll is None or ll <= 0:
        return None
    scale = 1000.0 if match[3].lower() == "kv" else 1.0
    ln = U.parse_number(match[2]) if match[2] else None
    if match[2] and ln is None:
        return None
    text = f"{ll * scale:g}"
    return text if ln is None else f"{text}Y/{ln * scale:g}"


def scan_ratings_and_statements(doc: ParsedDocument) -> dict[str, list[Cand]]:
    out: dict[str, list[Cand]] = {n: [] for n in (
        "standby_kw", "prime_kw", "continuous_kw", "rated_kw", "system_voltage",
        "doe_efficiency_compliance", "seismic_qualification", "seismic_sds", "seismic_ip")}
    for page, line in _lines(doc):
        s = clean_line(line)
        qual = _qualifier(line)
        if _KW_LABEL.search(s) and not _KW_EXCLUDE.search(s):
            previous_end = 0
            for m in _KW_VALUE.finditer(s):
                n = U.parse_number(m[1])
                kw = U.power_to_kw(n, m[2].rstrip("eE")) if n is not None else None
                before, after = s[previous_end:m.start()], s[m.end():m.end() + 14]
                previous_end = m.end()
                if kw is None or kw <= 0:
                    continue
                field_name = "rated_kw"
                for name, pattern in _KW_CLASSES:
                    if pattern.search(before) or pattern.search(after):
                        field_name = name
                        break
                out[field_name].append(Cand(kw, page, line, "kW", qualifier=qual))
        if _SYSV_LABEL.search(s) and not _SYSV_EXCLUDE.search(s):
            classes = []
            for m in _SYSV.finditer(s):
                if re.search(r"dc$", m[0], re.I):
                    continue
                value = _voltage_class(m)
                if value is not None and value not in classes:
                    classes.append(value)
            # Several classes on one line ("13,800 V - 480Y/277 V") are a voltage ratio, not one system voltage; the line stays
            # with the primary/secondary checks, or is held for review when those cannot read it.
            if len(classes) == 1:
                out["system_voltage"].append(Cand(classes[0], page, line, "V"))
        low_has_seismic = bool(_SEISMIC_WORD.search(s))
        if low_has_seismic or (_SEISMIC_CODE.search(s) and re.search(r"\b(?:qualif\w*|certif\w*|complian\w*|comply|complies)\b", s, re.I)):
            negated = bool(_NEGATION.search(_SEISMIC_WORD.sub(" ", s))) and not re.search(r"\b(?:no|not)\s+(?:less|lower|below)\b", s, re.I)
            if not (negated and doc.role == "spec"):
                out["seismic_qualification"].append(Cand("not qualified" if negated else "qualified", page, line))
        if (low_has_seismic or _SEISMIC_CODE.search(s) or _SDS.search(s)) and (m := _SDS.search(s)):
            n = U.parse_number(m[1])
            if n is not None and 0 < n <= 5:
                out["seismic_sds"].append(Cand(n, page, line, "g", qualifier=qual))
        if (low_has_seismic or _SEISMIC_CODE.search(s) or _SDS.search(s)) and (m := _IP_FACTOR.search(s)):
            n = U.parse_number(m[1])
            if n is not None and 0 < n <= 2:
                out["seismic_ip"].append(Cand(n, page, line, None, qualifier=qual))
        if _DOE_WORD.search(s) and re.search(r"\b(?:efficien\w*|compl\w*|meets?|conforms?)\b", s, re.I):
            negated = bool(_NEGATION.search(_DOE_WORD.sub(" ", s)))
            if not (negated and doc.role == "spec"):
                year = _DOE_YEAR.search(s)
                value = "non-compliant" if negated else ("compliant" + (f" (DOE {year[1]})" if year else ""))
                out["doe_efficiency_compliance"].append(Cand(value, page, line))
    return out


def scan_quantities(doc: ParsedDocument) -> dict[str, list[Cand]]:
    out: dict[str, list[Cand]] = {name: [] for name in QUANTITY_FIELDS}
    out.update(scan_ratings_and_statements(doc))
    for page, line in _rating_lines(doc):
        s = line.translate(_QUOTE_FIX)
        qual = _qualifier(s)
        m = _AXIS_LINE.match(s)
        if m and not _AXIS_EXCLUDE.search(s) and not _DIM_COMPOUND_LENGTH.search(s) and not _DIM_GROUPED_NUMBER.search(s):
            n = U.parse_number(m[2])
            mm = U.length_to_mm(n, m[3]) if n is not None else None
            if mm is not None and math.isfinite(mm) and mm > 0:
                out[f"overall_{m[1].lower()}_mm"].append(Cand(mm, page, line, "mm", qualifier=qual))
        if _FUEL_TANK_LABEL.search(s):
            for vm in _VOLUME.finditer(s):
                n = U.parse_number(vm[1])
                litres = U.volume_to_l(n, vm[2].replace(".", "")) if n is not None else None
                if litres is not None and litres > 0:
                    out["fuel_tank_l"].append(Cand(litres, page, line, "L", qualifier=qual))
        if _SOUND_LABEL.search(s) and (dm := _DBA.search(s)):
            n = U.parse_number(dm[1])
            if n is not None:
                basis = "power" if re.search(r"\bpower\b", s, re.I) else ("pressure" if re.search(r"\bpressure\b", s, re.I) else None)
                distance = _SOUND_DISTANCE.search(s)
                distance_m = _distance_m(distance)
                detail = {"basis": basis, "distance_m": distance_m, "weighting": None if dm[2].lower() == "db" else "A"}
                if distance and distance_m is None:
                    detail["indeterminate_distance"] = True
                if not re.search(r"\b(?:not\s+quoted|option\s+available|available\s+as\s+an?\s+option)\b", s, re.I):
                    unit = "dBA" if detail["weighting"] else "dB"
                    out["sound_level_dba"].append(Cand(n, page, line, unit, qualifier=qual, detail=detail))
        for match in _INSULATION_LEVEL.finditer(s):
            n = U.parse_number(match["after"] or match["before"])
            if n is not None and n > 0:
                out["insulation_level_pct"].append(Cand(n, page, line, "%", qualifier=qual))
        body = _after_label(s)
        if _EFF_LABEL.search(s) and (pm := _PCT.search(body)):
            n = U.parse_number(pm[1])
            if n is not None and 0 < n <= 100:
                out["efficiency_pct"].append(Cand(n, page, line, "%", qualifier=qual))
        if _DIP_LABEL.search(s) and (pm := _PCT.search(_DIP_CONTEXT.sub(" ", body))):
            n = U.parse_number(pm[1])
            if n is not None and 0 < n <= 100:
                out["voltage_dip_pct"].append(Cand(n, page, line, "%", qualifier=qual))
        if _THD_LABEL.search(s) and (pm := _PCT.search(body)):
            n = U.parse_number(pm[1])
            if n is not None and 0 <= n <= 100:
                out["thd_pct"].append(Cand(n, page, line, "%", qualifier=qual))
        if _RUNTIME_LABEL.search(s) and (tm := _DURATION.search(body)):
            n = U.parse_number(tm[1])
            minutes = U.time_to_minutes(n, tm[2]) if n is not None else None
            if minutes is not None and minutes > 0:
                out["autonomy_min"].append(Cand(minutes, page, line, "min", qualifier=qual))
        if re.search(r"\bwindings?\b|\bconductor\s+material\b", s, re.I) and not _WIND_LABEL.search(re.sub(r"\bwindings?\b", "", s, flags=re.I)):
            kept = _NEGATED_PAREN.sub(" ", s)
            for material in dict.fromkeys(("aluminum" if x.lower().startswith("alumin") else "copper") for x in _MATERIAL.findall(kept)):
                out["winding_material"].append(Cand(material, page, line))
    return out


_SUPERSEDES = re.compile(
    r"\brev(?:ision)?\.?\s*([A-Z0-9]+)\s+(?:supersedes|replaces)\s+(?:all\s+)?(?:data\s+in\s+)?rev(?:ision)?\.?\s*([A-Z0-9]+)\b|"
    r"\brev(?:ision)?\.?\s*([A-Z0-9]+)\s+is\s+superseded\s+by\s+rev(?:ision)?\.?\s*([A-Z0-9]+)\b",
    re.I,
)


def _supersession_pairs(doc: ParsedDocument) -> dict[tuple[str, str], tuple[int, str]]:
    pairs: dict[tuple[str, str], tuple[int, str]] = {}
    for page, line in _lines(doc):
        for m in _SUPERSEDES.finditer(line):
            newer, older = (m[1], m[2]) if m[1] else (m[4], m[3])
            pairs[(newer.upper(), older.upper())] = (page, line)
    return pairs


_REV_MARK = re.compile(r"\brev(?:ision)?(?:\.\s*|\s+|:\s*)([A-Z]\d?|\d{1,2})\b", re.I)
_LATER_WORDS = re.compile(r"\b(?:revised|now|updated\s+to|changed\s+to|increased\s+to|decreased\s+to|reduced\s+to|supersedes|replaces|latest\s+revision)\b", re.I)
_REVISION_WORD = r"(?:rev(?:ision)?(?:\.\s*|\s+)(?:[A-Z]\d?|\d{1,2})|revised|updated|latest(?:\s+revision)?)"
_LEADING_REVISION = re.compile(
    r"^\s*(?:(?:note|notes|addendum|change|update)\s*[\(\[:]?\s*)?"
    rf"(?:[\(\[]?\s*{_REVISION_WORD}\b\s*[\)\]]?\s*)+"
    r"(?:note|notes|update|change|changes)?\s*[:\-–—]\s*(?=\S)",
    re.I,
)


def revision_marker_view(doc: ParsedDocument) -> ParsedDocument:
    """A line that opens with a revision marker ("Rev B: overall width now 2250 mm") is read as the statement after it.
    The marker stays in the cited native text, where revision resolution finds it."""
    quote_map = dict(doc.quote_map)
    pages = []
    for page in doc.pages:
        if page.status != "ok":
            pages.append(page)
            continue
        lines, changed = [], False
        for raw in page.text.splitlines():
            m = _LEADING_REVISION.match(raw)
            rest = raw[m.end():].strip() if m else ""
            if m and re.search(r"\d", rest) and rest[:1].isalpha():
                quote_map.setdefault(rest, quote_map.get(raw.strip(), raw.strip()))
                lines.append(rest)
                changed = True
            else:
                lines.append(raw)
        pages.append(page.model_copy(update={"text": "\n".join(lines), "raw_text": page.raw_text or page.text}) if changed else page)
    if all(a is b for a, b in zip(pages, doc.pages)):
        return doc
    return doc.model_copy(update={"pages": pages, "quote_map": quote_map})


def _rev_earlier(x: tuple, y: tuple) -> bool:
    """True when candidate x (tag, later_words) is clearly an earlier statement than candidate y."""
    (tx, wx), (ty, wy) = x, y
    if tx and ty:
        if tx.isdigit() != ty.isdigit():
            return False
        # revision letters alone only label columns; the later statement must also read as a change or a revision note
        return wy and ((int(tx) < int(ty)) if tx.isdigit() else (tx < ty))
    return bool(wy and not wx)


def _apply_revisions(fv: FieldValue, doc: ParsedDocument, cands: list[Cand], resolve: Callable[[list[Cand]], FieldValue]) -> FieldValue:
    """One document that states a field twice with different values: the later revision wins when the document says so
    (higher revision letter, or 'revised' / 'now' / 'updated to' / 'supersedes'), and both statements are cited.
    Without a clear ordering the field stays conflicting."""
    if fv.status != "conflicting" or len(cands) < 2:
        return fv
    info = []
    for c in cands:
        native = doc.quote_map.get(c.quote, c.quote)
        m = _REV_MARK.search(native)
        info.append(((m[1].upper() if m else None), bool(_LATER_WORDS.search(native) or _LEADING_REVISION.match(native)), c, native))
    pairs = _supersession_pairs(doc)
    for tag, _later, cand, _native in info:
        others = [i for i in info if i[2].value != cand.value]
        if tag and others and all(o[0] and (tag, o[0]) in pairs for o in others):
            page, line = pairs[(tag, others[0][0])]
            keep = resolve([i[2] for i in info if i[0] == tag])
            if keep.status == "documented":
                keep.evidence = [*keep.evidence, _evidence(doc, page, line)]
                keep.notes = [*keep.notes, f"Revision {tag} states that it supersedes the other revision; its value is used."]
                return keep
    winners = []
    for tag, later, cand, native in info:
        rivals = [i for i in info if i[2].value != cand.value]
        if rivals and all(_rev_earlier((o[0], o[1]), (tag, later)) for o in rivals):
            winners.append((tag, later, cand, native))
    if winners and len({str(w[2].value) for w in winners}) == 1:
        winner_cands = [w[2] for w in winners]
        keep = resolve(winner_cands)
        if keep.status == "documented":
            older = [i for i in info if str(i[2].value) != str(winner_cands[0].value)]
            keep.evidence = [*keep.evidence, *_evidence_for(doc, [i[2] for i in older])]
            keep.notes = [*keep.notes, "The document restates this field; the later revision is used (" + "; ".join(
                f"\"{i[3]}\" superseded by \"{winners[0][3]}\"" for i in older) + ")."]
            return keep
    fv.notes = [*fv.notes, "The document states different values and does not make clear which revision supersedes the other; a human must decide."]
    return fv


def _resolve_quantity(field_name: str, doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    """Resolve a limit quantity; conflicting values are settled only by the document's own revision statements."""
    return (_resolve_string if field_name in STRING_QUANTITY_FIELDS else _resolve_numeric)(field_name, doc, cands)


def _evidence(doc: ParsedDocument, page: int, quote: str) -> Evidence:
    raw = next((p.raw_text or p.text for p in doc.pages if p.number == page), "")
    original = doc.quote_map.get(f"page:{page}:{quote}", doc.quote_map.get(quote, quote))
    if original == quote and not verify_quote(raw, quote):
        prefix = f"page:{page}:"
        parents = {native for key, native in doc.quote_map.items()
                   if key.startswith(prefix) and quote in rating_clauses(key[len(prefix):])}
        if len(parents) == 1:
            original = parents.pop()
    return Evidence(
        document=doc.name,
        role=doc.role,
        revision=doc.effective_revision,
        sha256=doc.sha256,
        page=page,
        quote=original,
        verified=verify_quote(raw, original),
    )


def _evidence_for(doc: ParsedDocument, cands: list[Cand]) -> list[Evidence]:
    seen: set[tuple[int, str]] = set()
    out: list[Evidence] = []
    for c in cands:
        for page, quote in [(c.page, c.quote), *c.extra_quotes]:
            if (page, quote) in seen:
                continue
            seen.add((page, quote))
            out.append(_evidence(doc, page, quote))
    return out


def _confidence(cands: list[Cand], doc: ParsedDocument, corroborated: bool) -> float:
    score = 0.6
    if all(c.explicit_unit for c in cands):
        score += 0.2
    else:
        score -= 0.2
    if corroborated:
        score += 0.1
    if any(c.note and "month" in c.note for c in cands):
        score -= 0.1
    if any(p.status != "ok" for p in doc.pages):
        score -= 0.1
    if any(c.note and "unqualified" in c.note for c in cands):
        score -= 0.15
    return max(0.05, min(0.95, round(score, 2)))


_MENTION = {
    "impedance_pct": re.compile(r"((impedance|%\s*z\b|\bz\s*%)[^\n]*(%|percent|per\s*cent|\bpct\b|\bpu\b)|(%|percent|per\s*cent|\bpct\b|\bpu\b)[^\n]*impedance)", re.I),
    "dimensions_mm": re.compile(r"(dimension|overall\s+size|footprint)", re.I),
    "heaviest_transport_weight_kg": re.compile(r"((shipping|transport|heaviest|lift|section|piece|split).*(weight|mass)|(weight|mass).*(shipping|section|piece|lift|heaviest))", re.I),
    "total_weight_kg": re.compile(r"((total|gross|operating|filled|complete).*(weight|mass)|(weight|mass).*(total|filled|complete))", re.I),
    "heat_loss_kw": re.compile(r"(losses|loss\b|heat\s+(?:loss|rejection|dissipation))", re.I),
    "lead_time_weeks": re.compile(r"((lead\s*time|delivery|ex[- ]works)[^\n]*(week|wk|day|month)|(week|wk|day|month)[^\n]*(lead\s*time|delivery|ex[- ]works))", re.I),
    "rated_kva": re.compile(r"(kva|mva)", re.I),
    "primary_voltage_v": re.compile(r"(primary|\bhv\b|high[- ]voltage)", re.I),
    "secondary_voltage_v": re.compile(r"(secondary|\blv\b|low[- ]voltage)", re.I),
    "elevator_capacity_kg": re.compile(r"(elevator|lift|hoist)", re.I),
    "slab_limit_kg_m2": re.compile(r"((floor|slab).*(load|capacity)|(load|capacity).*(floor|slab))", re.I),
    "door_width_mm": re.compile(r"\bdoor", re.I),
    "door_height_mm": re.compile(r"\bdoor", re.I),
    "ceiling_clearance_mm": re.compile(r"(ceiling|overhead|headroom|clear\s+height)", re.I),
    "cooling_capacity_kw": re.compile(r"(cooling|heat\s+(?:removal|gain)|hvac|crah)", re.I),
    "overall_width_mm": re.compile(r"^\s*(?:(?:overall|transformer|unit|equipment|switchgear)\s+)?width\b", re.I),
    "overall_length_mm": re.compile(r"^\s*(?:(?:overall|transformer|unit|equipment|switchgear)\s+)?length\b", re.I),
    "overall_depth_mm": re.compile(r"^\s*(?:(?:overall|transformer|unit|equipment|switchgear)\s+)?depth\b", re.I),
    "overall_height_mm": re.compile(r"^\s*(?:(?:overall|transformer|unit|equipment|switchgear)\s+)?height\b", re.I),
    "fuel_tank_l": re.compile(r"\bfuel\b", re.I),
    "sound_level_dba": re.compile(r"\b(?:sound|noise|acoustic)", re.I),
    "efficiency_pct": re.compile(r"\befficien", re.I),
    "thd_pct": re.compile(r"\bTHD|harmonic\s+distortion", re.I),
    "autonomy_min": re.compile(r"\b(?:autonomy|run[- ]?time|backup\s+time|ride[- ]?through)\b", re.I),
}


def _mention(doc: ParsedDocument, field_name: str) -> Optional[tuple[int, str]]:
    """A readable line that talks about the field and contains a number, but yielded no parsed value."""
    rx = _MENTION.get(field_name)
    if rx is None:
        return None
    for page, line in _lines(doc):
        if field_name in {"primary_voltage_v", "secondary_voltage_v"} and _VOLT_EXCL.search(line):
            continue
        if field_name == "impedance_pct" and _IMP_EXCL.search(line):
            continue
        s = clean_line(line)
        if rx.search(s) and re.search(r"\d", s):
            return page, line
    return None


def _absent(field_name: str, doc: ParsedDocument, why_note: Optional[str] = None) -> FieldValue:
    bad = [p.number for p in doc.pages if p.status != "ok"]
    notes = [why_note] if why_note else []
    hit = _mention(doc, field_name)
    if hit is not None:
        return FieldValue(
            field=field_name,
            status="could_not_read",
            unit=FIELD_UNITS.get(field_name),
            evidence=[_evidence(doc, hit[0], hit[1])],
            unreadable_pages=bad,
            confidence=0.0,
            notes=notes + ["a line mentions this field but no value could be read from it reliably; confirm by hand"],
        )
    if bad:
        return FieldValue(
            field=field_name,
            status="could_not_read",
            unit=FIELD_UNITS.get(field_name),
            unreadable_pages=bad,
            confidence=0.0,
            notes=notes + [f"not found on readable pages; page(s) {bad} could not be read"],
        )
    return FieldValue(
        field=field_name,
        status="not_stated",
        unit=FIELD_UNITS.get(field_name),
        confidence=0.85,
        notes=notes + ["not found on any readable page"],
    )


def _mention_other(doc: ParsedDocument, field_name: str, used: set[str]) -> Optional[tuple[int, str]]:
    rx = _MENTION.get(field_name)
    if rx is None:
        return None
    lines = _lines_with_bil_separated(doc) if field_name == "rated_kva" else _lines(doc)
    for page, line in lines:
        if line in used:
            continue
        if field_name in {"primary_voltage_v", "secondary_voltage_v"} and _VOLT_EXCL.search(line):
            continue
        if field_name == "impedance_pct" and _IMP_EXCL.search(line):
            continue
        s = clean_line(line)
        if rx.search(s) and re.search(r"\d", s):
            return page, line
    return None


_HARD_LOGISTICS_LIMIT_FIELDS = frozenset({
    "elevator_capacity_kg",
    "slab_limit_kg_m2",
    "door_width_mm",
    "door_height_mm",
    "ceiling_clearance_mm",
    "cooling_capacity_kw",
})


def _resolve_numeric_plain(field_name: str, doc: ParsedDocument, cands: list[Cand], key: Callable[[Cand], Any] = lambda c: c.value) -> FieldValue:
    if not cands:
        return _absent(field_name, doc)
    values = [key(c) for c in cands]
    base = values[0]
    bands = {tuple((c.detail or {}).get("range", [])) for c in cands if isinstance(c.detail, dict) or c.detail is None}
    tolerances = (
        {c.detail["tolerance_pct"] for c in cands if c.detail and c.detail.get("tolerance_pct") is not None}
        if field_name == "impedance_pct" and doc.role == "spec" else set()
    )
    tolerance_conflict = len(tolerances) > 1
    if field_name in _HARD_LOGISTICS_LIMIT_FIELDS:
        # These values are decision boundaries, not nominal ratings. Allow only
        # floating-point conversion roundoff, not a tolerance on the limit.
        values_agree = all(math.isclose(base, v, rel_tol=1e-15, abs_tol=0.0) for v in values)
    else:
        values_agree = all(U.same_number(base, v, rel=2e-3) for v in values)
    agree = len(bands) <= 1 and values_agree
    if not agree or tolerance_conflict:
        return FieldValue(
            field=field_name,
            status="conflicting",
            unit=FIELD_UNITS.get(field_name),
            detail={"candidates": [
                {"value": key(c), "page": c.page, "quote": c.quote, **(c.detail if tolerance_conflict and c.detail else {})}
                for c in cands
            ]},
            evidence=_evidence_for(doc, cands),
            confidence=0.0,
            notes=[
                "the specification states different impedance tolerances; do not select a band without clarification"
                if tolerance_conflict else "the document states different values for this field"
            ],
        )
    notes = sorted({c.note for c in cands if c.note})
    qual = next((c.qualifier for c in cands if c.qualifier), None)
    bad = [p.number for p in doc.pages if p.status != "ok"]
    used = {c.quote for c in cands} | {q for c in cands for _p, q in c.extra_quotes}
    other = _mention_other(doc, field_name, used) if field_name in {"impedance_pct", "rated_kva", "heat_loss_kw"} else None
    if other is not None:
        notes.append(f"another line on p.{other[0]} also mentions this field and could not be parsed: \"{other[1]}\"")
    if bad:
        notes.append(f"page(s) {bad} could not be read; a contradicting value there would be missed")
    tol = next((c.detail.get("tolerance_pct") for c in cands if isinstance(c.detail, dict) and c.detail.get("tolerance_pct") is not None), None)
    rng = next((c.detail.get("range") for c in cands if isinstance(c.detail, dict) and c.detail.get("range")), None)
    detail: Any = None
    cand_detail = next((c.detail for c in cands if isinstance(c.detail, dict) and field_name == "sound_level_dba"), None)
    if cand_detail:
        detail = dict(cand_detail)  # measurement basis and distance travel with the value
    basis = next((c.detail for c in cands if isinstance(c.detail, dict) and c.detail.get("basis")), None)
    if basis is not None and field_name in {"primary_voltage_v", "secondary_voltage_v"}:
        detail = {**(detail or {}), **basis}
    if tol is not None or rng is not None:
        detail = detail or {}
        if tol is not None:
            detail["tolerance_pct"] = tol
        if rng is not None:
            detail["range"] = rng
    pts = next((c.detail["tolerance_pts"] for c in cands if isinstance(c.detail, dict) and c.detail.get("tolerance_pts") is not None), None)
    if pts is not None and field_name == "impedance_pct":
        detail = {**(detail or {}), "tolerance_pts": pts}
    return FieldValue(
        field=field_name,
        status="documented",
        value=base,
        unit=cands[0].unit if field_name == "sound_level_dba" else FIELD_UNITS.get(field_name),
        qualifier=qual,
        detail=detail,
        evidence=_evidence_for(doc, cands),
        confidence=min(_confidence(cands, doc, corroborated=len({(c.page, c.quote) for c in cands}) > 1), 0.5 if other is not None else 1.0),
        notes=notes,
        unreadable_pages=bad,
    )


def _resolve_numeric(field_name: str, doc: ParsedDocument, cands: list[Cand], key: Callable[[Cand], Any] = lambda c: c.value) -> FieldValue:
    fv = _resolve_numeric_plain(field_name, doc, cands, key)
    return _apply_revisions(fv, doc, cands, lambda kept: _resolve_numeric_plain(field_name, doc, kept, key))


def _resolve_string(field_name: str, doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    fv = _resolve_string_plain(field_name, doc, cands)
    return _apply_revisions(fv, doc, cands, lambda kept: _resolve_string_plain(field_name, doc, kept))


def _resolve_string_plain(field_name: str, doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    if not cands:
        return _absent(field_name, doc)
    vals = {str(c.value).lower() for c in cands}
    if len(vals) > 1:
        return FieldValue(
            field=field_name,
            status="conflicting",
            detail={"candidates": [{"value": c.value, "page": c.page, "quote": c.quote} for c in cands]},
            evidence=_evidence_for(doc, cands),
            notes=["the document states different values for this field"],
        )
    return FieldValue(
        field=field_name,
        status="documented",
        value=cands[0].value,
        detail=cands[0].detail,
        evidence=_evidence_for(doc, cands),
        confidence=_confidence(cands, doc, corroborated=len(cands) > 1),
    )


def _dim_values(c: Cand) -> list[float]:
    v = c.value
    return sorted(v["unordered"] if "unordered" in v else list(v.values()))


def _resolve_dims(doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    if not cands:
        return _absent("dimensions_mm", doc)
    unresolved = [candidate for candidate in cands if candidate.kind == "unresolved_dimension"]
    if unresolved:
        return FieldValue(
            field="dimensions_mm", status="conflicting", unit="mm", confidence=0,
            detail={"unresolved_dimension_input": True}, evidence=_evidence_for(doc, cands),
            notes=sorted({candidate.note for candidate in unresolved if candidate.note}),
        )
    first = cands[0]
    for c in cands[1:]:
        first_values, next_values = _dim_values(first), _dim_values(c)
        if "unordered" not in first.value and "unordered" not in c.value:
            first_values = [first.value[k] for k in ("length", "width", "height")]
            next_values = [c.value[k] for k in ("length", "width", "height")]
        if any(not U.same_number(a, b, rel=5e-3) for a, b in zip(first_values, next_values)):
            return FieldValue(
                field="dimensions_mm",
                status="conflicting",
                unit="mm",
                detail={"candidates": [{"value": c2.value, "page": c2.page, "quote": c2.quote} for c2 in cands]},
                evidence=_evidence_for(doc, cands),
                notes=["the document states different overall dimensions"],
            )
    ordered = bool(first.detail and first.detail.get("ordered"))
    return FieldValue(
        field="dimensions_mm",
        status="documented",
        value=first.value,
        unit="mm",
        detail={"ordered": ordered, "sorted_mm": _dim_values(first)},
        qualifier=_qualifier(first.quote),
        evidence=_evidence_for(doc, cands),
        confidence=_confidence(cands, doc, corroborated=len(cands) > 1),
        notes=[] if ordered else ["dimension order (length / width / height) is not labelled"],
    )


def _resolve_weights(doc: ParsedDocument, w: dict[str, list[Cand]]) -> dict[str, FieldValue]:
    out: dict[str, FieldValue] = {}
    ambiguous = w.pop("_ambiguous", [])  # type: ignore[arg-type]
    heaviest, sections = w["heaviest"], w["section"]
    if heaviest or sections:
        allc = heaviest + sections
        mx = max(c.value for c in allc)
        explicit = max((c.value for c in heaviest), default=None)
        if explicit is not None and sections and not U.same_number(explicit, mx, rel=2e-3) and explicit < mx:
            out["heaviest_transport_weight_kg"] = FieldValue(
                field="heaviest_transport_weight_kg",
                status="conflicting",
                unit="kg",
                detail={"candidates": [{"value": c.value, "page": c.page, "quote": c.quote} for c in allc]},
                evidence=_evidence_for(doc, allc),
                notes=["the stated heaviest piece is lighter than a listed section"],
            )
        else:
            out["heaviest_transport_weight_kg"] = FieldValue(
                field="heaviest_transport_weight_kg",
                status="documented",
                value=mx,
                unit="kg",
                qualifier=next((c.qualifier for c in allc if c.qualifier), None),
                detail={
                    "sections": [
                        {"label": (c.detail or {}).get("label"), "kg": c.value, "page": c.page, "quote": c.quote}
                        for c in allc
                    ]
                },
                evidence=_evidence_for(doc, allc),
                confidence=_confidence(allc, doc, corroborated=len(allc) > 1),
                notes=[] if len(allc) == 1 else ["largest of the listed shipping sections"],
                unreadable_pages=[p.number for p in doc.pages if p.status != "ok"],
            )
    else:
        out["heaviest_transport_weight_kg"] = _absent("heaviest_transport_weight_kg", doc)
    out["shipping_total_weight_kg"] = _resolve_numeric("shipping_total_weight_kg", doc, w["ship_total"])
    out["total_weight_kg"] = _resolve_numeric("total_weight_kg", doc, w["total"])
    if ambiguous:
        for f in ("heaviest_transport_weight_kg", "shipping_total_weight_kg", "total_weight_kg"):
            fv = out[f]
            if fv.status in {"not_stated", "could_not_read"} and not fv.unreadable_pages:
                fv.status = "not_stated"
                fv.confidence = 0.85
                fv.notes = ["a weight in 'ton(s)' was found but the unit is ambiguous (short ton vs tonne); request kg or lb"]
                fv.evidence = [_evidence(doc, c.page, c.quote) for c in ambiguous[:2]]
    return out


def _resolve_heat(doc: ParsedDocument, cands: list[Cand]) -> FieldValue:
    return _resolve_numeric("heat_loss_kw", doc, cands)


def _resolve_lead(doc: ParsedDocument, lts: list[Cand], starts: list[Cand]) -> tuple[FieldValue, FieldValue]:
    if not lts:
        return _absent("lead_time_weeks", doc), _absent("lead_time_start", doc)
    fv = _resolve_numeric("lead_time_weeks", doc, lts)
    if fv.status == "documented":
        fv.detail = lts[0].detail
    if not starts:
        sv = FieldValue(
            field="lead_time_start",
            status="not_stated",
            confidence=0.85,
            notes=["the lead time does not say whether it counts from order placement or from approved drawings"],
        )
    else:
        kinds = {c.value for c in starts}
        if len(kinds) > 1:
            sv = FieldValue(
                field="lead_time_start",
                status="conflicting",
                evidence=_evidence_for(doc, starts),
                notes=["the document gives two different start conditions"],
            )
        else:
            sv = FieldValue(
                field="lead_time_start",
                status="documented",
                value=starts[0].value,
                evidence=_evidence_for(doc, starts),
                confidence=0.85,
            )
    return fv, sv


def extract_equipment(doc: ParsedDocument, *, offered_model: Optional[str] = None) -> dict[str, FieldValue]:
    out: dict[str, FieldValue] = {}
    mans, models = scan_identity(doc)
    out["manufacturer"] = _resolve_string("manufacturer", doc, mans)
    out["model"] = _resolve_string("model", doc, models)
    out["rated_kva"] = _resolve_numeric("rated_kva", doc, scan_rated_kva(doc))
    pri, sec = scan_voltages(doc)
    out["primary_voltage_v"] = _resolve_numeric("primary_voltage_v", doc, pri)
    out["secondary_voltage_v"] = _resolve_numeric("secondary_voltage_v", doc, sec)
    out["impedance_pct"] = _resolve_numeric("impedance_pct", doc, scan_impedance(doc))
    out["xd_subtransient_pct"] = _resolve_numeric("xd_subtransient_pct", doc, scan_xd(doc))
    out["winding_config"] = _resolve_string("winding_config", doc, scan_winding(doc))
    out["dimensions_mm"] = _resolve_dims(doc, scan_dimensions(doc, offered_model))
    out.update(_resolve_weights(doc, scan_weights(doc)))
    out["heat_loss_kw"] = _resolve_heat(doc, scan_heat(doc))
    lts, starts = scan_lead_time(doc)
    out["lead_time_weeks"], out["lead_time_start"] = _resolve_lead(doc, lts, starts)
    out["rated_voltage_kv"] = _resolve_numeric("rated_voltage_kv", doc, scan_rated_voltage(doc))
    cont, bus = scan_currents(doc)
    out["continuous_current_a"] = _resolve_numeric("continuous_current_a", doc, cont)
    out["main_bus_a"] = _resolve_numeric("main_bus_a", doc, bus)
    out["short_circuit_ka"] = _resolve_numeric("short_circuit_ka", doc, scan_short_circuit(doc))
    out["bil_kv"] = _resolve_labelled_rating("bil_kv", doc, scan_bil(doc))
    out["tap_configuration"] = _resolve_labelled_rating("tap_configuration", doc, scan_transformer_taps(doc))
    out["temperature_rise_c"] = _resolve_labelled_rating("temperature_rise_c", doc, scan_temperature_rise(doc))
    out["nema_type"] = _resolve_string("nema_type", doc, scan_nema(doc))
    out["frequency_hz"] = _resolve_numeric("frequency_hz", doc, scan_frequency(doc))
    quantities = scan_quantities(doc)
    dims = out["dimensions_mm"]
    full_dims = dims.status == "documented" and isinstance(dims.value, dict) and {"length", "width", "height"} <= set(dims.value)
    for name in QUANTITY_FIELDS:
        if name in AXIS_QUANTITY_FIELDS and full_dims and not (doc.role != "spec" and quantities[name]):
            continue  # the complete L x W x H check already covers these axes
        out[name] = _resolve_quantity(name, doc, quantities[name])
    return out


def scan_handling_load(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if re.search(r"\bgross\b", s, re.I) or not re.search(r"\b(rigging|handling|spreader|dunnage|pallets?|cradle|skid)\b", s, re.I):
            continue
        wm = _weight_match(s)
        if wm:
            kg = U.weight_to_kg(wm[0], wm[1])
            if kg is not None:
                out.append(Cand(kg, page, line, "kg"))
    return out


def scan_gross_lift(doc: ParsedDocument) -> list[Cand]:
    out: list[Cand] = []
    for page, line in _lines(doc):
        s = line.translate(_QUOTE_FIX)
        if not re.search(r"\bgross\b", s, re.I) or not re.search(r"\b(lift|elevator|transport|transported|load)\b", s, re.I):
            continue
        if doc.role == "alternate":
            if not re.match(rf"(?:documented\s+)?gross lift(?: weight)?\s*[:=]?\s*{NUM}\b", s.strip(), re.I):
                continue
            if re.search(r"\b(?:capacity|limit|not to exceed)\b", s, re.I):
                continue
        wm = _weight_match(s)
        if wm:
            kg = U.weight_to_kg(wm[0], wm[1])
            if kg is not None:
                out.append(Cand(kg, page, line, "kg"))
    return out


def extract_constraints(doc: ParsedDocument) -> dict[str, FieldValue]:
    out: dict[str, FieldValue] = {}
    out["elevator_capacity_kg"] = _resolve_numeric("elevator_capacity_kg", doc, scan_elevator(doc))
    out["slab_limit_kg_m2"] = _resolve_numeric("slab_limit_kg_m2", doc, scan_slab(doc))
    widths, heights = scan_door(doc)
    out["door_width_mm"] = _resolve_numeric("door_width_mm", doc, widths)
    out["door_height_mm"] = _resolve_numeric("door_height_mm", doc, heights)
    out["ceiling_clearance_mm"] = _resolve_numeric("ceiling_clearance_mm", doc, scan_ceiling(doc))
    out["cooling_capacity_kw"] = _resolve_numeric("cooling_capacity_kw", doc, scan_cooling(doc))
    out["handling_load_kg"] = _resolve_numeric("handling_load_kg", doc, scan_handling_load(doc))
    out["gross_lift_kg"] = _resolve_numeric("gross_lift_kg", doc, scan_gross_lift(doc))
    return out


def _own_model(doc: ParsedDocument) -> Optional[str]:
    _mans, models = scan_identity(doc)
    values = {str(c.value) for c in models}
    return values.pop() if len(values) == 1 else None


def _flag_ambiguous(view: ParsedDocument, fields: dict[str, FieldValue]) -> None:
    """Fields a withheld multi-model table would have supplied become 'conflicting', never a guess."""
    from .tables import _synthetic

    for amb in sorted(view.ambiguous_rows, key=lambda row: bool(row.get("unbound_continuation"))):
        if continuation_reason := amb.get("unbound_continuation"):
            for name, _, raw, _ in amb["rows"]:
                current = fields[name]
                evidence = _evidence(view, amb["page"], raw)
                # An unresolved continuation for this field can contradict
                # an earlier valid row. Keep both quotes without choosing.
                all_evidence = current.evidence if evidence in current.evidence else [evidence, *current.evidence]
                fields[name] = FieldValue(
                    field=name, status="conflicting", unit=FIELD_UNITS.get(name),
                    evidence=all_evidence, confidence=0.0,
                    notes=list(dict.fromkeys([continuation_reason, *current.notes])),
                )
            continue
        sample_rows = [(label, [value], raw, unit) for label, cells, raw, unit in amb["rows"]
                       if (value := next((cell for cell in cells if cell), None)) is not None]
        lines = [_synthetic(label, cells[0], unit) for label, cells, _raw, unit in sample_rows]
        mini = view.model_copy(update={"pages": [view.pages[0].model_copy(update={"number": amb["page"], "text": "\n".join(lines), "raw_text": None, "status": "ok"})],
                                       "quote_map": {}, "ambiguous_rows": [], "table_notes": []})
        probe = extract_equipment(mini)
        for name, fv in probe.items():
            if fv.status == "documented" and fields.get(name) is not None and fields[name].status == "not_stated":
                raw = next((r[2] for r in sample_rows if name in _row_fields(r, view)), sample_rows[0][2])
                fields[name] = FieldValue(
                    field=name, status="conflicting", unit=FIELD_UNITS.get(name),
                    evidence=[_evidence(view, amb["page"], raw)],
                    detail={"models": amb["models"]}, confidence=0.0,
                    notes=[f"p.{amb['page']}: a table lists models {', '.join(amb['models'])} and the offered model is not identified, so no column was used"],
                )


def _row_fields(row: tuple, view: ParsedDocument) -> set[str]:
    from .tables import _synthetic

    line = _synthetic(row[0], row[1][0], row[3])
    mini = view.model_copy(update={"pages": [view.pages[0].model_copy(update={"text": line, "raw_text": None, "status": "ok"})], "quote_map": {}, "ambiguous_rows": [], "table_notes": []})
    return {n for n, fv in extract_equipment(mini).items() if fv.status == "documented"}


_BLANK_SPEC_RATINGS = (
    (re.compile(r"\b(?:rated kilovolt amperes|rated power|transformer must be rated)\b[^\n]*\[\s*_{2,}\s*\]\s*kva\b", re.I),
     ("rated_kva",)),
    (re.compile(r"\bvoltage ratings?\s*:\s*\[\s*_{2,}\s*\]\s*v\s*[-–]\s*\[\s*_{2,}\s*\]\s*v\b", re.I),
     ("primary_voltage_v", "secondary_voltage_v")),
    (re.compile(r"\bimpedance\b[^\n]*\[\s*_{2,}\s*\](?:\s*(?:%|percent\b)|\s*$)", re.I),
     ("impedance_pct",)),
)


_MAIN_BUS_LABEL = r"(?:(?:main|phase)\s+bus(?:es|\s+bars?)?|bus\s+bars?)"
_BLANK_BUS_AMPS = r"\[\s*_{2,}\s*\]\s*(?:amperes?\b|amps?\b|A\b)"
_BUS_RATING_VERB = r"(?:must\s+be\s+rated|shall\s+be\s+rated|(?:current\s+)?rating\s*[:=]?|ampacity\s*[:=]?)"
_BLANK_BUS_RATING = re.compile(rf"\b{_MAIN_BUS_LABEL}\s*(?:{_BUS_RATING_VERB}\s*|:\s*){_BLANK_BUS_AMPS}", re.I)
_BUS_WRAP = re.compile(rf"\b{_MAIN_BUS_LABEL}\s*:?\s*$", re.I)
_BLANK_BUS_CONTINUATION = re.compile(rf"^\s*{_BUS_RATING_VERB}\s*{_BLANK_BUS_AMPS}", re.I)


_FREQ_UNIT = r"(?:Hz|hertz)"
_FREQ_LABEL = r"(?:system\s+|rated\s+|nominal\s+|operating\s+)?frequency"
_BLANK_FREQ = re.compile(
    rf"^(?:(?:[a-z]|\d+)\.\s+)?{_FREQ_LABEL}\s*[:=]?\s*\[\s*_{{2,}}\s*\]"
    rf"\s*(?:{_FREQ_UNIT}\b)?\s*\.?\s*$",
    re.I,
)
_FREQ_CHOICES = re.compile(
    rf"\[\s*(50|60)\s*{_FREQ_UNIT}\s*\]\s*\[\s*(50|60)\s*{_FREQ_UNIT}\s*\]",
    re.I,
)
_FREQ_SYSTEM_VOLTAGE = re.compile(r"\bsystem\s+voltage\s*[:=]", re.I)
_FREQ_CHOICE_PREFIX = re.compile(rf"^\s*(?:(?:[a-z]|\d+)\.\s+)?{_FREQ_LABEL}\s*[:=]?\s*$", re.I)
_FREQ_SYSTEM_WRAP = re.compile(r"\[\s*(?:un)?grounded\s*\]\s*,?\s*", re.I)


def _unfilled_frequency_evidence(doc: ParsedDocument) -> list[Evidence]:
    """Only explicit system-frequency blanks or bracketed 50/60 selections are a hold."""
    evidence = []
    previous = None
    for page, line in _lines(doc):
        choice = _FREQ_CHOICES.search(line)
        quotes = []
        if _BLANK_FREQ.fullmatch(line.strip()):
            quotes = [line]
        elif choice and choice[1] != choice[2]:
            prefix = line[:choice.start()]
            if _FREQ_CHOICE_PREFIX.search(prefix) or _FREQ_SYSTEM_VOLTAGE.search(prefix):
                quotes = [line]
            elif (previous is not None and previous[0] == page
                  and _FREQ_SYSTEM_VOLTAGE.search(previous[1])
                  and _FREQ_SYSTEM_WRAP.fullmatch(prefix.strip())
                  and _evidence(doc, page, previous[1] + " " + line).verified):
                quotes = [previous[1], line]
        for quote in quotes:
            item = _evidence(doc, page, quote)
            if item.verified and item not in evidence:
                evidence.append(item)
        previous = (page, line)
    return evidence


def _flag_unfilled_spec_ratings(doc: ParsedDocument, fields: dict[str, FieldValue]) -> None:
    """An explicit blank selection outweighs incidental numeric references."""
    if frequency_evidence := _unfilled_frequency_evidence(doc):
        fields["frequency_hz"] = FieldValue(
            field="frequency_hz", status="could_not_read", unit=FIELD_UNITS["frequency_hz"],
            evidence=frequency_evidence, confidence=0, detail={"unfilled_requirement": True},
            notes=["The system frequency is blank or unselected. Request the issued project frequency; "
                   "instrument or auxiliary-power ratings do not fill that selection."],
        )
    voltage_choices = []
    blank_bus = []
    previous = None
    for page, line in _lines(doc):
        if not _OTHER_BUS_CURRENT.search(line):
            if _BLANK_BUS_RATING.search(line):
                blank_bus.append(_evidence(doc, page, line))
            elif (previous is not None and previous[0] == page
                  and not _OTHER_BUS_CURRENT.search(previous[1])
                  and _BUS_WRAP.search(previous[1]) and _BLANK_BUS_CONTINUATION.match(line)
                  and _evidence(doc, page, previous[1] + " " + line).verified):
                blank_bus.extend((_evidence(doc, page, previous[1]), _evidence(doc, page, line)))
        previous = (page, line)
        if _has_unselected_voltage_options(line):
            voltage_choices.append(_evidence(doc, page, line))
        for pattern, names in _BLANK_SPEC_RATINGS:
            if not pattern.search(line):
                continue
            for name in names:
                if (fields[name].detail or {}).get("unfilled_requirement"):
                    continue
                fields[name] = FieldValue(
                    field=name, status="could_not_read", unit=FIELD_UNITS[name],
                    evidence=[_evidence(doc, page, line)], confidence=0,
                    detail={"unfilled_requirement": True},
                    notes=["The guide specification leaves this project rating blank. Request the issued project specification."],
                )
    if blank_bus:
        fields["main_bus_a"] = FieldValue(
            field="main_bus_a", status="could_not_read", unit=FIELD_UNITS["main_bus_a"],
            evidence=blank_bus, confidence=0, detail={"unfilled_requirement": True},
            notes=["The guide leaves main/phase bus current blank. Request the issued bus ampere rating."],
        )
    if voltage_choices:
        fields["rated_voltage_kv"] = FieldValue(
            field="rated_voltage_kv", status="could_not_read", unit=FIELD_UNITS["rated_voltage_kv"],
            evidence=voltage_choices, confidence=0, detail={"unfilled_requirement": True},
            notes=["The guide lists unselected voltage options. Request the issued project rating before evaluating the offer."],
        )


_UNSUPPORTED_ASSERTION = re.compile(
    r"\b(?:not (?:yet )?(?:offered|available|guaranteed|confirmed|supplied)|"
    r"(?:superseded|withdrawn|reference only|illustrative) (?:rating|data|value|option)|"
    r"for (?:reference|illustration) only|prior revision only|"
    r"(?:subject to|pending) (?:(?:final|manufacturer|supplier|engineering|written) ){0,3}"
    r"(?:confirmation|verification)|"
    r"provisional\s*[,;–—-]\s*not (?:a )?final (?:submittal|rating|value|figure))\b",
    re.I,
)


def _hold_qualified_supplier_values(fields: dict[str, FieldValue]) -> None:
    """A matching number in a disclaimed supplier line is no commitment."""
    for name, field in fields.items():
        if field.status != "documented" or name in {"model", "manufacturer"}:
            continue
        if any(not evidence.verified or _UNSUPPORTED_ASSERTION.search(evidence.quote) for evidence in field.evidence):
            fields[name] = FieldValue(
                field=name, status="conflicting", unit=field.unit, evidence=field.evidence,
                notes=[*field.notes, "A source line is conditional, qualified, superseded or could not be verified. Request the confirmed value."],
            )



def _hold_unreviewed_language(fields: dict[str, FieldValue]) -> None:
    """Unit recognition is not proof that the source language asserts the value."""
    from .multilingual import needs_language_review

    for name, field in fields.items():
        if field.status != "documented" or name in {"model", "manufacturer"}:
            continue
        if any(needs_language_review(ev.quote) for ev in field.evidence):
            fields[name] = FieldValue(
                field=name, status="conflicting", unit=field.unit, evidence=field.evidence,
                notes=[*field.notes, "Source language or qualifiers need review before relying on this value."],
            )

_UNCERTAIN_DIGITS = re.compile(
    r"(?<![\w?#])(?=[\d.,?#]*\d)[\d.,]*[?#][\d.,?#]*(?![\w?#])|(?<![\w?#])[\d.,]*\d[\d.,]*[?#]+(?![\w?#])",
)
_ILLEGIBLE_WORD = re.compile(
    r"\b(?:illegible|unreadable|indecipherable|smudged|obscured|faded|cut\s+off|(?:digits?\s+)?(?:not|un)\s*clear|unclear)\b", re.I)


def _has_uncertain_digits(quote: str) -> bool:
    """A figure with a placeholder where a digit should be ('1?0 kV'), or a transcriber's note that a digit could not be
    read, does not establish any value: reading the visible digits alone could silently supply the wrong number."""
    return bool(_UNCERTAIN_DIGITS.search(quote) or (re.search(r"\d", quote) and _ILLEGIBLE_WORD.search(quote)))


def _hold_uncertain_supplier_digits(fields: dict[str, FieldValue]) -> None:
    """A supplier value whose cited source cannot be read with certainty is unreadable (a person must read the original),
    not a value and not a disagreement between values."""
    for name, field in fields.items():
        if field.status not in {"documented", "conflicting"} or name in {"model", "manufacturer"}:
            continue
        if any(_has_uncertain_digits(evidence.quote) for evidence in field.evidence):
            fields[name] = FieldValue(
                field=name, status="could_not_read", unit=field.unit, evidence=field.evidence, confidence=0.0,
                notes=[*field.notes, "A cited figure has an illegible or uncertain digit; read the original document by hand."],
            )


def extract_document(doc: ParsedDocument, offered_model: Optional[str] = None) -> dict[str, FieldValue]:
    from .multilingual import normalize_multilingual_doc

    doc = normalize_multilingual_doc(doc)  # review-held by _hold_unreviewed_language unless a plain label: value line
    if doc.role == "logistics":
        return extract_constraints(doc)
    if doc.role in {"spec", "original", "alternate", "library"}:
        from .tables import apply_model_view, apply_property_tables, apply_unit_columns

        if doc.role == "spec":
            doc = spec_clause_view(doc)
        doc = revision_marker_view(apply_unit_columns(doc))
        view = apply_property_tables(apply_model_view(doc, offered_model or _own_model(doc)))
        fields = extract_equipment(view, offered_model=offered_model)
        if view.role == "alternate" and not view.ambiguous_rows:
            fields["gross_lift_kg"] = _resolve_numeric("gross_lift_kg", view, scan_gross_lift(view))
        col_note = next((n for n in view.table_notes if "read column" in n), None)
        if col_note:
            for fv in fields.values():
                if fv.status == "documented" and any(" | " in e.quote for e in fv.evidence):
                    fv.notes = [*fv.notes, col_note]
        if view.ambiguous_rows:
            _flag_ambiguous(view, fields)
        if view.role == "spec":
            _flag_unfilled_spec_ratings(view, fields)
        elif view.role in {"alternate", "library"}:
            _hold_qualified_supplier_values(fields)
            _hold_uncertain_supplier_digits(fields)
        _hold_unreviewed_language(fields)
        return fields
    return {}


_CONDITIONAL_MARKER = re.compile(
    r"\b(?:if|when|where|unless|whenever|provided\s+that|subject\s+to|in\s+the\s+event(?:\s+that)?|"
    r"if\s+applicable|when\s+specified|where\s+required)\b",
    re.I,
)
_OPTIONAL_MARKER = re.compile(
    r"\b(?:may|optional(?:ly)?|preferred|recommended|should|desirable|alternatively|at\s+(?:the\s+)?(?:buyer|vendor|supplier)'?s?\s+option)\b",
    re.I,
)


def classify_obligation(text: str) -> str:
    """Classify a specification clause as 'mandatory', 'conditional', 'optional', or 'informative'."""
    s = text.strip()
    if not s:
        return "informative"
    has_mandatory = bool(SPEC_OBLIGATION.search(s) or SPEC_DIRECTIVE.match(s))
    has_conditional = bool(_CONDITIONAL_MARKER.search(s))
    has_optional = bool(_OPTIONAL_MARKER.search(s))
    if has_conditional and (has_mandatory or has_optional):
        return "conditional"
    if has_mandatory:
        return "mandatory"
    if has_optional:
        return "optional"
    return "informative"


def classify_obligations(doc: ParsedDocument) -> list[dict[str, Any]]:
    """Return classified obligation clauses across readable pages of `doc`."""
    out: list[dict[str, Any]] = []
    for page, line in _lines(doc):
        for raw in re.split(r";|(?<=[.!?])\s+", line):
            clause = raw.strip()
            if not clause:
                continue
            level = classify_obligation(clause)
            if level != "informative":
                out.append({"page": page, "quote": clause, "obligation_level": level})
    return out


def extract_standards_and_sections(doc: ParsedDocument) -> dict[str, Any]:
    """Extract referenced standards and specification sections from `doc`."""
    from .standards import analyze_document_standards

    return analyze_document_standards(doc)


def ocr_review_candidates(doc: ParsedDocument, page_number: int) -> list[dict[str, Any]]:
    """Read one OCR transcription in isolation. Its matches are human review leads."""
    from .ingest import Page

    original = next((p for p in doc.pages if p.number == page_number and p.ocr_text), None)
    if original is None:
        return []
    review = doc.model_copy(update={
        "pages": [Page(number=page_number, text=original.ocr_text)],
        "quote_map": {},
        "table_notes": [],
        "ambiguous_rows": [],
    })
    candidates = []
    for name, field in extract_document(review).items():
        quotes = [e.quote for e in field.evidence if e.verified and verify_quote(original.ocr_text, e.quote)]
        if field.status == "documented" and quotes:
            candidates.append({
                "field": name, "label": FIELD_LABELS.get(name, name), "value": field.value, "unit": field.unit,
                "status": "needs_review", "source_type": "ocr", "page": page_number,
                "sha256": doc.sha256, "quotes": quotes, "evidence_score": min(field.confidence, 0.5),
            })
    return candidates


def detect_equipment_type(docs: list[ParsedDocument]) -> str:
    text = " ".join(p.text for d in docs for p in d.pages if p.status == "ok").lower()
    # instrument and auxiliary transformers inside other equipment do not make it a power transformer
    text = re.sub(r"\b(?:control[- ]power|potential|current|instrument|voltage|auxiliary|distribution)\s+transformers?\b|\bcpts?\b|\bpts?\b|\bcts?\b", " ", text)
    t = len(re.findall(r"\btransformer", text))
    g = len(re.findall(r"\b(generator|genset|generating set|alternator)", text))
    w = 3 * len(re.findall(r"\b(switchgear|switchboard|metal-clad|metal-enclosed|medium[- ]voltage\s+switch)", text))
    best = max(t, g, w)
    if best == 0:
        return "unknown"
    if w == best:
        return "switchgear"
    return "transformer" if t >= g else "generator"
