"""Read-only sourcing leads from the US Treasury's public prime-contract awards."""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import re
from urllib.request import Request, build_opener

from .vendor_public import _NoRedirects, _text_or_none

ENDPOINT = "https://api.usaspending.gov/api/v2/search/spending_by_award/"
MAX_RESPONSE_BYTES = 2_000_000
_PSC = re.compile(r"[A-Z0-9]{4}")
_PUBLIC_ID = re.compile(r"CONT_AWD_[A-Z0-9_-]{3,170}")
_UEI = re.compile(r"[A-Z0-9]{12}")
_STATE = re.compile(r"[A-Z]{2}")
_COUNTRY = re.compile(r"[A-Z]{3}")
_US_STATES_AND_DC = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT "
    "NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
_TERRITORY_COUNTRY = {"AS": "ASM", "GU": "GUM", "MP": "MNP", "PR": "PRI", "VI": "VIR"}
_SUPPORTED_SUBDIVISIONS = _US_STATES_AND_DC | _TERRITORY_COUNTRY.keys()
FIELDS = (
    "Award ID", "generated_internal_id", "Recipient Name", "Recipient UEI",
    "Description", "Start Date", "Place of Performance State Code",
    "Place of Performance Country Code", "Awarding Agency", "PSC",
)


def _fetch(payload: dict) -> bytes:
    # This documented search operation is read-only. No credentials, project
    # labels, private vendor names, or free-form buyer text leave Pharos.
    request = Request(
        ENDPOINT, data=json.dumps(payload, separators=(",", ":")).encode(),
        headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "Pharos-Vendor/1.0"},
        method="POST",
    )
    with build_opener(_NoRedirects()).open(request, timeout=9) as response:
        if response.headers.get_content_type() != "application/json":
            raise ValueError("The federal awards API did not return JSON.")
        data = response.read(MAX_RESPONSE_BYTES + 1)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("The federal awards response exceeds the size limit.")
    return data


def _conflicting_award_ids(rows: list) -> set[str]:
    """Find divergent requested claim fields before any eligibility filter."""
    claims_by_id: dict[str, str] = {}
    conflicts: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        source_id = row.get("generated_internal_id")
        if not isinstance(source_id, str) or not _PUBLIC_ID.fullmatch(source_id) or source_id in conflicts:
            continue
        classification = row.get("PSC")
        claims = [row.get(field) for field in FIELDS if field not in {"generated_internal_id", "PSC"}]
        claims.extend(
            [classification.get("code"), classification.get("description")]
            if isinstance(classification, dict) else [classification, None]
        )
        # Compare published values without accepting a later normalized or
        # filtered row as the authoritative version of the same award.
        signature = json.dumps(claims, sort_keys=True, separators=(",", ":"))
        if claims_by_id.setdefault(source_id, signature) != signature:
            conflicts.add(source_id)
    return conflicts


