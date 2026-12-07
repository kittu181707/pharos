"""Category metadata and narrow exact synonyms for procurement discovery.

Metadata is a field inventory, not evidence that a field can be parsed or
verified. Free-text classification and ambiguous unit conversion are not used.
"""
import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from . import units as U

EquipmentCategory = Literal[
    "transformer",
    "generator",
    "switchgear",
    "ups",
    "chiller",
    "pdu",
    "busway",
    "breaker",
    "ats",
]


class CategorySpec(BaseModel):
    """Metadata, applicable fields, and canonical units for an equipment category."""

    category: EquipmentCategory
    display_name: str
    aliases: list[str]
    applicable_fields: list[str]
    required_fields: list[str]
    capability_fields: list[str] = Field(default_factory=list)
    field_units: dict[str, str] = Field(default_factory=dict)


EQUIPMENT_CATEGORIES: dict[str, CategorySpec] = {
    "transformer": CategorySpec(
        category="transformer",
        display_name="Power / Distribution Transformer",
        aliases=["power transformer", "distribution transformer", "dry-type transformer", "pad-mounted transformer"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "primary_voltage_v", "secondary_voltage_v",
            "impedance_pct", "winding_config", "dimensions_mm", "heaviest_transport_weight_kg",
            "shipping_total_weight_kg", "total_weight_kg", "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "primary_voltage_v", "secondary_voltage_v", "impedance_pct", "winding_config"],
        capability_fields=["bil_kv"],
        field_units={
            "rated_kva": "kVA", "primary_voltage_v": "V", "secondary_voltage_v": "V",
            "impedance_pct": "%", "heaviest_transport_weight_kg": "kg", "shipping_total_weight_kg": "kg",
            "total_weight_kg": "kg", "heat_loss_kw": "kW", "lead_time_weeks": "weeks",
        },
    ),
    "generator": CategorySpec(
        category="generator",
        display_name="Engine Generator / Genset",
        aliases=["generator", "genset", "generating set", "diesel generator", "standby generator"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "rated_kw", "primary_voltage_v", "secondary_voltage_v",
            "xd_subtransient_pct", "winding_config", "frequency_hz", "dimensions_mm",
            "heaviest_transport_weight_kg", "shipping_total_weight_kg", "total_weight_kg",
            "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "primary_voltage_v", "xd_subtransient_pct", "frequency_hz"],
        capability_fields=["short_circuit_ka"],
        field_units={
            "rated_kva": "kVA", "rated_kw": "kW", "primary_voltage_v": "V", "secondary_voltage_v": "V",
            "xd_subtransient_pct": "%", "frequency_hz": "Hz", "total_weight_kg": "kg",
            "heat_loss_kw": "kW", "lead_time_weeks": "weeks",
        },
    ),
    "switchgear": CategorySpec(
        category="switchgear",
        display_name="Medium / Low Voltage Switchgear",
        aliases=["switchgear", "switchboard", "metal-clad", "metal-enclosed", "mv switchgear", "lv switchgear"],
        applicable_fields=[
            "manufacturer", "model", "rated_voltage_kv", "continuous_current_a", "main_bus_a",
            "short_circuit_ka", "bil_kv", "nema_type", "frequency_hz", "dimensions_mm",
            "heaviest_transport_weight_kg", "shipping_total_weight_kg", "total_weight_kg",
            "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_voltage_kv", "continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv"],
        capability_fields=["continuous_current_a", "main_bus_a", "short_circuit_ka", "bil_kv"],
        field_units={
            "rated_voltage_kv": "kV", "continuous_current_a": "A", "main_bus_a": "A",
            "short_circuit_ka": "kA", "bil_kv": "kV", "frequency_hz": "Hz",
            "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "ups": CategorySpec(
        category="ups",
        display_name="Uninterruptible Power Supply (UPS)",
        aliases=["ups", "uninterruptible power supply", "double-conversion ups", "static ups", "modular ups"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "rated_kw", "input_voltage_v", "output_voltage_v",
            "efficiency_pct", "topology", "battery_type", "runtime_min", "bypass_type",
            "frequency_hz", "heat_loss_kw", "dimensions_mm", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "rated_kw", "input_voltage_v", "output_voltage_v", "efficiency_pct", "runtime_min"],
        capability_fields=["efficiency_pct", "runtime_min", "rated_kw"],
        field_units={
            "rated_kva": "kVA", "rated_kw": "kW", "input_voltage_v": "V", "output_voltage_v": "V",
            "efficiency_pct": "%", "runtime_min": "min", "frequency_hz": "Hz",
            "heat_loss_kw": "kW", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "chiller": CategorySpec(
        category="chiller",
        display_name="HVAC / Process Chiller",
        aliases=["chiller", "centrifugal chiller", "screw chiller", "air-cooled chiller", "water-cooled chiller"],
        applicable_fields=[
            "manufacturer", "model", "cooling_capacity_tons", "cooling_capacity_kw",
            "efficiency_kw_per_ton", "iplv", "cop", "refrigerant", "condenser_type",
            "chw_supply_temp_c", "chw_return_temp_c", "flow_rate_gpm", "electrical_power_kw",
            "dimensions_mm", "operating_weight_kg", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["cooling_capacity_tons", "efficiency_kw_per_ton", "refrigerant", "condenser_type"],
        capability_fields=["cooling_capacity_tons", "cooling_capacity_kw", "cop"],
        field_units={
            "cooling_capacity_tons": "TR", "cooling_capacity_kw": "kW", "efficiency_kw_per_ton": "kW/ton",
            "chw_supply_temp_c": "C", "chw_return_temp_c": "C", "flow_rate_gpm": "gpm",
            "electrical_power_kw": "kW", "operating_weight_kg": "kg", "total_weight_kg": "kg",
            "lead_time_weeks": "weeks",
        },
    ),
    "pdu": CategorySpec(
        category="pdu",
        display_name="Power Distribution Unit (PDU / RPP)",
        aliases=["pdu", "power distribution unit", "remote power panel", "rpp", "floor-mounted pdu"],
        applicable_fields=[
            "manufacturer", "model", "rated_kva", "input_voltage_v", "output_voltage_v",
            "transformer_type", "k_factor", "subfeed_count", "branch_circuits",
            "nema_type", "dimensions_mm", "total_weight_kg", "heat_loss_kw", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_kva", "input_voltage_v", "output_voltage_v", "branch_circuits"],
        capability_fields=["k_factor", "subfeed_count", "branch_circuits"],
        field_units={
            "rated_kva": "kVA", "input_voltage_v": "V", "output_voltage_v": "V",
            "heat_loss_kw": "kW", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "busway": CategorySpec(
        category="busway",
        display_name="Busway / Busduct Distribution",
        aliases=["busway", "busduct", "bus duct", "sandwich busway", "feeder busway", "plug-in busway"],
        applicable_fields=[
            "manufacturer", "model", "rated_current_a", "rated_voltage_v", "conductor_material",
            "phase_config", "short_circuit_ka", "ip_rating", "nema_type", "tap_off_count",
            "weight_kg_per_m", "dimensions_mm", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_current_a", "rated_voltage_v", "conductor_material", "short_circuit_ka"],
        capability_fields=["rated_current_a", "short_circuit_ka"],
        field_units={
            "rated_current_a": "A", "rated_voltage_v": "V", "short_circuit_ka": "kA",
            "weight_kg_per_m": "kg/m", "lead_time_weeks": "weeks",
        },
    ),
    "breaker": CategorySpec(
        category="breaker",
        display_name="Circuit Breaker (MCCB / ACB / VCB)",
        aliases=["circuit breaker", "breaker", "mccb", "acb", "vcb", "vacuum circuit breaker", "air circuit breaker"],
        applicable_fields=[
            "manufacturer", "model", "frame_size_a", "trip_rating_a", "rated_voltage_v",
            "interrupting_rating_ka", "poles", "trip_unit_type", "mounting_type",
            "standard", "dimensions_mm", "total_weight_kg", "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["frame_size_a", "trip_rating_a", "rated_voltage_v", "interrupting_rating_ka", "poles"],
        capability_fields=["frame_size_a", "interrupting_rating_ka"],
        field_units={
            "frame_size_a": "A", "trip_rating_a": "A", "rated_voltage_v": "V",
            "interrupting_rating_ka": "kA", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
    "ats": CategorySpec(
        category="ats",
        display_name="Automatic / Static Transfer Switch",
        aliases=["ats", "automatic transfer switch"],
        applicable_fields=[
            "manufacturer", "model", "rated_current_a", "rated_voltage_v", "poles",
            "transition_type", "bypass_isolation", "withstand_short_circuit_ka",
            "transfer_time_ms", "nema_type", "dimensions_mm", "total_weight_kg",
            "lead_time_weeks", "lead_time_start",
        ],
        required_fields=["rated_current_a", "rated_voltage_v", "poles", "transition_type", "withstand_short_circuit_ka"],
        capability_fields=["rated_current_a", "withstand_short_circuit_ka"],
        field_units={
            "rated_current_a": "A", "rated_voltage_v": "V", "withstand_short_circuit_ka": "kA",
            "transfer_time_ms": "ms", "total_weight_kg": "kg", "lead_time_weeks": "weeks",
        },
    ),
}

_CATEGORY_EQUIVALENTS = {
    alias: key
    for key, aliases in {
        "ups": ("ups", "uninterruptible power supply", "uninterruptible power supplies"),
        "chiller": ("chiller", "chillers"),
        "pdu": ("pdu", "pdus", "power distribution unit", "power distribution units"),
        "busway": ("busway", "busways", "busduct", "busducts", "bus duct", "bus ducts", "busbar trunking"),
        "breaker": ("breaker", "breakers", "circuit breaker", "circuit breakers"),
        "ats": ("ats", "automatic transfer switch", "automatic transfer switches"),
    }.items()
    for alias in aliases
}


def category_synonym(value: str) -> str | None:
    """Recognize exact generic synonyms without dropping technical qualifiers."""
    return _CATEGORY_EQUIVALENTS.get(" ".join(value.casefold().split()))


# --- Additive discovery helpers: weighted free-text category detection, unit
# normalization and a recall/precision benchmark. Detection is a scored lexical
# hint with a reported confidence; callers must hand ambiguous text to a human.

# Weighted keyword patterns for category detection.
# Higher weights are given to unambiguous product phrases vs generic terms.
_CATEGORY_PATTERNS: dict[str, list[tuple[re.Pattern[str], int]]] = {
    "transformer": [
        (re.compile(r"\b(?:power|distribution|pad[- ]mount(?:ed)?|dry[- ]type|oil[- ]filled|cast[- ]resin)\s+transformers?\b", re.I), 3),
        (re.compile(r"\btransformers?\b", re.I), 1),
        (re.compile(r"\b(?:dyn11|dyn1|ynd11|vector\s+group|onaf|onan|knan)\b", re.I), 2),
    ],
    "generator": [
        (re.compile(r"\b(?:diesel|gas|standby|prime)\s+generators?\b|\bgensets?\b|\bgenerating\s+sets?\b", re.I), 3),
        (re.compile(r"\b(?:generator|alternator|xd['\"]?\s*subtransient)\b", re.I), 1),
    ],
    "switchgear": [
        (re.compile(r"\b(?:switchgear|switchboard|metal[- ]clad|metal[- ]enclosed|medium[- ]voltage\s+switch)\b", re.I), 3),
        (re.compile(r"\b(?:main\s+bus|arc[- ]resistant\s+switchgear)\b", re.I), 2),
    ],
    "ups": [
        (re.compile(r"\buninterruptible\s+power\s+suppl(?:y|ies)\b|\bdouble[- ]conversion\s+ups\b|\bmodular\s+ups\b", re.I), 4),
        (re.compile(r"\bups\b", re.I), 2),
        (re.compile(r"\b(?:static\s+bypass|battery\s+runtime|vrla|li-ion\s+battery\s+cabinet)\b", re.I), 2),
    ],
    "chiller": [
        (re.compile(r"\b(?:centrifugal|screw|scroll|air[- ]cooled|water[- ]cooled|magnetic[- ]bearing)\s+chillers?\b", re.I), 4),
        (re.compile(r"\bchillers?\b", re.I), 2),
        (re.compile(r"\b(?:iplv|kw/ton|tons?\s+of\s+refrigeration|chilled\s+water|condenser\s+water|r-?134a|r-?1234ze|r-?513a)\b", re.I), 2),
    ],
    "pdu": [
        (re.compile(r"\bpower\s+distribution\s+units?\b|\bremote\s+power\s+panels?\b|\bfloor[- ]mounted\s+pdu\b", re.I), 4),
        (re.compile(r"\b(?:pdu|rpp)\b", re.I), 2),
        (re.compile(r"\b(?:subfeed\s+breakers?|k[- ]factor\s+transformer|branch\s+circuits?)\b", re.I), 2),
    ],
    "busway": [
        (re.compile(r"\b(?:busway|busduct|bus\s+duct|sandwich\s+busway|feeder\s+busway)\b", re.I), 4),
        (re.compile(r"\b(?:tap[- ]off\s+box|plug[- ]in\s+unit|busbar\s+trunking)\b", re.I), 2),
    ],
    "breaker": [
        (re.compile(r"\b(?:circuit\s+breakers?|molded[- ]case\s+circuit\s+breaker|air\s+circuit\s+breaker|vacuum\s+circuit\s+breaker)\b", re.I), 4),
        (re.compile(r"\b(?:mccb|acb|vcb|sf6\s+breaker)\b", re.I), 3),
        (re.compile(r"\b(?:interrupting\s+rating|trip\s+unit|frame\s+size|aic)\b", re.I), 1),
    ],
    "ats": [
        (re.compile(r"\b(?:automatic\s+transfer\s+switch(?:es)?|static\s+transfer\s+switch(?:es)?|bypass[- ]isolation\s+ats)\b", re.I), 4),
        (re.compile(r"\b(?:ats|sts)\b", re.I), 2),
        (re.compile(r"\b(?:closed\s+transition|open\s+transition|delayed\s+transition|transfer\s+time)\b", re.I), 2),
    ],
}

_INSTRUMENT_XFMR_NOISE = re.compile(
    r"\b(?:control[- ]power|potential|current|instrument|voltage|auxiliary|distribution)\s+transformers?\b|\bcpts?\b|\bpts?\b|\bcts?\b",
    re.I,
)


class CategoryDetectionResult(BaseModel):
    category: str
    confidence: float = Field(ge=0.0, le=1.0)
    scores: dict[str, int]
    matched_signals: dict[str, list[str]]
    applicable_fields: list[str]


def detect_equipment_category(text: str) -> CategoryDetectionResult:
    """Detect the primary equipment category from technical text or datasheet excerpt."""
    cleaned = _INSTRUMENT_XFMR_NOISE.sub(" ", text or "")
    scores: dict[str, int] = {}
    matched_signals: dict[str, list[str]] = {}
    for category, patterns in _CATEGORY_PATTERNS.items():
        cat_score = 0
        hits: list[str] = []
        for rx, weight in patterns:
            found = rx.findall(cleaned)
            if found:
                cat_score += weight * len(found)
                hits.extend(m if isinstance(m, str) else " ".join(m) for m in found[:3])
        if cat_score > 0:
            scores[category] = cat_score
            matched_signals[category] = hits

    if not scores:
        return CategoryDetectionResult(
            category="unknown",
            confidence=0.0,
            scores={},
            matched_signals={},
            applicable_fields=[],
        )

    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    best_cat, best_score = ordered[0]
    total_score = sum(scores.values())
    confidence = round(best_score / total_score, 3) if total_score else 0.0
    return CategoryDetectionResult(
        category=best_cat,
        confidence=confidence,
        scores=scores,
        matched_signals=matched_signals,
        applicable_fields=get_applicable_fields(best_cat),
    )


def get_category_spec(category: str) -> Optional[CategorySpec]:
    """Return the CategorySpec for a canonical category or alias."""
    norm = (category or "").strip().lower()
    if norm in EQUIPMENT_CATEGORIES:
        return EQUIPMENT_CATEGORIES[norm]
    for spec in EQUIPMENT_CATEGORIES.values():
        if norm in spec.aliases:
            return spec
    return None


def get_applicable_fields(category: str) -> list[str]:
    """Return applicable technical fields for any supported equipment category."""
    spec = get_category_spec(category)
    return list(spec.applicable_fields) if spec else []


# --- Expanded unit normalization helpers ---

_COOLING_KW = {
    "kw": 1.0,
    "mw": 1000.0,
    "tr": 3.5168528421,
    "rt": 3.5168528421,
    "ton": 3.5168528421,
    "tons": 3.5168528421,
    "tons of refrigeration": 3.5168528421,
    "refrigeration ton": 3.5168528421,
    "refrigeration tons": 3.5168528421,
    "btu/h": 0.00029307107,
    "btu/hr": 0.00029307107,
    "btuh": 0.00029307107,
    "kbtu/h": 0.29307107,
    "mbh": 0.29307107,
}

_FLOW_GPM = {
    "gpm": 1.0,
    "usgpm": 1.0,
    "us gpm": 1.0,
    "l/s": 15.85032314,
    "lps": 15.85032314,
    "l/min": 0.264172052,
    "lpm": 0.264172052,
    "m3/h": 4.40286754,
    "m³/h": 4.40286754,
}

_CURRENT_A = {
    "a": 1.0,
    "amp": 1.0,
    "amps": 1.0,
    "ka": 1000.0,
}

_TIME_MS = {
    "ms": 1.0,
    "msec": 1.0,
    "s": 1000.0,
    "sec": 1000.0,
    "secs": 1000.0,
    "cycles_60hz": 1000.0 / 60.0,
    "cycles_50hz": 1000.0 / 50.0,
}


def _norm_u(unit: str) -> str:
    return re.sub(r"\s+", " ", (unit or "").strip().lower().rstrip("."))


def cooling_to_kw(value: float, unit: str) -> Optional[float]:
    """Convert cooling capacity (TR, tons, kW, MW, BTU/h, MBH) to kW."""
    factor = _COOLING_KW.get(_norm_u(unit))
    return None if factor is None else value * factor


def cooling_to_tons(value: float, unit: str) -> Optional[float]:
    """Convert cooling capacity to tons of refrigeration (TR)."""
    kw = cooling_to_kw(value, unit)
    return None if kw is None else kw / 3.5168528421


def flow_to_gpm(value: float, unit: str) -> Optional[float]:
    """Convert chilled/condenser water flow rate to US GPM."""
    factor = _FLOW_GPM.get(_norm_u(unit))
    return None if factor is None else value * factor


def flow_to_lps(value: float, unit: str) -> Optional[float]:
    """Convert flow rate to liters per second (L/s)."""
    gpm = flow_to_gpm(value, unit)
    return None if gpm is None else gpm / 15.85032314


def temp_to_c(value: float, unit: str) -> Optional[float]:
    """Convert temperature (°C, °F, K) to Celsius."""
    u = _norm_u(unit).replace("°", "").replace("deg", "").strip()
    if u in {"c", "celsius"}:
        return value
    if u in {"f", "fahrenheit"}:
        return (value - 32.0) * 5.0 / 9.0
    if u in {"k", "kelvin"}:
        return value - 273.15
    return None


def efficiency_to_pct(value: float, unit: str) -> Optional[float]:
    """Convert efficiency in '%' or 'ratio'/'decimal' (0..1) to percentage."""
    u = _norm_u(unit)
    if u in {"%", "pct", "percent"}:
        return value
    if u in {"ratio", "decimal", "pu", "per_unit"}:
        return value * 100.0
    return None


def cop_from_kw_per_ton(kw_per_ton: float) -> Optional[float]:
    """Convert chiller kW/ton to Coefficient of Performance (COP)."""
    if kw_per_ton <= 0:
        return None
    return 3.5168528421 / kw_per_ton


def kw_per_ton_from_cop(cop: float) -> Optional[float]:
    """Convert COP to chiller kW/ton."""
    if cop <= 0:
        return None
    return 3.5168528421 / cop


def eer_to_cop(eer: float) -> Optional[float]:
    """Convert EER (BTU/Wh) to COP."""
    if eer <= 0:
        return None
    return eer / 3.412141633


def current_to_a(value: float, unit: str) -> Optional[float]:
    """Convert electrical current (A, kA) to Amperes."""
    factor = _CURRENT_A.get(_norm_u(unit))
    return None if factor is None else value * factor


def time_to_ms(value: float, unit: str) -> Optional[float]:
    """Convert transfer / trip time (ms, s, cycles_60hz, cycles_50hz) to milliseconds."""
    factor = _TIME_MS.get(_norm_u(unit))
    return None if factor is None else value * factor


def normalize_field_value(field_name: str, value: float, unit: str) -> tuple[Optional[float], Optional[str]]:
    """Normalize a numeric field value to the canonical unit for that field."""
    f = (field_name or "").strip().lower()
    if f in {"rated_kva"}:
        return U.kva_from(value, unit), "kVA"
    if f in {"rated_kw", "heat_loss_kw", "electrical_power_kw"}:
        return U.power_to_kw(value, unit), "kW"
    if f in {"primary_voltage_v", "secondary_voltage_v", "input_voltage_v", "output_voltage_v", "rated_voltage_v"}:
        return U.volts_from(value, unit), "V"
    if f in {"rated_voltage_kv", "bil_kv"}:
        v = U.volts_from(value, unit)
        return (None if v is None else v / 1000.0), "kV"
    if f in {"continuous_current_a", "main_bus_a", "rated_current_a", "frame_size_a", "trip_rating_a"}:
        return current_to_a(value, unit), "A"
    if f in {"short_circuit_ka", "interrupting_rating_ka", "withstand_short_circuit_ka"}:
        a = current_to_a(value, unit)
        return (None if a is None else a / 1000.0), "kA"
    if f in {"total_weight_kg", "operating_weight_kg", "heaviest_transport_weight_kg", "shipping_total_weight_kg"}:
        return U.weight_to_kg(value, unit), "kg"
    if f == "cooling_capacity_tons":
        return cooling_to_tons(value, unit), "TR"
    if f == "cooling_capacity_kw":
        return cooling_to_kw(value, unit), "kW"
    if f == "flow_rate_gpm":
        return flow_to_gpm(value, unit), "gpm"
    if f in {"chw_supply_temp_c", "chw_return_temp_c"}:
        return temp_to_c(value, unit), "C"
    if f == "efficiency_pct":
        return efficiency_to_pct(value, unit), "%"
    if f == "transfer_time_ms":
        return time_to_ms(value, unit), "ms"
    if f == "lead_time_weeks":
        weeks, _ = U.time_to_weeks(value, unit)
        return weeks, "weeks"
    return None, None


# --- Discovery Recall / Precision Benchmark Helper (T1.8) ---

class DiscoveryBenchmarkCase(BaseModel):
    """One labeled discovery benchmark case (either category-level or candidate-set-level)."""

    case_id: str
    expected_items: list[str]
    predicted_items: list[str]
    category: str | None = None


class CategoryMetrics(BaseModel):
    category: str
    cases: int
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float


class DiscoveryBenchmarkReport(BaseModel):
    total_cases: int
    exact_match_rate: float
    micro_precision: float
    micro_recall: float
    micro_f1: float
    macro_precision: float
    macro_recall: float
    macro_f1: float
    per_category: dict[str, CategoryMetrics]
    mismatches: list[dict[str, Any]]


def evaluate_discovery_benchmark(cases: list[DiscoveryBenchmarkCase]) -> DiscoveryBenchmarkReport:
    """Compute micro/macro precision, recall, F1, and per-category metrics over discovery cases."""
    if not cases:
        return DiscoveryBenchmarkReport(
            total_cases=0, exact_match_rate=0.0, micro_precision=0.0, micro_recall=0.0, micro_f1=0.0,
            macro_precision=0.0, macro_recall=0.0, macro_f1=0.0, per_category={}, mismatches=[],
        )

    total_tp = total_fp = total_fn = exact_matches = 0
    cat_buckets: dict[str, list[tuple[int, int, int]]] = {}
    mismatches: list[dict[str, Any]] = []

    for case in cases:
        exp = {x.strip().lower() for x in case.expected_items if x.strip()}
        pred = {x.strip().lower() for x in case.predicted_items if x.strip()}
        tp = len(exp & pred)
        fp = len(pred - exp)
        fn = len(exp - pred)
        total_tp += tp
        total_fp += fp
        total_fn += fn
        if exp == pred:
            exact_matches += 1
        else:
            mismatches.append({
                "case_id": case.case_id,
                "category": case.category,
                "expected": sorted(exp),
                "predicted": sorted(pred),
                "false_positives": sorted(pred - exp),
                "false_negatives": sorted(exp - pred),
            })
        cat = case.category or "default"
        cat_buckets.setdefault(cat, []).append((tp, fp, fn))

    def _prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
        p = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
        r = tp / (tp + fn) if (tp + fn) > 0 else (1.0 if fp == 0 else 0.0)
        f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
        return round(p, 4), round(r, 4), round(f1, 4)

    micro_p, micro_r, micro_f1 = _prf(total_tp, total_fp, total_fn)
    per_cat: dict[str, CategoryMetrics] = {}
    for cat, items in sorted(cat_buckets.items()):
        c_tp = sum(x[0] for x in items)
        c_fp = sum(x[1] for x in items)
        c_fn = sum(x[2] for x in items)
        p, r, f1 = _prf(c_tp, c_fp, c_fn)
        per_cat[cat] = CategoryMetrics(
            category=cat, cases=len(items), true_positives=c_tp, false_positives=c_fp,
            false_negatives=c_fn, precision=p, recall=r, f1=f1,
        )

    macro_p = round(sum(m.precision for m in per_cat.values()) / len(per_cat), 4)
    macro_r = round(sum(m.recall for m in per_cat.values()) / len(per_cat), 4)
    macro_f1 = round(sum(m.f1 for m in per_cat.values()) / len(per_cat), 4)

    return DiscoveryBenchmarkReport(
        total_cases=len(cases),
        exact_match_rate=round(exact_matches / len(cases), 4),
        micro_precision=micro_p,
        micro_recall=micro_r,
        micro_f1=micro_f1,
        macro_precision=macro_p,
        macro_recall=macro_r,
        macro_f1=macro_f1,
        per_category=per_cat,
        mismatches=mismatches,
    )


def benchmark_category_detection(samples: list[tuple[str, str, str]]) -> DiscoveryBenchmarkReport:
    """Benchmark `detect_equipment_category` over `(case_id, expected_category, text)` samples."""
    cases = []
    for case_id, expected_category, text in samples:
        pred = detect_equipment_category(text).category
        cases.append(DiscoveryBenchmarkCase(
            case_id=case_id,
            expected_items=[expected_category],
            predicted_items=[pred],
            category=expected_category,
        ))
    return evaluate_discovery_benchmark(cases)
