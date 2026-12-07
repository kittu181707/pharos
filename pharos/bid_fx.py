"""Capture dated ECB reference cross-rates for bid planning, never for execution."""
from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
import hashlib
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from .bids import ExchangeObservation

ECB_DAILY = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
_MAX_XML = 256 * 1024
_ECB_NS = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}"
_ENVELOPE_NS = "{http://www.gesmes.org/xml/2002-08-01}"
_CURRENCY = re.compile(r"[A-Z]{3}")
_CALENDAR_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DEFAULT_MAX_AGE_DAYS = 7


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _calendar_date(raw: str) -> date:
    if not _CALENDAR_DATE.fullmatch(raw):
        raise ValueError("Use a calendar date in YYYY-MM-DD format.")
    return date.fromisoformat(raw)


def observations(
    data: bytes, target: str, currencies: list[str], *, source: str,
    decision_as_of: date | None = None, max_age_days: int | None = None,
) -> list[ExchangeObservation]:
    if max_age_days is not None and (decision_as_of is None or type(max_age_days) is not int or not 0 <= max_age_days <= 90):
        raise ValueError("A maximum age of 0–90 calendar days requires an explicit decision date.")
    if len(data) > _MAX_XML or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", data, re.I) or b"\0" in data:
        raise ValueError("Unexpected expanded or oversized ECB feed.")
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise ValueError("The ECB reference-rate feed is not valid XML.") from exc
    if root.tag != _ENVELOPE_NS + "Envelope":
        raise ValueError("Unexpected ECB document envelope.")
    snapshots = root.findall(f"./{_ECB_NS}Cube/{_ECB_NS}Cube")
    if len(snapshots) != 1 or "time" not in snapshots[0].attrib:
        raise ValueError("Expected exactly one dated ECB reference snapshot.")
    published = _calendar_date(snapshots[0].attrib["time"])
    if decision_as_of is not None:
        age = (decision_as_of - published).days
        max_age = _DEFAULT_MAX_AGE_DAYS if max_age_days is None else max_age_days
        if age < 0:
            raise ValueError("ECB publication is later than the supplied decision date.")
        if age > max_age:
            raise ValueError(f"ECB publication is {age} calendar days old, outside the {max_age}-day limit.")
    rates = {"EUR": Decimal(1)}
    for row in snapshots[0].findall(_ECB_NS + "Cube"):
        code, raw = row.get("currency", ""), row.get("rate", "")
        if not _CURRENCY.fullmatch(code) or code in rates or not re.fullmatch(r"\d{1,9}(?:\.\d{1,10})?", raw):
            raise ValueError("Feed has a malformed or duplicate rate.")
        value = Decimal(raw)
        if not value.is_finite() or value <= 0:
            raise ValueError("Feed contains a nonpositive rate.")
        rates[code] = value
    target = target.strip().upper()
    requested = list(dict.fromkeys(code.strip().upper() for code in currencies))
    missing = [code for code in [target, *requested] if code not in rates]
    if missing:
        raise ValueError("Reference rate not available: " + ", ".join(dict.fromkeys(missing)))
    out = []
    with localcontext() as ctx:
        ctx.prec = 44
        for code in requested:
            if code == target:
                continue
            factor = (rates[target] / rates[code]).quantize(Decimal("0.0000000001"), rounding=ROUND_HALF_EVEN)
            if factor <= 0:
                raise ValueError("Cross-rate is below the supported planning precision.")
            out.append(ExchangeObservation(from_currency=code, to_currency=target, units_per_source_unit=factor.normalize(),
                                           observed_on=published, source=source))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--to", required=True, dest="target", help="Currency in which to display planning estimates.")
    parser.add_argument("--from", required=True, dest="currencies", nargs="+")
    parser.add_argument("--decision-as-of", type=_calendar_date, help="Validate publication freshness against YYYY-MM-DD.")
    parser.add_argument("--max-age-days", type=int, help="Maximum calendar-day age with a decision date (default: 7).")
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--xml", type=Path, help="Saved ECB daily XML. Recorded as a local source.")
    origin.add_argument("--live", action="store_true", help="Fetch only the public ECB daily URL; no quote data is sent.")
    args = parser.parse_args(argv)
    try:
        if args.max_age_days is not None and (args.decision_as_of is None or not 0 <= args.max_age_days <= 90):
            raise ValueError("--max-age-days requires --decision-as-of and must be 0–90.")
        if args.live:
            with build_opener(_NoRedirect()).open(Request(ECB_DAILY, headers={"Accept": "text/xml"}), timeout=8) as response:
                if response.url != ECB_DAILY:
                    raise ValueError("Unexpected ECB source URL.")
                data = response.read(_MAX_XML + 1)
                source = f"{ECB_DAILY} | SHA-256 {hashlib.sha256(data).hexdigest()}"
        else:
            with args.xml.open("rb") as stream:
                data = stream.read(_MAX_XML + 1)
                source = f"Local ECB XML, SHA-256 {hashlib.sha256(data).hexdigest()}"
        values = observations(data, args.target, args.currencies, source=source,
                              decision_as_of=args.decision_as_of, max_age_days=args.max_age_days)
    except (HTTPError, URLError, OSError, InvalidOperation, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"fx_observations": [r.model_dump(mode="json") for r in values]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