def find_us_award_leads(
    psc_code: str, start: date, end: date, limit: int, performance_state: str | None = None, *, fetch=None,
) -> dict:
    """Return exact-PSC dated prime award signals; never infer recipient/headquarters geography."""
    if (not _PSC.fullmatch(psc_code) or not 1 <= limit <= 100
            or not 0 <= (end - start).days <= 90 or start < date(2007, 10, 1)):
        raise ValueError("Use a four-character PSC, a window of at most 90 days, and 1–100 awards.")
    if performance_state is not None and (
        not isinstance(performance_state, str) or performance_state not in _SUPPORTED_SUBDIVISIONS
    ):
        raise ValueError("Use a supported U.S. state, district or territory code for place of performance.")
    payload = {
        "filters": {
            "time_period": [{"start_date": start.isoformat(), "end_date": end.isoformat()}],
            "award_type_codes": ["A", "B", "C", "D"], "psc_codes": [psc_code],
        },
        "fields": list(FIELDS), "limit": limit, "page": 1, "sort": "Start Date",
        "order": "desc", "subawards": False,
    }
    data = (fetch or _fetch)(payload)
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("The federal awards response exceeds the size limit.")
    response = json.loads(data)
    if (not isinstance(response, dict) or response.get("spending_level") != "awards"
            or not isinstance(response.get("results"), list)):
        raise ValueError("The federal awards response does not establish prime award results.")
    all_rows = response["results"]
    rows = all_rows[:limit]
    conflicts = _conflicting_award_ids(all_rows)
    pages = response.get("page_metadata")
    report = {
        "publisher": "USAspending.gov", "source_status": "queried", "source_url": ENDPOINT,
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "from_date": start.isoformat(), "to_date": end.isoformat(), "requested_psc_code": psc_code,
        "performance_state_filter": performance_state, "returned_count": len(rows),
        "more_pages": bool(isinstance(pages, dict) and pages.get("hasNext") is True) or len(response["results"]) > limit,
        "withheld_performance_location_count": 0,
        "leads": [], "limitations": [
            "One first-page window of U.S. federal prime awards; not a complete directory or a worldwide market search.",
            "The explicit publisher PSC controls the search; no inferred mapping from the buyer's category text is used.",
            "A U.S. performance location requires compatible published country and subdivision codes.",
            "Reported place of historical performance is not a vendor address, facility, contact or current ability to supply.",
            "Contract recipients may be resellers. Award evidence does not verify stock, capacity, certification, product equivalence or price.",
        ],
    }
    seen = set()
    withheld_conflicting_rows = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        source_id = row.get("generated_internal_id")
        if isinstance(source_id, str) and source_id in conflicts:
            withheld_conflicting_rows += 1
            continue
        award_id = _text_or_none(row.get("Award ID"))
        name = _text_or_none(row.get("Recipient Name"))
        classification = row.get("PSC")
        if (not isinstance(source_id, str) or not _PUBLIC_ID.fullmatch(source_id) or not award_id or not name
                or not isinstance(classification, dict) or classification.get("code") != psc_code):
            continue
        try:
            started = date.fromisoformat(row["Start Date"])
        except (KeyError, TypeError, ValueError):
            continue
        if row["Start Date"] != started.isoformat() or source_id in seen or not start <= started <= end:
            continue
        reported_state = row.get("Place of Performance State Code")
        reported_country = row.get("Place of Performance Country Code")
        raw_state = reported_state if isinstance(reported_state, str) and _STATE.fullmatch(reported_state) else None
        country = reported_country if isinstance(reported_country, str) and _COUNTRY.fullmatch(reported_country) else None
        # Namespace the subdivision by its published country. E.g. WA with
        # AUS is not Washington, and a lone WA never proves a U.S. location.
        state = None
        if raw_state in _SUPPORTED_SUBDIVISIONS and (
            country == "USA" or (country is not None and _TERRITORY_COUNTRY.get(raw_state) == country)
        ):
            state = raw_state
        if performance_state and state != performance_state:
            report["withheld_performance_location_count"] += 1
            continue
        seen.add(source_id)
        raw_uei = row.get("Recipient UEI")
        uei = raw_uei if isinstance(raw_uei, str) and _UEI.fullmatch(raw_uei) else None
        description = _text_or_none(row.get("Description"))
        report["leads"].append({
            "recipient_name": name, "publisher_recipient_uei": uei, "reported_performance_state": state,
            "reported_performance_country": country,
            "performance_location_status": (
                "publisher_country_and_subdivision_agree" if state is not None else "us_subdivision_unestablished"
            ),
            "supplier_location_verified": False,
            "availability": "unknown", "current_capacity": "unknown",
            "source_status": "publisher_reported_historical_prime_contract",
            "evidence": {
                "award_id": award_id, "publisher_award_id": source_id,
                "psc_code": psc_code, "psc_title": _text_or_none(classification.get("description")),
                "performance_start_date": started.isoformat(),
                "publisher_performance_country_code": country,
                "publisher_performance_subdivision_code": raw_state,
                "awarding_agency": _text_or_none(row.get("Awarding Agency")),
                "description_excerpt": description[:500] if description else None,
                "source_url": "https://www.usaspending.gov/award/" + source_id,
            },
        })
    report["leads"].sort(key=lambda lead: (
        lead["evidence"]["performance_start_date"], lead["evidence"]["publisher_award_id"],
    ), reverse=True)
    if withheld_conflicting_rows:
        report["limitations"].append(
            f"Withheld {withheld_conflicting_rows} considered award row(s) due to conflicting publisher rows "
            "for the same award identifier in this response."
        )
    report["withheld_count"] = len(rows) - len(report["leads"])
    return report
