"""Scoped UK official-list exact-name screening, not legal clearance."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
from functools import lru_cache
import hashlib
from http.client import HTTPException
import io
import re
from tempfile import TemporaryFile
from time import monotonic
import unicodedata
from urllib.request import Request, build_opener

from .vendor_public import _NoRedirects

UK_LIST = "https://sanctionslist.fcdo.gov.uk/docs/UK-Sanctions-List.csv"
MAX_BYTES = 90_000_000
_NAME_PARTS = tuple(f"Name {part}" for part in range(1, 7))


def _normalise(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold()))


def _extract(stream) -> tuple[date, dict[str, frozenset[str]]]:
    """Read only the fields required for an entity-name/alias screening."""
    row = next(csv.reader(stream), None)
    if not row or len(row) != 1 or not row[0].startswith("Report Date: "):
        raise ValueError("Expected official list report date.")
    report_date = datetime.strptime(row[0].removeprefix("Report Date: "), "%d-%b-%Y").date()
    rows = csv.DictReader(stream, strict=True)
    required = {"Unique ID", "Designation Type", *_NAME_PARTS}
    if not required <= set(rows.fieldnames or []):
        raise ValueError("Official UK list format changed.")
    names: dict[str, set[str]] = {}
    parsed = 0
    for row in rows:
        parsed += 1
        if (row.get("Designation Type") or "").strip().casefold() not in {"entity", "organisation", "organization"}:
            continue
        uid = (row.get("Unique ID") or "").strip()
        name = _normalise(" ".join(row.get(part) or "" for part in _NAME_PARTS))
        if uid and name:
            names.setdefault(name, set()).add(uid)
    if not parsed or not names:
        raise ValueError("An empty report cannot support screening.")
    return report_date, {key: frozenset(ids) for key, ids in names.items()}


@lru_cache(maxsize=2)
def _download(requested_date: date, cache_window: int) -> tuple[date, str, dict[str, frozenset[str]]]:
    del requested_date, cache_window  # Bound reuse by calendar date and a short time window.
    request = Request(UK_LIST, headers={"Accept": "text/csv", "User-Agent": "Pharos-Vendor/1.0"})
    with build_opener(_NoRedirects()).open(request, timeout=12) as response, TemporaryFile() as raw:
        if response.headers.get_content_type() not in {"text/csv", "application/octet-stream"}:
            raise ValueError("The UK sanctions publisher did not return CSV.")
        size = 0
        digest = hashlib.sha256()
        while chunk := response.read(64 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("The UK sanctions file exceeds the size limit.")
            digest.update(chunk)
            raw.write(chunk)
        content_length = response.headers.get("Content-Length", "")
        if content_length.isdecimal() and int(content_length) != size:
            raise ValueError("The official list download was incomplete.")
        raw.seek(0)
        with io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as stream:
            report_date, names = _extract(stream)
    return report_date, digest.hexdigest(), names


def check_uk_sanctions(legal_name: str, as_of: date, *, read=None) -> dict:
    scope = {
        "source_url": UK_LIST, "requested_as_of": as_of.isoformat(),
        "method": "exact normalized UK business entity name and alias screening",
        "limitations": [
            "No beneficial-ownership, control, fuzzy spelling or other jurisdictions were screened.",
            "Resolve potential matches against independent legal identifiers. No match is not clearance.",
        ],
    }
    normalised = _normalise(legal_name)
    if not normalised:
        return {**scope, "status": "unavailable", "reason": "No comparable name."}
    if read is None and as_of != datetime.now(timezone.utc).date():
        return {**scope, "status": "unavailable", "reason": "Only the current UTC day's official file is available."}
    try:
        published, digest, entries = read(as_of) if read else _download(as_of, int(monotonic() // 900))
    except (OSError, ValueError, csv.Error, HTTPException):
        return {**scope, "status": "unavailable", "reason": "Official list unavailable or unrecognized."}
    scope.update(report_date=published.isoformat(), sha256=digest)
    if published != as_of:
        return {**scope, "status": "unavailable", "reason": "List date does not equal the assessment date."}
    matching = sorted(entries.get(normalised, []))
    return {**scope, "status": "potential_name_match" if matching else "no_name_match",
            "designation_ids": matching}
