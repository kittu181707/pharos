"""Unit parsing and conversion. Conversions are plain arithmetic; ambiguous units are refused."""
from __future__ import annotations

import re
from typing import Optional

NUM = r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|[.,]\d)"  # strict en-US; '7,5' and '7.000,5' are refused, not misread


def parse_number(text: str) -> Optional[float]:
    """Parse an en-US formatted number such as '4,100' or '5.75'."""
    text = text.strip()
    if not re.fullmatch(NUM, text):
        return None
    if re.fullmatch(r"[1-9]\d{0,2}\.\d{3}", text):
        return None  # '2.500' is 2500 in many locales and 2.5 in others: ambiguous, so not read
    return float(text.replace(",", ""))


_WEIGHT_KG = {
    "kg": 1.0,
    "kgs": 1.0,
    "t": 1000.0,
    "tonne": 1000.0,
    "tonnes": 1000.0,
    "metric ton": 1000.0,
    "metric tons": 1000.0,
    "short ton": 907.18474,
    "short tons": 907.18474,
    "us ton": 907.18474,
    "us tons": 907.18474,
    "long ton": 1016.0469088,
    "long tons": 1016.0469088,
    "lb": 0.45359237,
    "lbs": 0.45359237,
    "pound": 0.45359237,
    "pounds": 0.45359237,
    "kip": 453.59237,
    "kips": 453.59237,
}
# 'ton' / 'tons' alone are ambiguous (short ton vs metric tonne) and are deliberately absent.
AMBIGUOUS_WEIGHT_UNITS = {"ton", "tons"}

_LENGTH_MM = {
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": 25.4,
    "inch": 25.4,
    "inches": 25.4,
    '"': 25.4,
    "ft": 304.8,
    "feet": 304.8,
    "'": 304.8,
}

_VOLUME_L = {
    "l": 1.0,
    "litre": 1.0,
    "litres": 1.0,
    "liter": 1.0,
    "liters": 1.0,
    "gal": 3.785411784,  # a bare 'gal' is the US gallon; imperial must be named
    "gallon": 3.785411784,
    "gallons": 3.785411784,
    "us gal": 3.785411784,
    "us gallon": 3.785411784,
    "us gallons": 3.785411784,
    "imp gal": 4.54609,
    "imperial gallon": 4.54609,
    "imperial gallons": 4.54609,
    "m3": 1000.0,
    "m³": 1000.0,
    "cubic metre": 1000.0,
    "cubic metres": 1000.0,
    "cubic meter": 1000.0,
    "cubic meters": 1000.0,
}
_TIME_MIN = {
    "s": 1 / 60.0, "sec": 1 / 60.0, "secs": 1 / 60.0, "second": 1 / 60.0, "seconds": 1 / 60.0,
    "min": 1.0, "mins": 1.0, "minute": 1.0, "minutes": 1.0,
    "h": 60.0, "hr": 60.0, "hrs": 60.0, "hour": 60.0, "hours": 60.0,
}

_POWER_KW = {"kw": 1.0, "w": 0.001, "mw": 1000.0, "btu/h": 0.000293071, "btu/hr": 0.000293071, "btuh": 0.000293071}
_KVA = {"kva": 1.0, "mva": 1000.0}
_VOLT = {"v": 1.0, "kv": 1000.0}
_PRESSURE_KG_M2 = {
    "kg/m2": 1.0,
    "kg/m²": 1.0,
    "kg per square metre": 1.0,
    "kg per square meter": 1.0,
    "kg per m2": 1.0,
    "kg per m²": 1.0,
    "lb per square foot": 4.882428,
    "lbs per square foot": 4.882428,
    "lb per sq ft": 4.882428,
    "lbs per sq ft": 4.882428,
    "kpa": 101.9716,
    "kn/m2": 101.9716,
    "kn/m²": 101.9716,
    "psf": 4.882428,
    "lb/ft2": 4.882428,
    "lb/ft²": 4.882428,
    "lbs/ft2": 4.882428,
    "lbs/sq ft": 4.882428,
    "lb/sq ft": 4.882428,
}


def _norm(unit: str) -> str:
    return re.sub(r"\s+", " ", unit.strip().lower().rstrip("."))


def weight_to_kg(value: float, unit: str) -> Optional[float]:
    f = _WEIGHT_KG.get(_norm(unit))
    return None if f is None else value * f


def length_to_mm(value: float, unit: str) -> Optional[float]:
    f = _LENGTH_MM.get(_norm(unit))
    return None if f is None else value * f


def volume_to_l(value: float, unit: str) -> Optional[float]:
    f = _VOLUME_L.get(_norm(unit))
    return None if f is None else value * f


def time_to_minutes(value: float, unit: str) -> Optional[float]:
    f = _TIME_MIN.get(_norm(unit))
    return None if f is None else value * f


def power_to_kw(value: float, unit: str) -> Optional[float]:
    f = _POWER_KW.get(_norm(unit))
    return None if f is None else value * f


def kva_from(value: float, unit: str) -> Optional[float]:
    f = _KVA.get(_norm(unit))
    return None if f is None else value * f


def volts_from(value: float, unit: str) -> Optional[float]:
    f = _VOLT.get(_norm(unit))
    return None if f is None else value * f


def pressure_to_kg_m2(value: float, unit: str) -> Optional[float]:
    f = _PRESSURE_KG_M2.get(_norm(unit))
    return None if f is None else value * f


def time_to_weeks(value: float, unit: str) -> tuple[Optional[float], bool]:
    """Return (weeks, approximate). Months are converted at 52/12 weeks and flagged approximate."""
    u = _norm(unit)
    if u in {"w", "wk", "wks", "week", "weeks"}:
        return value, False
    if u in {"d", "day", "days"}:
        return value / 7.0, False
    if u in {"mo", "mos", "month", "months"}:
        return value * 52.0 / 12.0, True
    return None, False


def same_number(a: float, b: float, rel: float = 1e-3, abs_tol: float = 1e-9) -> bool:
    return abs(a - b) <= max(abs_tol, rel * max(abs(a), abs(b)))


def fmt(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.{digits}f}".rstrip("0").rstrip(".")
